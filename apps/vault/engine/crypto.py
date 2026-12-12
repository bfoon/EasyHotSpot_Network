"""Keys and sealing.  One random master key per repository; nothing leaves the box unsealed.
  * pieces are sealed with AES-256-GCM (a fresh nonce each; the piece's id is bound in, so pieces cannot be swapped);
  * a piece's id is a keyed BLAKE2b of its content — the same content gives the same id (deduplication) but someone
    holding the disk cannot test "is this file in there?" without the key;
  * the master key is wrapped twice: by the password (scrypt) and by a printed recovery key."""
import base64
import hashlib
import json
import os
import secrets

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

try:
    import zstandard as _zstd
except ImportError:                                  # pragma: no cover - zlib keeps the format readable everywhere
    _zstd = None
import threading
import zlib

_local = threading.local()


class KeyError_(Exception):
    pass


def compress(data, level=3):
    if len(data) < 64:
        return b"\x00" + data
    if _zstd:
        c = getattr(_local, "c", None)
        if c is None:
            c = _local.c = _zstd.ZstdCompressor(level=level)
        out = c.compress(data)
        tag = b"\x02"
    else:
        out, tag = zlib.compress(data, 1), b"\x01"
    return tag + out if len(out) < len(data) * 0.97 else b"\x00" + data


def decompress(data):
    tag, body = data[:1], data[1:]
    if tag == b"\x00":
        return bytes(body)
    if tag == b"\x01":
        return zlib.decompress(body)
    if tag == b"\x02":
        if not _zstd:
            raise RuntimeError("this backup was compressed with zstd: install the 'zstandard' package")
        d = getattr(_local, "d", None)
        if d is None:
            d = _local.d = _zstd.ZstdDecompressor()
        return d.decompress(body)
    raise ValueError("unknown compression")


class Keys:
    def __init__(self, master):
        self.master = master
        self.enc = AESGCM(self._sub(b"enc"))
        self.idk = self._sub(b"id")

    def _sub(self, what):
        return hashlib.blake2b(what, key=self.master, digest_size=32).digest()

    def chunk_id(self, data):
        return hashlib.blake2b(data, key=self.idk, digest_size=32).digest()

    def seal(self, data, aad=b""):
        nonce = os.urandom(12)
        return nonce + self.enc.encrypt(nonce, data, aad)

    def open(self, blob, aad=b""):
        try:
            return self.enc.decrypt(bytes(blob[:12]), bytes(blob[12:]), aad)
        except InvalidTag:
            raise ValueError("a piece of the backup is damaged or was changed") from None


def _kdf(secret, salt, n):
    return hashlib.scrypt(secret.encode(), salt=salt, n=n, r=8, p=1, maxmem=128 * 1024 * 1024, dklen=32)


def wrap(master, secret, kind, n=2 ** 15):
    salt, nonce = os.urandom(16), os.urandom(12)
    ct = AESGCM(_kdf(secret, salt, n)).encrypt(nonce, master, kind.encode())
    b = lambda x: base64.b64encode(x).decode()
    return {"kind": kind, "n": n, "salt": b(salt), "nonce": b(nonce), "key": b(ct)}


def unwrap(slot, secret):
    d = base64.b64decode
    try:
        return AESGCM(_kdf(secret, d(slot["salt"]), slot["n"])).decrypt(d(slot["nonce"]), d(slot["key"]),
                                                                       slot["kind"].encode())
    except InvalidTag:
        raise KeyError_("wrong password or recovery key") from None


def new_recovery_key():
    raw = base64.b32encode(secrets.token_bytes(20)).decode()          # 160 bits, 32 letters
    return "-".join(raw[i:i + 4] for i in range(0, 32, 4))


def norm_recovery(text):
    t = "".join(ch for ch in (text or "").upper() if ch.isalnum())
    return "-".join(t[i:i + 4] for i in range(0, len(t), 4))


def new_master():
    return os.urandom(32)


def dumps(obj):
    return json.dumps(obj, separators=(",", ":")).encode()
