#!/usr/bin/env python3
"""Téléchargeur parallèle reprenable des pièces Golden Gate.

But: sessions de 30 min sur le Mac de test (20 Mo/s mesurés). Chaque
fichier est découpé en chunks téléchargés par plusieurs connexions
HTTP Range en parallèle (type aria2, stdlib uniquement), état sauvé
après chaque chunk: couper, fermer, relancer reprend où on s'était
arrêté, rien n'est retéléchargé. Cache réutilisable entre sessions:
un fichier déjà présent avec la bonne taille et le bon sha256 est
sauté. Vérification sha256 systématique avant usage.

Gain honnête à 20 Mo/s: si la limite est le Wi-Fi/Mac, le parallèle
ne crée pas de bande passante; il ne gagne que si Apple limite par
connexion. Le vrai gain est la reprise: zéro octet perdu entre
sessions, et l'IPSW partiel (ranged_ipsw.py, -6,27 Go).
"""
import hashlib
import json
import os
import threading
import urllib.request
from concurrent.futures import ThreadPoolExecutor

CHUNK = 8 * 1024 * 1024
CONNECTIONS = 8


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def _verified_path(path):
    return path + ".verified.json"


def mark_verified(path, size, sha256):
    """Marqueur écrit après vérification sha256: préflight instantané
    ensuite, sans re-hasher des dizaines de Go à chaque ouverture."""
    try:
        with open(_verified_path(path), "w") as f:
            json.dump({"size": size, "sha256": sha256}, f)
    except OSError:
        pass


def cached_ok(path, size, sha256):
    """Cache réutilisable: marqueur vérifié + taille (instantané),
    sinon taille puis hash complet."""
    if not os.path.exists(path):
        return False
    if size is not None and os.path.getsize(path) != size:
        return False
    try:
        with open(_verified_path(path)) as f:
            mark = json.load(f)
        if mark.get("size") == os.path.getsize(path) and \
                (sha256 is None or mark.get("sha256") == sha256):
            return True
    except (OSError, ValueError):
        pass
    ok = sha256 is None or sha256_file(path) == sha256
    if ok:
        mark_verified(path, os.path.getsize(path), sha256)
    return ok


def _state_path(path):
    return path + ".part.json"


def _load_state(path, size):
    try:
        with open(_state_path(path)) as f:
            state = json.load(f)
        if state.get("size") == size:
            return set(state.get("done", []))
    except (OSError, ValueError):
        pass
    return set()


def _save_state(path, size, done, lock):
    with lock:
        tmp = _state_path(path) + ".tmp"
        with open(tmp, "w") as f:
            json.dump({"size": size, "done": sorted(done)}, f)
        os.replace(tmp, _state_path(path))


def _fetch_chunk(url, part, index, size, chunk):
    start = index * chunk
    end = min(size, start + chunk) - 1
    req = urllib.request.Request(
        url, headers={"Range": f"bytes={start}-{end}"})
    with urllib.request.urlopen(req, timeout=300) as resp:
        if resp.status != 206:
            raise IOError(f"Range refusé: HTTP {resp.status}")
        data = resp.read()
    if len(data) != end - start + 1:
        raise IOError(f"chunk {index}: {len(data)} octets, "
                      f"{end - start + 1} attendus")
    with open(part, "r+b") as f:
        f.seek(start)
        f.write(data)


def download(url, path, size=None, sha256=None,
             connections=CONNECTIONS, chunk=CHUNK, log=print,
             progress=None, cancel=None):
    """Télécharge en parallèle, reprend, vérifie. Retourne le chemin.

    progress(done_bytes, total_bytes) à chaque chunk (reprise incluse);
    cancel: threading.Event, lève InterruptedError en conservant l'état
    (pause propre, reprise exacte au prochain lancement)."""
    if cached_ok(path, size, sha256):
        log(f"cache vérifié, sauté: {os.path.basename(path)}")
        if progress and size:
            progress(size, size)
        return path
    if size is None:
        req = urllib.request.Request(url, method="HEAD")
        with urllib.request.urlopen(req, timeout=60) as resp:
            size = int(resp.headers["Content-Length"])
    part = path + ".part"
    if not os.path.exists(part) or os.path.getsize(part) != size:
        with open(part, "wb") as f:
            f.truncate(size)
        done = set()
    else:
        done = _load_state(path, size)
    total = (size + chunk - 1) // chunk
    todo = [i for i in range(total) if i not in done]
    if done:
        log(f"reprise: {len(done)}/{total} chunks déjà là")
    lock = threading.Lock()

    def report():
        if progress:
            progress(min(size, len(done) * chunk), size)
    report()

    def work(index):
        if cancel is not None and cancel.is_set():
            raise InterruptedError("pause demandée, état conservé")
        _fetch_chunk(url, part, index, size, chunk)
        with lock:
            done.add(index)
        _save_state(path, size, done, lock)
        report()

    with ThreadPoolExecutor(max_workers=connections) as pool:
        list(pool.map(work, todo))
    if sha256 is not None and sha256_file(part) != sha256:
        raise IOError(f"sha256 incorrect: {path} (part conservé)")
    os.replace(part, path)
    mark_verified(path, size, sha256)
    try:
        os.remove(_state_path(path))
    except OSError:
        pass
    log(f"terminé et vérifié: {os.path.basename(path)}")
    return path


# Ordre optimal en sessions courtes: le plus gros et le plus critique
# d'abord (IPSW partiel via ranged_ipsw), puis le donneur, puis le KDK.
PLAN = ("ipsw_27_0", "installer", "kdk", "oclp_support", "opencore")


def plan_rows(inputs):
    rows = {r["id"]: r for r in inputs["rows"]}
    return [rows[i] for i in PLAN if i in rows and rows[i].get("url")]


def eta_minutes(total_bytes, mb_per_s=20):
    return total_bytes / (mb_per_s * 1000 * 1000) / 60


if __name__ == "__main__":
    import sys
    here = os.path.dirname(os.path.abspath(__file__))
    with open(os.path.join(here, "inputs.json")) as f:
        inputs = json.load(f)
    cache = sys.argv[1] if len(sys.argv) > 1 else os.path.join(
        os.path.expanduser("~"), "PTech-GoldenGate-cache")
    os.makedirs(cache, exist_ok=True)
    for row in plan_rows(inputs):
        if row["id"] == "ipsw_27_0":
            print("IPSW: utiliser ranged_ipsw.py (partiel, -6,27 Go)")
            continue
        download(row["url"], os.path.join(cache, row["file"]),
                 size=row.get("size"), sha256=row.get("sha256"))
