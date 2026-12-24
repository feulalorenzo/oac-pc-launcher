"""TLS certificate of the local server, generated at the first start (standard library only).

The client does not check certificates: any self-signed certificate for *.gameloft.com will do.
Generating it here avoids publishing private keys in the repository: every installation has its own.
Writes certs/web.key (RSA PKCS#1) and certs/web_chain.crt (self-signed certificate), as PEM.
"""
import base64
import datetime
import hashlib
import os
import secrets


# ---------------------------------------------------------------- RSA
def _is_probable_prime(n, rounds=40):
    if n < 2:
        return False
    for p in (2, 3, 5, 7, 11, 13, 17, 19, 23, 29, 31, 37):
        if n % p == 0:
            return n == p
    d, s = n - 1, 0
    while d % 2 == 0:
        d //= 2
        s += 1
    for _ in range(rounds):
        a = secrets.randbelow(n - 3) + 2
        x = pow(a, d, n)
        if x in (1, n - 1):
            continue
        for _ in range(s - 1):
            x = pow(x, 2, n)
            if x == n - 1:
                break
        else:
            return False
    return True


def _prime(bits):
    while True:
        c = secrets.randbits(bits) | (1 << (bits - 1)) | (1 << (bits - 2)) | 1
        if _is_probable_prime(c):
            return c


def rsa_key(bits=2048, e=65537):
    while True:
        p, q = _prime(bits // 2), _prime(bits // 2)
        if p == q:
            continue
        phi = (p - 1) * (q - 1)
        try:
            d = pow(e, -1, phi)
        except ValueError:
            continue
        n = p * q
        if n.bit_length() == bits:
            return {"n": n, "e": e, "d": d, "p": p, "q": q,
                    "dp": d % (p - 1), "dq": d % (q - 1), "qi": pow(q, -1, p)}


# ---------------------------------------------------------------- DER
def _len(n):
    if n < 0x80:
        return bytes([n])
    b = n.to_bytes((n.bit_length() + 7) // 8, "big")
    return bytes([0x80 | len(b)]) + b


def _tlv(tag, body):
    return bytes([tag]) + _len(len(body)) + body


def der_int(v):
    b = v.to_bytes(max(1, (v.bit_length() + 8) // 8), "big")
    return _tlv(0x02, b)


def der_seq(*items):
    return _tlv(0x30, b"".join(items))


def der_set(*items):
    return _tlv(0x31, b"".join(items))


def der_oid(dotted):
    parts = [int(x) for x in dotted.split(".")]
    out = bytearray([40 * parts[0] + parts[1]])
    for p in parts[2:]:
        enc = [p & 0x7F]
        p >>= 7
        while p:
            enc.append(0x80 | (p & 0x7F))
            p >>= 7
        out += bytes(reversed(enc))
    return _tlv(0x06, bytes(out))


def der_utf8(s):
    return _tlv(0x0C, s.encode())


def der_time(t):
    return _tlv(0x17, t.strftime("%y%m%d%H%M%SZ").encode())  # UTCTime


def der_bitstring(b):
    return _tlv(0x03, b"\x00" + b)


def der_octets(b):
    return _tlv(0x04, b)


def _pem(label, der):
    b = base64.b64encode(der).decode()
    return f"-----BEGIN {label}-----\n" + "\n".join(b[i:i + 64] for i in range(0, len(b), 64)) + f"\n-----END {label}-----\n"


SHA256_RSA = der_seq(der_oid("1.2.840.113549.1.1.11"), b"\x05\x00")
SHA256_DIGESTINFO = bytes.fromhex("3031300d060960864801650304020105000420")


def _sign(key, data):
    k = (key["n"].bit_length() + 7) // 8
    t = SHA256_DIGESTINFO + hashlib.sha256(data).digest()
    em = b"\x00\x01" + b"\xff" * (k - len(t) - 3) + b"\x00" + t
    return pow(int.from_bytes(em, "big"), key["d"], key["n"]).to_bytes(k, "big")


def self_signed_cert(key, cn, dns_names, days=3650):
    name = der_seq(der_set(der_seq(der_oid("2.5.4.3"), der_utf8(cn))))
    now = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=1)
    spki = der_seq(der_seq(der_oid("1.2.840.113549.1.1.1"), b"\x05\x00"),
                   der_bitstring(der_seq(der_int(key["n"]), der_int(key["e"]))))
    san = der_seq(*[_tlv(0x82, d.encode()) for d in dns_names])
    exts = _tlv(0xA3, der_seq(der_seq(der_oid("2.5.29.17"), der_octets(san))))
    tbs = der_seq(_tlv(0xA0, der_int(2)), der_int(secrets.randbits(63)), SHA256_RSA, name,
                  der_seq(der_time(now), der_time(now + datetime.timedelta(days=days))), name, spki, exts)
    return der_seq(tbs, SHA256_RSA, der_bitstring(_sign(key, tbs)))


def ensure(cert_path, key_path):
    """Creates key and certificate if they are missing."""
    if os.path.exists(cert_path) and os.path.exists(key_path):
        return False
    os.makedirs(os.path.dirname(cert_path), exist_ok=True)
    key = rsa_key()
    priv = der_seq(der_int(0), *(der_int(key[f]) for f in ("n", "e", "d", "p", "q", "dp", "dq", "qi")))
    cert = self_signed_cert(key, "*.gameloft.com", ["*.gameloft.com", "gameloft.com", "*.gaia.gameloft.com"])
    with open(key_path, "w") as f:
        f.write(_pem("RSA PRIVATE KEY", priv))
    with open(cert_path, "w") as f:
        f.write(_pem("CERTIFICATE", cert))
    return True
