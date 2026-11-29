"""Seal an app page so it can sit in this public repo.

Anyone can seal (the public key is in keys/apps_public.b64); only the GitHub
Action can open it (private key = repo secret APPS_PRIVATE_KEY). So the
publisher needs no secret at all: no token, no key, no passcode in any prompt.

Scheme: X25519 (ephemeral) + HKDF-SHA256 + AES-256-GCM.
Sealed file = JSON {"v":1,"epk":b64,"iv":b64,"ct":b64}.

Usage:
  python scripts/seal.py seal <page.html> <out.sealed>        # publisher
  python scripts/seal.py open <in.sealed> <out.html>          # Action only
  python scripts/seal.py keygen <private_out> <public_out>    # one time
"""
import base64
import json
import os
import sys

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey, X25519PublicKey
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

HERE = os.path.dirname(os.path.abspath(__file__))
PUB_PATH = os.path.join(HERE, "..", "keys", "apps_public.b64")
INFO = b"madison-apps-v1"
RAW = dict(encoding=serialization.Encoding.Raw, format=serialization.PublicFormat.Raw)
b64e = lambda b: base64.b64encode(b).decode()
b64d = base64.b64decode


def _kdf(shared, epk):
    return HKDF(algorithm=hashes.SHA256(), length=32, salt=epk, info=INFO).derive(shared)


def seal_bytes(data, pub_raw):
    eph = X25519PrivateKey.generate()
    epk = eph.public_key().public_bytes(**RAW)
    key = _kdf(eph.exchange(X25519PublicKey.from_public_bytes(pub_raw)), epk)
    iv = os.urandom(12)
    return {"v": 1, "epk": b64e(epk), "iv": b64e(iv), "ct": b64e(AESGCM(key).encrypt(iv, data, INFO))}


def open_bytes(obj, priv_raw):
    priv = X25519PrivateKey.from_private_bytes(priv_raw)
    epk = b64d(obj["epk"])
    key = _kdf(priv.exchange(X25519PublicKey.from_public_bytes(epk)), epk)
    return AESGCM(key).decrypt(b64d(obj["iv"]), b64d(obj["ct"]), INFO)


def private_key():
    k = os.environ.get("APPS_PRIVATE_KEY", "").strip()
    if not k:
        sys.exit("APPS_PRIVATE_KEY is not set")
    raw = b64d(k)
    if len(raw) != 32:
        sys.exit("APPS_PRIVATE_KEY must be 32 bytes (base64)")
    return raw


def main(argv):
    if len(argv) == 4 and argv[1] == "seal":
        with open(PUB_PATH) as f:
            pub = b64d(f.read().strip())
        with open(argv[2], "rb") as f:
            obj = seal_bytes(f.read(), pub)
        with open(argv[3], "w") as f:
            json.dump(obj, f)
    elif len(argv) == 4 and argv[1] == "open":
        with open(argv[2]) as f:
            data = open_bytes(json.load(f), private_key())
        with open(argv[3], "wb") as f:
            f.write(data)
    elif len(argv) == 4 and argv[1] == "keygen":
        priv = X25519PrivateKey.generate()
        raw = priv.private_bytes(serialization.Encoding.Raw, serialization.PrivateFormat.Raw,
                                 serialization.NoEncryption())
        with open(argv[2], "w") as f:
            f.write(b64e(raw) + "\n")
        with open(argv[3], "w") as f:
            f.write(b64e(priv.public_key().public_bytes(**RAW)) + "\n")
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main(sys.argv)
