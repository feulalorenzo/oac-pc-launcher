#!/usr/bin/env python3
"""Puts the address of the server in the Mac application, on any system:
    mac/package.py <zip made by the "Mac" workflow> <address> <output zip>

The repository and its builds are public, so the address is not there. Changing a file breaks the seal of an
application, and Apple Silicon refuses a broken one: the seal is an ad-hoc signature (hashes only, no key), so it is
enough to put the new hashes in place of the old ones: server.txt's in CodeResources, CodeResources' in the executable."""
import base64, hashlib, sys, zipfile

RES, SEAL, EXE = "/Contents/Resources/server.txt", "/Contents/_CodeSignature/CodeResources", "/Contents/MacOS/oac"


def swap(where, old, new, encode):
    """Replaces the hash of `old` with that of `new`; returns the result and how many there were."""
    n = 0
    for h in (hashlib.sha256, hashlib.sha1):
        a, b = encode(h(old).digest()), encode(h(new).digest())
        n += where.count(a)
        where = where.replace(a, b)
    return where, n


def main(src, address, out):
    if not address.strip() or address.startswith("#"):
        sys.exit("the address is empty")
    with zipfile.ZipFile(src) as z:
        files = [(i, z.read(i)) for i in z.infolist()]
    at = {}
    for k, (i, _) in enumerate(files):
        for end in (RES, SEAL, EXE):
            if i.filename.endswith(".app" + end):
                at[end] = k
    old = files[at[RES]][1]
    new = b"# Address of the server.\n" + address.strip().encode() + b"\n"
    seal, n = swap(files[at[SEAL]][1], old, new, base64.b64encode)
    if not n:
        sys.exit("server.txt is not in the seal")
    exe, n = swap(files[at[EXE]][1], files[at[SEAL]][1], seal, bytes)
    if n < int.from_bytes(exe[4:8], "big"):      # one for each kind of processor
        sys.exit("the seal is not in the executable")
    for end, data in ((RES, new), (SEAL, seal), (EXE, exe)):
        files[at[end]] = (files[at[end]][0], data)
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        for i, data in files:
            z.writestr(i, data, compress_type=zipfile.ZIP_STORED if i.is_dir() else zipfile.ZIP_DEFLATED)


if __name__ == "__main__":
    if len(sys.argv) != 4:
        sys.exit(__doc__)
    main(*sys.argv[1:])
