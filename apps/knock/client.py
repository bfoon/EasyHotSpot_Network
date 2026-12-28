"""Talking to Knock-Knock (its boxlink app). Everything the box asks for is asked here."""
import ipaddress
import json
from urllib.parse import urlsplit

import requests

MAX = 80 * 1024 * 1024


class KnockError(Exception):
    def __init__(self, message, status=0, data=None):
        super().__init__(message)
        self.status, self.data = status, data or {}


def clean_url(url):
    """https, or http inside the own network (a test server). → the address without a path"""
    u = urlsplit((url or "").strip() if "://" in (url or "") else "https://" + (url or "").strip())
    host = u.hostname or ""
    if u.scheme not in ("http", "https") or not host or u.username or u.password:
        raise KnockError("That is not an address like https://nokknock.app.")
    if u.scheme == "http":
        try:
            near = ipaddress.ip_address(host).is_private
        except ValueError:
            near = host == "localhost" or host.endswith((".local", ".lan")) or "." not in host
        if not near:
            raise KnockError("Use https:// – your key must not travel in the open.")
    return f"{u.scheme}://{u.netloc}"


def call(url, path, key="", body=None, files=None, data=None, timeout=(8, 40)):
    h = {"Accept": "application/json", "User-Agent": "EasyHotSpot"}
    if key:
        h["Authorization"] = "Box " + key
    try:
        r = requests.request("GET" if body is None and files is None else "POST", f"{url}/box/api/{path}", headers=h, json=body, files=files, data=data, timeout=timeout, stream=True, allow_redirects=False)
        raw = b""
        for part in r.iter_content(1 << 16):
            raw += part
            if len(raw) > MAX:
                raise KnockError("That is larger than 80 MB.")
    except requests.RequestException:
        raise KnockError("Knock-Knock cannot be reached. Is the box online?") from None
    if r.status_code == 200 and "json" not in r.headers.get("Content-Type", ""):
        try:
            return raw, json.loads(r.headers.get("X-Box-Info") or "{}")
        except ValueError:
            return raw, {}
    try:
        d = json.loads(raw or b"{}")
    except ValueError:
        d = {}
    if r.status_code == 404 and not d:
        raise KnockError("This Knock-Knock does not know boxes yet. It has to be updated first (its “boxlink” part).", 404)
    if r.status_code != 200 or not d.get("ok"):
        raise KnockError(str(d.get("error") or f"Knock-Knock answered with an error ({r.status_code}).")[:400], r.status_code, d)
    return d


class Knock:
    """One person's account."""

    def __init__(self, account):
        self.a = account

    def __call__(self, path, **kw):
        from .models import KnockAccount
        try:
            out = call(self.a.url, path, self.a.key, **kw)
        except KnockError as e:
            if e.status == 401:
                KnockAccount.objects.filter(pk=self.a.pk).update(broken=True, error=str(e)[:300])
            raise
        if self.a.broken or self.a.error:
            KnockAccount.objects.filter(pk=self.a.pk).update(broken=False, error="")
            self.a.broken, self.a.error = False, ""
        return out

    def send(self, path, name, data, mime="application/octet-stream", timeout=(8, 240), **post):
        return self(path, files={"file": (name.encode("ascii", "replace").decode(), data, mime)}, data={k: str(v) for k, v in post.items() if v not in (None, "", False)}, timeout=timeout)
