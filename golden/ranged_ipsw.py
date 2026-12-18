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
