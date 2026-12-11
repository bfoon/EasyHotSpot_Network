"""Keys and signatures for the EHS Social ledger.

Every account and every box has an Ed25519 key pair. Transactions are signed by their account, blocks by the box
that made them; anyone can check both with the public key alone. Direct messages are sealed to the receiver's
X25519 key (ECDH + HKDF + AES-256-GCM): the ledger carries only ciphertext.
"""
import base64
import hashlib
import json
import os

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey, X25519PublicKey
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

RAW = serialization.Encoding.Raw
PUB = serialization.PublicFormat.Raw
PRIV = serialization.PrivateFormat.Raw
NOENC = serialization.NoEncryption()


def canonical(obj):
    """The one byte string a JSON value signs as: sorted keys, no spaces, UTF-8."""
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()


def sha(data):
    return hashlib.sha256(data if isinstance(data, bytes) else canonical(data)).hexdigest()


def new_keys():
    """(ed25519 private hex, public hex, x25519 private hex, public hex)."""
    sk = Ed25519PrivateKey.generate()
    xk = X25519PrivateKey.generate()
    return (sk.private_bytes(RAW, PRIV, NOENC).hex(), sk.public_key().public_bytes(RAW, PUB).hex(),
            xk.private_bytes(RAW, PRIV, NOENC).hex(), xk.public_key().public_bytes(RAW, PUB).hex())


def sign(priv_hex, data):
    return Ed25519PrivateKey.from_private_bytes(bytes.fromhex(priv_hex)).sign(data).hex()


def verify(pub_hex, data, sig_hex):
    try:
        Ed25519PublicKey.from_public_bytes(bytes.fromhex(pub_hex)).verify(bytes.fromhex(sig_hex), data)
        return True
    except Exception:
        return False


def account_id(pub_hex):
    """A short, anonymous name for a key: what people see instead of who they are."""
    return "anon-" + hashlib.sha256(bytes.fromhex(pub_hex)).hexdigest()[:10]


def _kdf(shared, info):
    return HKDF(algorithm=hashes.SHA256(), length=32, salt=None, info=info).derive(shared)


def seal(to_xpub_hex, text):
    """Encrypt for one receiver. Returns {eph, n, ct} (hex/base64) — only their X25519 key opens it."""
    eph = X25519PrivateKey.generate()
    shared = eph.exchange(X25519PublicKey.from_public_bytes(bytes.fromhex(to_xpub_hex)))
    key = _kdf(shared, b"ehs-social-dm")
    n = os.urandom(12)
    ct = AESGCM(key).encrypt(n, text.encode(), None)
    return {"eph": eph.public_key().public_bytes(RAW, PUB).hex(), "n": n.hex(), "ct": base64.b64encode(ct).decode()}


def open_sealed(xpriv_hex, box):
    try:
        k = X25519PrivateKey.from_private_bytes(bytes.fromhex(xpriv_hex))
        shared = k.exchange(X25519PublicKey.from_public_bytes(bytes.fromhex(box["eph"])))
        return AESGCM(_kdf(shared, b"ehs-social-dm")).decrypt(bytes.fromhex(box["n"]), base64.b64decode(box["ct"]), None).decode()
    except Exception:
        return None


def lock_key(priv_hex, password):
    """A wallet's private key, encrypted with its owner's password (scrypt, then AES-256-GCM)."""
    from cryptography.hazmat.primitives.kdf.scrypt import Scrypt
    salt, n = os.urandom(16), os.urandom(12)
    k = Scrypt(salt=salt, length=32, n=2 ** 15, r=8, p=1).derive(password.encode())
    return {"kdf": "scrypt-15-8-1", "salt": salt.hex(), "n": n.hex(),
            "ct": AESGCM(k).encrypt(n, bytes.fromhex(priv_hex), b"ehs-wallet").hex()}


def unlock_key(box, password):
    """The private key, or None when the password is wrong."""
    from cryptography.hazmat.primitives.kdf.scrypt import Scrypt
    try:
        k = Scrypt(salt=bytes.fromhex(box["salt"]), length=32, n=2 ** 15, r=8, p=1).derive(password.encode())
        return AESGCM(k).decrypt(bytes.fromhex(box["n"]), bytes.fromhex(box["ct"]), b"ehs-wallet").hex()
    except Exception:
        return None


def pub_of(priv_hex):
    return Ed25519PrivateKey.from_private_bytes(bytes.fromhex(priv_hex)).public_key().public_bytes(RAW, PUB).hex()


WORDS_A = ("Swift Calm Bright Brave Quiet Lucky Golden Silver Wise Bold Gentle Happy Clever Sunny Royal Jolly Noble "
           "Proud Rapid Steady Tidy Witty Zesty Mellow Breezy Cosmic Daring Eager Fancy Hearty").split()
WORDS_B = ("Baobab Mango Kora Pelican Hippo Gazelle Falcon Heron Cashew Palm River Dune Lion Turtle Monkey Eagle "
           "Crane Ostrich Okapi Kingfisher Mahogany Cola Kapok Hornbill Crocodile Dolphin Zebra Leopard Bongo Ibis").split()


def nickname():
    """Made up by the box: says nothing about who someone is."""
    import secrets
    return f"{secrets.choice(WORDS_A)}{secrets.choice(WORDS_B)}-{secrets.randbelow(9000) + 1000}"


def protect(secret_hex):
    """Private keys at rest: encrypted with the box's own secret."""
    from apps.devices.models import encrypt
    return encrypt(secret_hex)


def unprotect(blob):
    from apps.devices.models import decrypt
    return decrypt(blob)
