#!/usr/bin/env python3
"""Orchestrateur netinst Golden Gate (recovery Tahoe + OpenCore).

La cle USB contient OpenCore, le BaseSystem Tahoe telecharge par
l'utilisateur depuis Apple et ce dossier PTech. Dans le recovery,
ce script reprend a chaque session courte: inventaire des outils,
preflight, telechargements reprenables ou cache pre-rempli sous
Linux, construction de l'image par hao (kmutil/asr macOS-only),
puis restauration asr uniquement apres confirmation tapee du disque.

Aucun binaire Apple n'est fourni ni copie dans le depot. Le cache et
le workspace vivent sur un disque, jamais dans le RAM disk recovery.
Python 3 stdlib uniquement.
"""
import argparse
import hashlib
import json
import os
import plistlib
import re
import shutil
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

STATE_FILE = "netinst-state.json"
LOG_FILE = "netinst.log"
WORKSPACE_BYTES = 160 * 1000 ** 3
IMAGE_BYTES = 80 * 1000 ** 3
RECOVERY_TOOLS = (
    "python3", "python3.14", "git", "kmutil", "asr", "hdiutil",
    "diskutil", "bless", "shasum", "caffeinate", "curl", "tar",
    "unzip", "sysctl", "pmset",
)
CRITICAL_TOOLS = ("python3", "kmutil", "asr", "hdiutil", "diskutil")
BUILD_TOOLS = CRITICAL_TOOLS + ("python3.14", "git", "shasum")
DISK_ID = re.compile(r"^disk\d+(s\d+)?$")


class NetinstError(RuntimeError):
    pass


def _now():
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _atomic_json(path, data):
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=1, ensure_ascii=False, sort_keys=True)
        f.write("\n")
    os.replace(tmp, path)


class Orchestrator(object):
    """Etat persistant par etape; relancer reprend sans tout refaire."""

    def __init__(self, workdir, cache=None, runner=None, log=print):
        self.workdir = os.path.abspath(workdir)
        self.cache = os.path.abspath(cache or os.path.join(
            self.workdir, "cache"))
        self.runner = runner or self._run
        self.log = log
        os.makedirs(self.workdir, exist_ok=True)
        os.makedirs(self.cache, exist_ok=True)
        self.state_path = os.path.join(self.workdir, STATE_FILE)
        self.state = self._load_state()

    def _load_state(self):
        try:
            with open(self.state_path, encoding="utf-8") as f:
                state = json.load(f)
            if state.get("format") == 1:
                return state
        except (OSError, ValueError):
            pass
        return {"format": 1, "created_at": _now(), "stages": {},
                "sessions": []}

    def save(self):
        self.state["updated_at"] = _now()
        self.state["workdir"] = self.workdir
        self.state["cache"] = self.cache
        _atomic_json(self.state_path, self.state)

    def begin_session(self):
        self.state.setdefault("sessions", []).append(
            {"started_at": _now(), "pid": os.getpid()})
        self.save()

    def stage_done(self, name):
        return self.state.get("stages", {}).get(name, {}).get(
            "status") == "done"

    def mark(self, name, status, detail=None):
        stage = self.state.setdefault("stages", {}).setdefault(name, {})
        stage["status"] = status
        stage["updated_at"] = _now()
        if detail is not None:
            stage["detail"] = detail
        self.save()
        self._log_file("%s: %s" % (name, status))

    def _log_file(self, message):
        try:
            with open(os.path.join(self.workdir, LOG_FILE), "a",
                      encoding="utf-8") as f:
                f.write("%s %s\n" % (_now(), message))
        except OSError:
            pass

    def say(self, message):
        self.log(message)
        self._log_file(message)

    @staticmethod
    def _run(argv, cwd=None, check=True):
        proc = subprocess.run(argv, cwd=cwd, stdout=subprocess.PIPE,
                              stderr=subprocess.STDOUT)
        out = proc.stdout.decode("utf-8", "replace")
        if check and proc.returncode:
            raise NetinstError(
                "commande echouee (%s): %s\n%s" %
                (proc.returncode, " ".join(argv), out[-4000:]))
        return proc.returncode, out


def load_inputs(path=None):
    with open(path or os.path.join(HERE, "inputs.json"),
              encoding="utf-8") as f:
        return {r["id"]: r for r in json.load(f)["rows"]}


def load_pins(path=None):
    with open(path or os.path.join(HERE, "pins.json"),
              encoding="utf-8") as f:
        return {p["name"]: p for p in json.load(f)["pins"]}


def inventory_tools(which=shutil.which):
    """Inventaire reel du recovery; aucun outil suppose present."""
    tools = {}
    for name in RECOVERY_TOOLS:
        path = which(name)
        tools[name] = {"present": bool(path), "path": path}
    missing = [n for n in CRITICAL_TOOLS if not tools[n]["present"]]
    build_missing = [n for n in BUILD_TOOLS if not tools[n]["present"]]
    return {"tools": tools, "critical_missing": missing,
            "build_missing": build_missing,
            "can_construct": not build_missing,
            "python": sys.version.split()[0],
            "platform": sys.platform}


def detect_model(runner=None):
    """Modele Mac via sysctl; None hors macOS/recovery."""
    runner = runner or Orchestrator._run
    try:
        code, out = runner(["sysctl", "-n", "hw.model"], check=False)
    except OSError:
        return None
    model = out.strip()
    return model if code == 0 and model else None


def target_for_model(model):
    if model == "MacBookPro9,2":
        return {"id": "mbp92", "model": model, "status": "proven",
                "destructive_allowed": True}
    return {"id": "generic", "model": model or "inconnu",
            "status": "untested", "destructive_allowed": False}


def preflight(workdir, model=None, runner=None):
    usage = shutil.disk_usage(workdir)
    target = target_for_model(model if model is not None
                              else detect_model(runner))
    power = None
    runner = runner or Orchestrator._run
    try:
        code, out = runner(["pmset", "-g", "batt"], check=False)
        if code == 0:
            power = "secteur" if "AC Power" in out else "batterie"
    except OSError:
        pass
    return {
        "target": target,
        "workdir": os.path.abspath(workdir),
        "free_bytes": usage.free,
        "workspace_bytes_required": WORKSPACE_BYTES,
        "workspace_ok": usage.free >= WORKSPACE_BYTES,
        "power": power,
        "warnings": ([] if usage.free >= WORKSPACE_BYTES else
                     ["workspace inferieur a ~160 Go: construction "
                      "bloquee, telechargements possibles si la place "
                      "suffit"]),
    }


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def piece_status(cache, row):
    """Cache pre-rempli Linux ou netinst: verifie sans reseau."""
    if not row.get("file"):
        return {"id": row["id"], "status": "manual"}
    path = os.path.join(cache, row["file"])
    if not os.path.exists(path):
        # IPSW partiel: membres ranges dans ipsw-members/, verifies
        # par ranged_ipsw. Ne jamais pretendre avoir l'IPSW complet.
        if row["id"] == "ipsw_27_0":
            members = os.path.join(cache, "ipsw-members")
            verified = []
            if os.path.isdir(members):
                verified = [n for n in os.listdir(members)
                            if n.endswith(".verified.json")]
            if len(verified) >= 4:
                return {"id": row["id"], "status": "partial-verified",
                        "path": members, "members": len(verified)}
        return {"id": row["id"], "status": "missing", "path": path}
    size_ok = row.get("size") is None or os.path.getsize(path) == row["size"]
    if not size_ok:
        return {"id": row["id"], "status": "bad-size", "path": path}
    marker = path + ".verified.json"
    if os.path.exists(marker):
        try:
            with open(marker, encoding="utf-8") as f:
                data = json.load(f)
            if data.get("sha256") == row.get("sha256"):
                return {"id": row["id"], "status": "verified",
                        "path": path, "via": "marker"}
        except (OSError, ValueError):
            pass
    if row.get("sha256") and sha256_file(path) != row["sha256"]:
        return {"id": row["id"], "status": "bad-sha256", "path": path}
    return {"id": row["id"], "status": "verified", "path": path,
            "via": "sha256"}


def fetch_pieces(orch, inputs=None, downloader=None, partial=None):
    """Telecharge/reprend; cache Linux verifie saute sans reseau."""
    inputs = inputs or load_inputs()
    if downloader is None:
        import fast_fetch
        downloader = fast_fetch.download
    if partial is None:
        import ranged_ipsw
        partial = ranged_ipsw.download_wanted
    orch.mark("fetch", "running")
    result = {}
    try:
        ipsw = inputs["ipsw_27_0"]
        status = piece_status(orch.cache, ipsw)
        if status["status"] in ("verified", "partial-verified"):
            orch.say("IPSW: cache verifie, saute (%s)" % status["status"])
        else:
            orch.say("IPSW partiel reprenable: 4 membres utiles")
            partial(ipsw["url"], os.path.join(orch.cache, "ipsw-members"))
        result["ipsw_27_0"] = piece_status(orch.cache, ipsw)

        for row_id in ("installer", "oclp_support"):
            row = inputs[row_id]
            status = piece_status(orch.cache, row)
            if status["status"] == "verified":
                orch.say("%s: cache verifie, saute" % row_id)
            elif row.get("url"):
                downloader(row["url"], os.path.join(orch.cache, row["file"]),
                           size=row.get("size"), sha256=row.get("sha256"))
            result[row_id] = piece_status(orch.cache, row)

        # KDK/OpenCore: aucune URL directe stable dans les rows.
        # Le cache pre-rempli est accepte apres hash, sinon manuel.
        for row_id in ("kdk", "opencore"):
            result[row_id] = piece_status(orch.cache, inputs[row_id])
            if result[row_id]["status"] != "verified":
                orch.say("%s: a placer dans le cache puis relancer "
                         "(hash inputs.json faisant foi)" % row_id)
    except BaseException as exc:
        orch.mark("fetch", "interrupted", {"error": str(exc),
                                           "pieces": result})
        raise
    ready = all(result[k]["status"] in ("verified", "partial-verified")
                for k in ("ipsw_27_0", "installer", "kdk"))
    orch.mark("fetch", "done" if ready else "waiting-manual",
              {"pieces": result, "ready_to_build": ready})
    return result


def bootstrap_hao(orch, pins=None):
    pins = pins or load_pins()
    pin = pins["hao"]
    dest = os.path.join(orch.workdir, "hao")
    if not os.path.isdir(os.path.join(dest, ".git")):
        orch.runner(["git", "clone", pin["url"], dest])
    orch.runner(["git", "-C", dest, "fetch", "--quiet", "origin",
                 pin["commit"]], check=False)
    orch.runner(["git", "-C", dest, "checkout", "--quiet", pin["commit"]])
    _code, head = orch.runner(["git", "-C", dest, "rev-parse", "HEAD"])
    if head.strip() != pin["commit"]:
        raise NetinstError("hao HEAD != pin exact, construction refusee")
    return dest


def build_image(orch, model="MacBookPro9,2", inventory=None,
                pieces=None, force=False):
    """Construction hao; kmutil/asr sont controles avant de lancer."""
    image = os.path.join(orch.workdir, "image")
    if orch.stage_done("build") and os.path.exists(image) and not force:
        orch.say("image deja construite, etape sautee (reprise)")
        return image
    inventory = inventory or inventory_tools()
    if inventory["build_missing"]:
        orch.mark("build", "blocked",
                  {"missing_tools": inventory["build_missing"]})
        raise NetinstError(
            "outils recovery manquants pour construire: %s. "
            "Inventaire reel requis; ne pas inventer de contournement."
            % ", ".join(inventory["build_missing"]))
    pieces = pieces or fetch_pieces(orch)
    if not all(pieces[k]["status"] in ("verified", "partial-verified")
               for k in ("ipsw_27_0", "installer", "kdk")):
        orch.mark("build", "blocked", {"pieces": pieces})
        raise NetinstError("pieces incompletes, construction refusee")
    orch.mark("build", "running", {"model": model})
    try:
        hao = bootstrap_hao(orch)
        env_note = ("pieces=%s ipsw_members=%s" %
                    (orch.cache, os.path.join(orch.cache, "ipsw-members")))
        orch.say("construction hao (kmutil/asr), %s" % env_note)
        # Commande deja utilisee par finish-on-mac.command. hao fait
        # le relink kmutil, l'imagerie APFS/asr et les cryptex.
        orch.runner(["python3.14", "-I", "tools/hao/hao", "build-image",
                     image, "--model", model], cwd=hao)
    except BaseException as exc:
        orch.mark("build", "interrupted", {"error": str(exc)})
        raise
    orch.mark("build", "done", {"image": image, "model": model})
    return image


def find_restore_source(image):
    if os.path.isfile(image):
        return image
    if os.path.isdir(image):
        candidates = []
        for root, _dirs, files in os.walk(image):
            for name in files:
                if name.lower().endswith((".dmg", ".img")):
                    candidates.append(os.path.join(root, name))
        if len(candidates) == 1:
            return candidates[0]
        raise NetinstError(
            "source asr ambigue dans %s (%d images); preciser --image"
            % (image, len(candidates)))
    raise NetinstError("image introuvable: %s" % image)


def disk_info(identifier, runner=None):
    if not DISK_ID.match(identifier or ""):
        raise NetinstError("identifiant disque invalide: %r" % identifier)
    runner = runner or Orchestrator._run
    code, out = runner(["diskutil", "info", "-plist", identifier],
                       check=False)
    if code:
        raise NetinstError("diskutil info %s a echoue" % identifier)
    try:
        return plistlib.loads(out.encode("utf-8"))
    except Exception as exc:
        raise NetinstError("diskutil info illisible: %s" % exc)


def validate_restore_target(info, identifier, allow_internal=False):
    if info.get("WholeDisk"):
        raise NetinstError("refus: %s est un disque entier, choisir "
                           "une partition cible" % identifier)
    if info.get("BootDisk") or info.get("SystemVolume"):
        raise NetinstError("refus: %s semble etre le disque systeme/boot"
                           % identifier)
    internal = bool(info.get("Internal"))
    if internal and not allow_internal:
        raise NetinstError(
            "refus: %s est interne. Cible externe attendue; "
            "--allow-internal seulement en connaissance de cause."
            % identifier)
    size = info.get("TotalSize") or info.get("Size") or 0
    if size and size < IMAGE_BYTES:
        raise NetinstError("refus: partition trop petite pour ~80 Go")
    return {"identifier": identifier, "internal": internal,
            "size": size, "name": info.get("VolumeName"),
            "mount_point": info.get("MountPoint")}


def restore_command(source, identifier):
    return ["asr", "restore", "--source", source,
            "--target", "/dev/%s" % identifier,
            "--erase", "--noprompt"]


def restore_image(orch, image, identifier, confirm_text,
                  allow_internal=False, target_status="proven"):
    """Aucune restauration sans EFFACER <id> tape exactement."""
    if target_status != "proven":
        raise NetinstError("cible non prouvee: restauration destructive "
                           "refusee")
    if confirm_text != "EFFACER %s" % identifier:
        raise NetinstError("confirmation absente: rien efface")
    info = disk_info(identifier, orch.runner)
    target = validate_restore_target(info, identifier, allow_internal)
    source = find_restore_source(image)
    orch.mark("restore", "running", {"target": target, "source": source})
    try:
        orch.runner(restore_command(source, identifier))
    except BaseException as exc:
        orch.mark("restore", "interrupted", {"error": str(exc),
                                             "target": target})
        raise
    orch.mark("restore", "done", {"target": target, "source": source})
    return target


def _copy_tree(src, dst):
    if not os.path.isdir(src):
        raise NetinstError("dossier introuvable: %s" % src)
    shutil.copytree(src, dst, dirs_exist_ok=True)


def prepare_key(dest, efi_dir, recovery_dir, golden_dir=HERE):
    """Assemble la cle sans formater ni effacer.

    efi_dir contient EFI/; recovery_dir contient BaseSystem.dmg et
    BaseSystem.chunklist telecharges par l'utilisateur depuis Apple.
    """
    dest = os.path.abspath(dest)
    basesystem = os.path.join(recovery_dir, "BaseSystem.dmg")
    chunklist = os.path.join(recovery_dir, "BaseSystem.chunklist")
    for path in (basesystem, chunklist):
        if not os.path.isfile(path):
            raise NetinstError("recovery Tahoe incomplet: %s absent" % path)
    if not os.path.isfile(os.path.join(efi_dir, "EFI", "BOOT",
                                       "BOOTx64.efi")):
        raise NetinstError("EFI incomplet: EFI/BOOT/BOOTx64.efi absent")
    os.makedirs(dest, exist_ok=True)
    _copy_tree(os.path.join(efi_dir, "EFI"), os.path.join(dest, "EFI"))
    recovery_dest = os.path.join(dest, "com.apple.recovery.boot")
    os.makedirs(recovery_dest, exist_ok=True)
    shutil.copy2(basesystem, os.path.join(recovery_dest, "BaseSystem.dmg"))
    shutil.copy2(chunklist,
                 os.path.join(recovery_dest, "BaseSystem.chunklist"))
    ptech = os.path.join(dest, "PTech")
    golden_dest = os.path.join(ptech, "golden")
    os.makedirs(golden_dest, exist_ok=True)
    for name in ("netinst.py", "netinst.command", "fast_fetch.py",
                 "ranged_ipsw.py", "inputs.json", "pins.json",
                 "bootstrap.py"):
        src = os.path.join(golden_dir, name)
        if os.path.isfile(src):
            shutil.copy2(src, os.path.join(golden_dest, name))
    command = os.path.join(golden_dest, "netinst.command")
    if os.path.exists(command):
        os.chmod(command, 0o755)
    readme = os.path.join(ptech, "LISEZ-MOI.txt")
    with open(readme, "w", encoding="utf-8") as f:
        f.write(
            "PTech netinst Golden Gate\n\n"
            "1. Boot sur la cle, picker OpenCore, recovery Tahoe.\n"
            "2. Reseau: Wi-Fi/Ethernet du recovery, ou cache "
            "pre-rempli sous Linux sur disque externe.\n"
            "3. Terminal: /Volumes/<cle>/PTech/golden/netinst.command "
            "--workdir /Volumes/<disque>/PTech-GoldenGate-work\n"
            "4. Relancer apres chaque session: reprise exacte.\n"
            "5. Aucun disque efface sans taper EFFACER <identifiant>.\n")
    manifest = {"format": 1, "kind": "ptech-netinst-key",
                "created_at": _now(),
                "layout": ["EFI/", "com.apple.recovery.boot/", "PTech/"],
                "apple_binaries_hosted_by_ptech": False}
    _atomic_json(os.path.join(ptech, "netinst-key.json"), manifest)
    return manifest


def run_all(orch, model=None, restore_id=None, confirm_text=None,
            allow_internal=False):
    orch.begin_session()
    inventory = inventory_tools()
    orch.mark("inventory", "done", inventory)
    orch.say("outils recovery: critiques manquants=%s" %
             (inventory["critical_missing"] or "aucun"))
    flight = preflight(orch.workdir, model=model, runner=orch.runner)
    orch.mark("preflight", "done", flight)
    orch.say("cible %s (%s), libre %.1f Go" %
             (flight["target"]["model"], flight["target"]["status"],
              flight["free_bytes"] / 1e9))
    pieces = fetch_pieces(orch)
    if not flight["workspace_ok"]:
        raise NetinstError("workspace < ~160 Go: construction bloquee")
    image = build_image(orch, model=flight["target"]["model"],
                        inventory=inventory, pieces=pieces)
    if restore_id:
        restore_image(orch, image, restore_id, confirm_text,
                      allow_internal=allow_internal,
                      target_status=flight["target"]["status"])
    else:
        orch.say("image construite; restauration non demandee, "
                 "rien efface")
    return {"inventory": inventory, "preflight": flight,
            "pieces": pieces, "image": image}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("command", choices=(
        "run", "inventory", "preflight", "fetch", "build", "restore",
        "status", "make-key"))
    ap.add_argument("--workdir", default=os.environ.get(
        "PTECH_WORKDIR", os.path.join(os.path.expanduser("~"),
                                      "PTech-GoldenGate-work")))
    ap.add_argument("--cache", default=os.environ.get("PTECH_CACHE"),
                    help="cache pieces, eventuellement pre-rempli Linux")
    ap.add_argument("--model")
    ap.add_argument("--image")
    ap.add_argument("--target", help="partition, ex. disk4s2")
    ap.add_argument("--allow-internal", action="store_true")
    ap.add_argument("--key-dest")
    ap.add_argument("--efi-dir")
    ap.add_argument("--recovery-dir")
    args = ap.parse_args(argv)
    try:
        if args.command == "make-key":
            if not (args.key_dest and args.efi_dir and args.recovery_dir):
                ap.error("make-key exige --key-dest --efi-dir "
                         "--recovery-dir")
            print(json.dumps(prepare_key(args.key_dest, args.efi_dir,
                                         args.recovery_dir),
                             indent=1, ensure_ascii=False))
            return 0
        orch = Orchestrator(args.workdir, cache=args.cache)
        if args.command == "status":
            print(json.dumps(orch.state, indent=1, ensure_ascii=False))
        elif args.command == "inventory":
            orch.begin_session()
            inv = inventory_tools()
            orch.mark("inventory", "done", inv)
            print(json.dumps(inv, indent=1, ensure_ascii=False))
        elif args.command == "preflight":
            orch.begin_session()
            flight = preflight(orch.workdir, model=args.model,
                               runner=orch.runner)
            orch.mark("preflight", "done", flight)
            print(json.dumps(flight, indent=1, ensure_ascii=False))
        elif args.command == "fetch":
            orch.begin_session()
            print(json.dumps(fetch_pieces(orch), indent=1,
                             ensure_ascii=False))
        elif args.command == "build":
            orch.begin_session()
            print(build_image(orch, model=args.model or
                              detect_model(orch.runner) or
                              "MacBookPro9,2"))
        elif args.command == "restore":
            if not args.target:
                ap.error("restore exige --target diskXsY")
            orch.begin_session()
            print("Disques:")
            _code, out = orch.runner(["diskutil", "list"], check=False)
            print(out)
            print("Tape exactement: EFFACER %s" % args.target)
            confirm = sys.stdin.readline().rstrip("\n")
            target = target_for_model(args.model or
                                      detect_model(orch.runner))
            restore_image(orch, args.image or os.path.join(
                orch.workdir, "image"), args.target, confirm,
                          allow_internal=args.allow_internal,
                          target_status=target["status"])
            print("restauration terminee")
        elif args.command == "run":
            confirm = None
            if args.target:
                print("Tape exactement: EFFACER %s" % args.target)
                confirm = sys.stdin.readline().rstrip("\n")
            run_all(orch, model=args.model, restore_id=args.target,
                    confirm_text=confirm,
                    allow_internal=args.allow_internal)
        return 0
    except (NetinstError, OSError, InterruptedError) as exc:
        print("ERREUR %s" % exc, file=sys.stderr)
        print("Etat conserve: relancer reprend la session.",
              file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
