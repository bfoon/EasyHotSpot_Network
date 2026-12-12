"""Where a repository lives: a folder (the box's disk, a USB / internal disk, a mounted NAS or Windows share), an
SFTP server, or another EasyHotSpot box (see services/peer.py).  All speak the same five verbs."""
import hashlib
import hmac
import io
import os
import threading
import time
from pathlib import Path


class BackendError(Exception):
    pass


class Throttle:
    """Bytes per second limit shared by all threads (0 = unlimited)."""

    def __init__(self, bps=0):
        self.bps, self.lock, self.t, self.allow = bps, threading.Lock(), time.monotonic(), 0.0

    def take(self, n):
        if not self.bps:
            return
        with self.lock:
            now = time.monotonic()
            self.allow = min(self.bps, self.allow + (now - self.t) * self.bps) - n
            self.t = now
            wait = -self.allow / self.bps if self.allow < 0 else 0
        if wait > 0:
            time.sleep(min(wait, 30))


class LocalBackend:
    remote = False

    def __init__(self, root):
        self.root = Path(root)

    def _p(self, name):
        if ".." in name.split("/") or name.startswith("/"):
            raise BackendError("bad name")
        return self.root / name

    def put(self, name, data):
        p = self._p(name)
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_name(p.name + ".part")
        with open(tmp, "wb") as fh:
            fh.write(data)
            fh.flush()
            if len(data) > 1 << 20:
                os.fsync(fh.fileno())
        os.replace(tmp, p)

    def get(self, name, offset=0, length=None):
        try:
            with open(self._p(name), "rb") as fh:
                if offset:
                    fh.seek(offset)
                return fh.read() if length is None else fh.read(length)
        except FileNotFoundError:
            raise BackendError(f"missing: {name}") from None
        except OSError as e:
            raise BackendError(f"cannot read {name}: {e.strerror or e}") from None

    def list(self, prefix):
        base, out = self._p(prefix), []
        if not base.exists():
            return out
        for d, _dirs, files in os.walk(base):
            for f in files:
                if f.endswith(".part"):
                    continue
                p = Path(d) / f
                try:
                    out.append((p.relative_to(self.root).as_posix(), p.stat().st_size))
                except OSError:
                    pass
        return out

    def delete(self, name):
        try:
            self._p(name).unlink()
        except FileNotFoundError:
            pass

    def exists(self, name):
        return self._p(name).exists()

    def free(self):
        try:
            st = os.statvfs(self.root)
            return st.f_bavail * st.f_frsize, st.f_blocks * st.f_frsize
        except OSError:
            return None, None

    def close(self):
        pass


class SftpBackend:
    remote = True

    def __init__(self, host, port, user, password, path, throttle=None):
        self.args, self.path, self.throttle = (host, int(port or 22), user, password), path.rstrip("/") or ".", throttle
        self.local = threading.local()
        self.made = set()

    def _sftp(self):
        s = getattr(self.local, "s", None)
        if s is None:
            import paramiko
            host, port, user, pw = self.args
            try:
                t = paramiko.Transport((host, port))
                t.connect(username=user, password=pw)
                t.set_keepalive(30)
                s = self.local.s = paramiko.SFTPClient.from_transport(t)
            except Exception as e:
                raise BackendError(f"cannot sign in to {host}: {e}") from None
        return s

    def _mk(self, s, d):
        if d in self.made or d in ("", "."):
            return
        self._mk(s, os.path.dirname(d))
        try:
            s.stat(d)
        except OSError:
            try:
                s.mkdir(d)
            except OSError:
                pass
        self.made.add(d)

    def put(self, name, data):
        s, full = self._sftp(), f"{self.path}/{name}"
        self._mk(s, os.path.dirname(full))
        if self.throttle:
            self.throttle.take(len(data))
        with s.open(full + ".part", "wb") as fh:
            fh.set_pipelined(True)
            fh.write(data)
        try:
            s.posix_rename(full + ".part", full)
        except OSError:
            try:
                s.remove(full)
            except OSError:
                pass
            s.rename(full + ".part", full)

    def get(self, name, offset=0, length=None):
        try:
            with self._sftp().open(f"{self.path}/{name}", "rb") as fh:
                if offset:
                    fh.seek(offset)
                fh.prefetch() if length is None and not offset else None
                return fh.read() if length is None else fh.read(length)
        except OSError:
            raise BackendError(f"missing: {name}") from None

    def list(self, prefix):
        s, out = self._sftp(), []

        def walk(rel):
            try:
                items = s.listdir_attr(f"{self.path}/{rel}")
            except OSError:
                return
            for it in items:
                r = f"{rel}/{it.filename}"
                if (it.st_mode or 0) & 0o40000:
                    walk(r)
                elif not it.filename.endswith(".part"):
                    out.append((r, it.st_size))
        walk(prefix.rstrip("/"))
        return out

    def delete(self, name):
        try:
            self._sftp().remove(f"{self.path}/{name}")
        except OSError:
            pass

    def exists(self, name):
        try:
            self._sftp().stat(f"{self.path}/{name}")
            return True
        except OSError:
            return False

    def free(self):
        return None, None

    def close(self):
        s = getattr(self.local, "s", None)
        if s is not None:
            s.close()
            self.local.s = None


class PeerBackend:
    """Another EasyHotSpot box that keeps this box's repository (colocation).  Every request is signed with the
    pairing secret (HMAC over method, name, time and the body's hash): the secret itself never travels, a recorded
    request cannot be replayed later, and what travels is already sealed — safe even over plain http."""
    remote = True

    def __init__(self, url, peer_id, secret, throttle=None, verify=True, session=None):
        import requests
        self.url, self.id, self.secret, self.throttle = url.rstrip("/"), peer_id, secret.encode(), throttle
        self.s, self.verify = session or requests.Session(), verify

    def _call(self, method, name, data=b"", params=None, headers=None, ok=(200, 204)):
        ts = str(int(time.time()))
        msg = "\n".join([method, name, ts, hashlib.sha256(data).hexdigest()]).encode()
        h = {"X-EHS-Peer": self.id, "X-EHS-Time": ts, "X-EHS-Sign": hmac.new(self.secret, msg, "sha256").hexdigest(),
             "Content-Type": "application/octet-stream", **(headers or {})}
        last = None
        for attempt in range(4):
            try:
                r = self.s.request(method, f"{self.url}/api/v1/vault/peer/o/{name}", data=data, params=params,
                                   headers=h, timeout=(15, 300), verify=self.verify)
            except Exception as e:
                last = BackendError(f"the partner box does not answer: {e.__class__.__name__}")
                time.sleep(1.5 * (attempt + 1))
                continue
            if r.status_code in ok:
                return r
            if r.status_code == 404:
                raise BackendError(f"missing: {name}")
            try:
                why = r.json().get("error", "")
            except ValueError:
                why = r.text[:120]
            last = BackendError(f"the partner box refused ({r.status_code}): {why}")
            if r.status_code < 500:
                break
            time.sleep(1.5 * (attempt + 1))
        raise last

    def put(self, name, data):
        if self.throttle:
            self.throttle.take(len(data))
        self._call("PUT", name, bytes(data))

    def get(self, name, offset=0, length=None):
        h = {}
        if offset or length is not None:
            h["Range"] = f"bytes={offset}-{'' if length is None else offset + length - 1}"
        return self._call("GET", name, headers=h, ok=(200, 206)).content

    def list(self, prefix):
        return [(x[0], x[1]) for x in self._call("GET", "", params={"list": prefix}).json()["items"]]

    def delete(self, name):
        self._call("DELETE", name)

    def exists(self, name):
        try:
            self._call("HEAD", name)
            return True
        except BackendError as e:
            if "missing" in str(e):
                return False
            raise

    def free(self):
        try:
            j = self._call("GET", "", params={"info": "1"}).json()
            return j.get("free"), j.get("quota")
        except BackendError:
            return None, None

    def close(self):
        self.s.close()


class MemoryIO(io.BytesIO):
    pass
