#!/usr/bin/env python3
"""Téléchargement partiel d'un IPSW Apple par requêtes HTTP Range.

L'IPSW est un zip (zip64). On ne récupère que le central directory
(~166 Ko pour 26B131), puis uniquement les membres utiles à la route
hao : OS (filesystem), Cryptex1,SystemOS, Cryptex1,AppOS,
Cryptex1,RosettaOS. BaseSystem, RestoreRamDisk, firmwares SEP/ISP et
kernelcaches ARM sont sautés.

Mesuré sur UniversalMac_27.2.1_26B131 (2026-12-18) :
  IPSW complet            25,596 Go
  membres utiles          19,33  Go  (OS 11,274 + RosettaOS 5,603
                                      + SystemOS 2,416 + AppOS 0,033)
  économie                 6,27  Go  (~5 min à 20 Mo/s)

Aucun binaire Apple n'est hébergé : téléchargement depuis le CDN
Apple par l'utilisateur, comme les rows de inputs.json.
"""
import plistlib
import struct
import urllib.request
import zlib

WANTED_COMPONENTS = ("OS", "Cryptex1,SystemOS", "Cryptex1,AppOS",
                     "Cryptex1,RosettaOS")


def _range(url, start, end):
    req = urllib.request.Request(
        url, headers={"Range": f"bytes={start}-{end}"})
    with urllib.request.urlopen(req, timeout=120) as resp:
        if resp.status != 206:
            raise IOError(f"Range refusé: HTTP {resp.status}")
        return resp.read()


def _content_length(url):
    req = urllib.request.Request(url, method="HEAD")
    with urllib.request.urlopen(req, timeout=60) as resp:
        if resp.headers.get("Accept-Ranges") != "bytes":
            raise IOError("Serveur sans Accept-Ranges: bytes")
        return int(resp.headers["Content-Length"])


def central_directory(url):
    """Retourne {nom: (method, csize, usize, offset)} via Range."""
    size = _content_length(url)
    tail_len = min(size, 1024 * 1024)
    tail = _range(url, size - tail_len, size - 1)
    i = tail.rfind(b"PK\x06\x07")  # zip64 EOCD locator
    if i < 0:
        raise IOError("zip64 EOCD locator introuvable")
    _, _, eocd_off, _ = struct.unpack("<IIQI", tail[i:i + 20])
    rec = _range(url, eocd_off, eocd_off + 55)
    fields = struct.unpack("<IQHHIIQQQQ", rec)
    cd_size, cd_off = fields[8], fields[9]
    cd = _range(url, cd_off, cd_off + cd_size - 1)
    rows, pos = {}, 0
    while pos < len(cd) and cd[pos:pos + 4] == b"PK\x01\x02":
        g = struct.unpack("<IHHHHHHIIIHHHHHII", cd[pos:pos + 46])
        method, csize, usize, off = g[4], g[8], g[9], g[16]
        nlen, elen, clen = g[10], g[11], g[12]
        name = cd[pos + 46:pos + 46 + nlen].decode()
        extra = cd[pos + 46 + nlen:pos + 46 + nlen + elen]
        ep = 0
        while ep + 4 <= len(extra):
            tag, ln = struct.unpack("<HH", extra[ep:ep + 4])
            ep += 4
            if tag == 1:  # zip64 extra
                vals = struct.unpack("<" + "Q" * (ln // 8),
                                     extra[ep:ep + ln])
                vi = 0
                if usize == 0xFFFFFFFF:
                    usize, vi = vals[vi], vi + 1
                if csize == 0xFFFFFFFF:
                    csize, vi = vals[vi], vi + 1
                if off == 0xFFFFFFFF:
                    off, vi = vals[vi], vi + 1
            ep += ln
        rows[name] = (method, csize, usize, off)
        pos += 46 + nlen + elen + clen
    return rows


def fetch_member(url, rows, name, out=None):
    """Récupère un membre par Range; écrit dans out si fourni."""
    method, csize, usize, off = rows[name]
    hdr = _range(url, off, off + 29)
    nlen, elen = struct.unpack("<HH", hdr[26:30])
    start = off + 30 + nlen + elen
    data = _range(url, start, start + csize - 1)
    if method == 8:
        data = zlib.decompress(data, -15)
    elif method != 0:
        raise IOError(f"Méthode zip non supportée: {method}")
    if len(data) != usize:
        raise IOError(f"Taille inattendue pour {name}")
    if out:
        with open(out, "wb") as fh:
            fh.write(data)
    return data


def wanted_members(url, rows=None):
    """Mappe les composants hao vers les membres IPSW via le manifeste."""
    rows = rows or central_directory(url)
    bm = plistlib.loads(fetch_member(url, rows, "BuildManifest.plist"))
    found = {}
    for ident in bm.get("BuildIdentities", []):
        for comp, info in ident.get("Manifest", {}).items():
            path = info.get("Info", {}).get("Path")
            if comp in WANTED_COMPONENTS and path in rows \
                    and comp not in found:
                found[comp] = path
    missing = [c for c in WANTED_COMPONENTS if c not in found]
    if missing:
        raise IOError(f"Composants absents du manifeste: {missing}")
    return found


if __name__ == "__main__":
    import json
    import sys
    url = sys.argv[1]
    rows = central_directory(url)
    members = wanted_members(url, rows)
    total = sum(rows[p][1] for p in members.values())
    print(json.dumps(
        {c: {"member": p, "bytes": rows[p][1]}
         for c, p in members.items()}, indent=1))
    print(f"Total utile: {total / 1e9:.3f} Go")


# --- Téléchargement reprenable des membres (sessions de 30 min) ---
# fetch_member ci-dessus charge tout en mémoire: inutilisable pour un
# membre de 11 Go. Ici: chunks Range parallèles vers un .part, état
# sauvé après chaque chunk, pause/reprise exacte, cache vérifié sauté.
import json as _json
import os as _os
import threading as _threading
from concurrent.futures import ThreadPoolExecutor as _Pool

CHUNK = 8 * 1024 * 1024
# Mesuré 26B131: somme des tailles compressées des 4 membres utiles.
PARTIAL_BYTES_APPROX = 19_330_000_000


def _member_done_bytes(out, csize):
    """Octets déjà là pour un membre (état .part.json), sans réseau."""
    if _os.path.exists(out + ".verified.json") and _os.path.exists(out):
        return csize
    try:
        with open(out + ".part.json") as f:
            state = _json.load(f)
        if state.get("csize") == csize:
            return min(csize, len(state.get("done", [])) * CHUNK)
    except (OSError, ValueError):
        pass
    return 0


def fetch_member_resumable(url, rows, name, out, progress=None,
                           cancel=None, connections=2, log=print):
    """Récupère un membre en chunks reprenables; saute si vérifié.

    progress(done_bytes, csize). cancel: threading.Event -> pause
    propre (InterruptedError, état conservé)."""
    method, csize, usize, off = rows[name]
    if _os.path.exists(out) and _os.path.getsize(out) == usize and \
            _os.path.exists(out + ".verified.json"):
        log(f"cache vérifié, sauté: {_os.path.basename(out)}")
        if progress:
            progress(csize, csize)
        return out
    hdr = _range(url, off, off + 29)
    nlen, elen = struct.unpack("<HH", hdr[26:30])
    base = off + 30 + nlen + elen
    part = out + ".part"
    _os.makedirs(_os.path.dirname(out) or ".", exist_ok=True)
    if not _os.path.exists(part) or _os.path.getsize(part) != csize:
        with open(part, "wb") as f:
            f.truncate(csize)
        done = set()
    else:
        try:
            with open(out + ".part.json") as f:
                state = _json.load(f)
            done = set(state.get("done", [])) \
                if state.get("csize") == csize else set()
        except (OSError, ValueError):
            done = set()
    total = (csize + CHUNK - 1) // CHUNK
    lock = _threading.Lock()
    if done:
        log(f"reprise {_os.path.basename(out)}: "
            f"{len(done)}/{total} chunks déjà là")
    if progress:
        progress(min(csize, len(done) * CHUNK), csize)

    def save():
        with lock:
            tmp = out + ".part.json.tmp"
            with open(tmp, "w") as f:
                _json.dump({"csize": csize, "done": sorted(done)}, f)
            _os.replace(tmp, out + ".part.json")

    def work(index):
        if cancel is not None and cancel.is_set():
            raise InterruptedError("pause demandée, état conservé")
        start = index * CHUNK
        end = min(csize, start + CHUNK) - 1
        data = _range(url, base + start, base + end)
        if len(data) != end - start + 1:
            raise IOError(f"{name} chunk {index}: taille inattendue")
        with open(part, "r+b") as f:
            f.seek(start)
            f.write(data)
        with lock:
            done.add(index)
        save()
        if progress:
            progress(min(csize, len(done) * CHUNK), csize)

    with _Pool(max_workers=connections) as pool:
        list(pool.map(work, [i for i in range(total) if i not in done]))
    if method == 8:  # décompression en flux, jamais tout en mémoire
        decomp = zlib.decompressobj(-15)
        with open(part, "rb") as src, open(out, "wb") as dst:
            for block in iter(lambda: src.read(1024 * 1024), b""):
                dst.write(decomp.decompress(block))
            dst.write(decomp.flush())
        _os.remove(part)
    elif method == 0:
        _os.replace(part, out)
    else:
        raise IOError(f"Méthode zip non supportée: {method}")
    if _os.path.getsize(out) != usize:
        raise IOError(f"Taille inattendue pour {name}")
    with open(out + ".verified.json", "w") as f:
        _json.dump({"csize": csize, "usize": usize}, f)
    try:
        _os.remove(out + ".part.json")
    except OSError:
        pass
    log(f"terminé: {_os.path.basename(out)}")
    return out


def download_wanted(url, out_dir, progress=None, cancel=None,
                    log=print, rows=None, members=None):
    """Les 4 membres utiles en parallèle (1 connexion chacun, 4 flux).

    progress(done_bytes, total_bytes) agrégé. Retourne
    {composant: chemin}. Ne télécharge que 19,33 Go, pas 25,60."""
    rows = rows or central_directory(url)
    members = members or wanted_members(url, rows)
    total = sum(rows[p][1] for p in members.values())
    per_member = {}
    lock = _threading.Lock()
    _os.makedirs(out_dir, exist_ok=True)

    def one(comp):
        path = members[comp]
        out = _os.path.join(out_dir, _os.path.basename(path))

        def report(done_bytes, _csize, comp=comp):
            with lock:
                per_member[comp] = done_bytes
                if progress:
                    progress(sum(per_member.values()), total)
        return comp, fetch_member_resumable(
            url, rows, path, out, progress=report, cancel=cancel,
            connections=1, log=log)

    with _Pool(max_workers=len(members)) as pool:
        return dict(pool.map(one, list(members)))
