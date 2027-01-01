"""The open line: one small service holds a connection of every phone, so a message rings at once and no phone asks again and again.

The website itself only drops a signed note to it (UDP on 127.0.0.1, never waits, never fails). The line (server.py) hands the note
to the phones it is for. Nothing is kept there. When the service is down, the apps ask every few seconds instead."""
import hashlib
import hmac
import json
import socket
import time

from django.conf import settings
from django.core import signing
from django.db import transaction

PORT = 7493
PATH = "/api/v1/pocket/line/"
SALT = "chat.line"
AGE = 3600


def key():
    return hashlib.sha256(b"chat.line:" + settings.SECRET_KEY.encode()).digest()


def pack(d):
    b = json.dumps({**d, "_": int(time.time())}, separators=(",", ":")).encode()
    return hmac.new(key(), b, hashlib.sha256).digest() + b


def unpack(b):
    if len(b) < 34 or not hmac.compare_digest(hmac.new(key(), b[32:], hashlib.sha256).digest(), b[:32]):
        return None
    try:
        d = json.loads(b[32:])
    except ValueError:
        return None
    return d if abs(time.time() - d.get("_", 0)) < 30 else None


def _drop(d):
    try:
        b = pack(d)
        if len(b) < 60000:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
                s.sendto(b, ("127.0.0.1", getattr(settings, "CHAT_LINE_PORT", PORT)))
    except OSError:
        pass


def ring(uids, **ev):
    """Tell these people's phones, once what it is about is really in the database."""
    uids = [int(u) for u in uids]
    if uids:
        transaction.on_commit(lambda: _drop({"to": uids, "ev": ev}))


def room(rid, uids=None):
    """Who may speak to each other directly over the line: the people of one call. None: it is over."""
    transaction.on_commit(lambda: _drop({"room": str(rid), "users": [int(u) for u in uids] if uids is not None else None}))


def ticket(user, hidden=False):
    return signing.dumps([user.pk, 1 if hidden else 0], salt=SALT, compress=True)


def whose(t):
    """→ (user id, hidden) or None"""
    try:
        uid, hidden = signing.loads(str(t or ""), salt=SALT, max_age=AGE)
        return int(uid), bool(hidden)
    except (signing.BadSignature, ValueError, TypeError):
        return None


def up():
    """Does the service answer?"""
    try:
        with socket.create_connection(("127.0.0.1", getattr(settings, "CHAT_LINE_PORT", PORT)), .4) as s:
            s.sendall(b"GET /up HTTP/1.1\r\nHost: x\r\nConnection: close\r\n\r\n")
            return b" 204 " in s.recv(64)
    except OSError:
        return False
