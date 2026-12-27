"""Git over SSH (Code › Connect & editors): `git clone git@box:name.git` with a key, from the office, from home through
the box's own tunnel, from any editor.

Each person adds their public key; a repository can have deploy keys (one repository, clone only or push too). The
root helper keeps sshd's key file in step (agent/gitssh.py): every line runs ``ehs git-serve <key id>`` and nothing
else, and that (``serve``) checks the same rights as Git over HTTP — read with any role that may see Code, push as
admin or developer, protected branches only through merge requests (the repositories' own hook), pipelines after a
push.
"""
import base64
import hashlib
import logging
import os
import re
import secrets
import struct
import subprocess
import sys

from django.utils import timezone

log = logging.getLogger("forge.ssh")
SERVE = "/usr/local/sbin/ehs-git-serve"
TYPES = {"ssh-ed25519": "Ed25519", "ssh-rsa": "RSA", "ecdsa-sha2-nistp256": "ECDSA", "ecdsa-sha2-nistp384": "ECDSA",
         "ecdsa-sha2-nistp521": "ECDSA", "sk-ssh-ed25519@openssh.com": "Ed25519 security key",
         "sk-ecdsa-sha2-nistp256@openssh.com": "ECDSA security key"}
CMD = re.compile(r"^(git-upload-pack|git-receive-pack|git-upload-archive) '?/?(?:~/)?(?:git/)?"
                 r"([a-z0-9][a-z0-9._-]{0,59}?)(?:\.git)?/?'?$")


class KeyError_(ValueError):
    pass


# ------------------------------------------------------------------ keys
def _strings(blob):
    out, i = [], 0
    while i + 4 <= len(blob) and len(out) < 6:
        n = struct.unpack(">I", blob[i:i + 4])[0]
        if n > len(blob) - i - 4:
            break
        out.append(blob[i + 4:i + 4 + n])
        i += 4 + n
    return out


def parse(text):
    """A public key as people paste it (OpenSSH one line, or the RFC 4716 block PuTTY shows).
    → {kind, key, comment, fingerprint, bits}"""
    text = (text or "").strip()
    if "PRIVATE KEY" in text:
        raise KeyError_("That is a private key — never give it to anyone. Paste the .pub file (the public key) instead.")
    if text.startswith("---- BEGIN SSH2 PUBLIC KEY ----"):
        body, comment = [], ""
        for ln in text.splitlines()[1:]:
            ln = ln.strip()
            if ln.startswith("----"):
                break
            if ":" in ln:
                if ln.lower().startswith("comment:"):
                    comment = ln.split(":", 1)[1].strip().strip('"')
                continue
            body.append(ln)
        b64 = "".join(body)
        try:
            kind = _strings(base64.b64decode(b64))[0].decode()
        except (ValueError, IndexError, UnicodeDecodeError):
            raise KeyError_("That does not look like an SSH public key.") from None
        parts = [kind, b64, comment]
    else:
        parts = text.split(None, 2)
        if len(parts) < 2:
            raise KeyError_("Paste the whole line: it starts with ssh-ed25519, ssh-rsa or ecdsa-…")
        if parts[0] not in TYPES and len(parts) == 3 and parts[1] in TYPES:
            raise KeyError_("Paste the key alone, without options in front of it.")
    kind, b64 = parts[0], parts[1]
    if kind == "ssh-dss":
        raise KeyError_("DSA keys are too weak and refused by modern SSH. Make a new key: ssh-keygen -t ed25519")
    if kind not in TYPES:
        raise KeyError_(f"Unknown key type {kind[:30]!r}.")
    try:
        blob = base64.b64decode(b64, validate=True)
    except ValueError:
        raise KeyError_("The key is damaged (it is not base64) — copy it again.") from None
    fields = _strings(blob)
    if not fields or fields[0].decode(errors="replace") != kind:
        raise KeyError_("The key is damaged (its type does not match) — copy it again.")
    bits = 256
    if kind == "ssh-rsa":
        bits = int.from_bytes(fields[2], "big").bit_length() if len(fields) > 2 else 0
        if bits < 2048:
            raise KeyError_(f"This RSA key has only {bits} bits; 2048 at least. Better: ssh-keygen -t ed25519")
    elif kind.startswith("ecdsa"):
        bits = int(kind[-3:])
    comment = re.sub(r"[^A-Za-z0-9 ._@+:-]", "", (parts[2] if len(parts) > 2 else "").strip())[:80].strip()
    fp = "SHA256:" + base64.b64encode(hashlib.sha256(blob).digest()).decode().rstrip("=")
    return {"kind": kind, "key": b64, "comment": comment, "fingerprint": fp, "bits": bits}


def add(user, text, name="", repo=None, write=False):
    from ..models import SshKey
    k = parse(text)
    if SshKey.objects.filter(fingerprint=k["fingerprint"]).exists():
        raise KeyError_("This key is already on the box (each key can belong to one person or repository only).")
    obj = SshKey.objects.create(user=None if repo else user, repo=repo, write=bool(repo and write),
                                name=(name or k["comment"] or TYPES[k["kind"]] + " key")[:60], kind=k["kind"],
                                key=k["key"], comment=k["comment"], fingerprint=k["fingerprint"],
                                keyid=secrets.token_hex(8), bits=k["bits"])
    sync()
    return obj


def remove(key):
    key.delete()
    sync()


def line(k):
    return (f'command="{SERVE} k{k.keyid}",restrict {k.kind} {k.key}' + (f" {k.comment}" if k.comment else "")).strip()


def render():
    """The key file: keys of people who may still use Code, and deploy keys."""
    from apps.core.models import role_of

    from ..githttp import READ_ROLES
    from ..models import SshKey
    out = []
    for k in SshKey.objects.select_related("user", "repo").order_by("created"):
        if k.repo_id or (k.user_id and k.user.is_active and role_of(k.user) in READ_ROLES):
            out.append(line(k))
    return "\n".join(out) + ("\n" if out else "")


def sync():
    """Hand the key file to root (only while Git over SSH is on)."""
    from ..models import ForgeSettings
    if not ForgeSettings.get().ssh_enabled:
        return False
    try:
        from agent import client
        client.call("gitssh_keys", text=render(), timeout=30)
        return True
    except Exception:                                      # noqa: BLE001 - the daily sync tries again
        log.exception("git ssh: could not update the key file")
        return False


def status(refresh=False):
    from django.core.cache import cache
    st = None if refresh else cache.get("ehs:gitssh:status")
    if st is None:
        try:
            from agent import client
            st = client.call("gitssh_status", timeout=30) or {}
        except Exception as e:                             # noqa: BLE001
            st = {"enabled": False, "error": str(e)[:200]}
        cache.set("ehs:gitssh:status", st, 60)
    return st


def enable(on=True):
    from django.core.cache import cache

    from agent import client

    from ..models import ForgeSettings
    s = ForgeSettings.get()
    if on:
        st = client.call("gitssh_enable", timeout=120)
        s.ssh_enabled, s.ssh_user = True, st.get("user") or "git"
        s.save(update_fields=["ssh_enabled", "ssh_user", "updated"])
        sync()
    else:
        st = client.call("gitssh_disable", timeout=60)
        s.ssh_enabled = False
        s.save(update_fields=["ssh_enabled", "updated"])
    cache.delete("ehs:gitssh:status")
    return st


# ------------------------------------------------------------------ what a key may do
def rights(k, repo):
    """(who, can_read, can_write) — the same as Git over HTTP."""
    from apps.core.models import role_of

    from ..githttp import READ_ROLES, WRITE_ROLES
    if k.repo_id:
        mine = k.repo_id == repo.pk
        return f"deploy key {k.name}", mine, mine and k.write
    if not (k.user_id and k.user.is_active):
        return "", False, False
    role = role_of(k.user)
    return k.user.get_username(), role in READ_ROLES or repo.public, role in WRITE_ROLES


def _say(text):
    sys.stderr.write(text.rstrip("\n") + "\n")
    sys.stderr.flush()


def readable(k):
    from ..models import Repo
    return [r for r in Repo.objects.order_by("name") if rights(k, r)[1]]


def serve(keyid, command, connection="", stdin=None, stdout=None):
    """What an SSH key runs. → exit code. stdin/stdout are git's own protocol: only git writes there."""
    logging.getLogger().setLevel(logging.WARNING)
    from apps.core.modules import is_enabled

    from ..models import ForgeSettings, Repo, SshKey
    from . import git as G
    k = SshKey.objects.select_related("user", "repo").filter(keyid=(keyid or "").removeprefix("k")).first()
    if k is None or not is_enabled("forge") or not ForgeSettings.get().ssh_enabled:
        _say("EasyHotSpot: this key is not allowed on the box any more.")
        return 1
    who = k.user.get_username() if k.user_id else f"deploy key {k.name}"
    SshKey.objects.filter(pk=k.pk).update(last_used=timezone.now(), last_from=(connection.split() or [""])[0][:60])
    command = (command or "").strip()
    if not command:
        names = [r.name for r in readable(k)]
        _say(f"Hi {who}! This is EasyHotSpot Git — there is no shell here, only git.\n"
             + (f"You can reach: {', '.join(names[:12])}{' …' if len(names) > 12 else ''}\n" if names else
                "No repository is open to you yet.\n")
             + (f"Clone with:  git clone {ForgeSettings.get().ssh_user}@<this box>:{names[0]}.git" if names else ""))
        return 0
    m = CMD.match(command)
    if not m:
        _say("EasyHotSpot: this key can only be used by git (clone, fetch, pull, push).")
        return 1
    verb, name = m.group(1), m.group(2)
    repo = Repo.objects.filter(name=name).first()
    if repo is None or not G.path(repo).exists():
        names = [r.name for r in readable(k)][:8]
        _say(f"EasyHotSpot: there is no repository called {name!r} here." +
             (f" Yours: {', '.join(names)}" if names else ""))
        return 1
    who, can_read, can_write = rights(k, repo)
    push = verb == "git-receive-pack"
    if not can_read or (push and not can_write):
        _say(f"EasyHotSpot: {who or 'this key'} may {'not push to' if can_read else 'not read'} {repo.name}."
             + (" Ask an admin for the developer role." if can_read and not k.repo_id else ""))
        return 1
    env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": str(G.base()), "GIT_CONFIG_NOSYSTEM": "1",
           "LC_ALL": "C.UTF-8", "REMOTE_USER": who, "EHS_GIT_USER": who}
    if os.environ.get("GIT_PROTOCOL"):
        env["GIT_PROTOCOL"] = os.environ["GIT_PROTOCOL"]
    before = G.refs(repo) if push else None
    try:
        rc = subprocess.call([verb, str(G.path(repo))], env=env, stdin=stdin, stdout=stdout)
    except FileNotFoundError:
        _say("EasyHotSpot: git is not installed on the box.")
        return 1
    if push and rc == 0:
        try:
            from . import ci
            ci.after_push(repo, before, G.refs(repo), who)
        except Exception:                                  # noqa: BLE001 - the push itself succeeded
            log.exception("after an SSH push")
    return rc


# ------------------------------------------------------------------ how to reach the box
def addresses(request=None):
    """Where a computer can reach the box: [{kind, host, label, note}] best first."""
    out, seen = [], set()

    def add_(kind, host, label, note=""):
        if host and host not in seen:
            seen.add(host)
            out.append({"kind": kind, "host": host, "label": label, "note": note})
    if request is not None:
        host = request.get_host().rsplit(":", 1)[0].strip("[]")
        add_("here", host, "The address you are using now")
    try:
        from apps.link.services import reach
        for a in reach.lan_addresses():
            add_("lan", a["ip"], f"In the office ({a['network']})")
    except Exception:                                      # noqa: BLE001
        pass
    try:
        from apps.core.modules import is_enabled
        if is_enabled("link"):
            from apps.link.models import LinkSettings
            s = LinkSettings.get()
            if s.subnet:
                add_("tunnel", s.box_ip, "Through the box's tunnel, from anywhere", "only for a computer that joined the tunnel (below); others get no answer")
    except Exception:                                      # noqa: BLE001
        pass
    return out


def ssh_url(name, host, user="git", port=22):
    return f"{user}@{host}:{name}.git" if int(port or 22) == 22 else f"ssh://{user}@{host}:{port}/{name}.git"


EDITORS = [
    ("vscode", "VS Code", "bi-microsoft", "vscode://vscode.git/clone?url={url}"),
    ("cursor", "Cursor", "bi-cursor", "cursor://vscode.git/clone?url={url}"),
    ("windsurf", "Windsurf", "bi-wind", "windsurf://vscode.git/clone?url={url}"),
    ("vscodium", "VSCodium", "bi-code-square", "vscodium://vscode.git/clone?url={url}"),
    ("jetbrains", "JetBrains (IntelliJ, PyCharm, WebStorm…)", "bi-braces",
     "jetbrains://idea/checkout/git?idea.required.plugins.id=Git4Idea&checkout.repo={url}"),
    ("github", "GitHub Desktop", "bi-github", "x-github-client://openRepo/{raw}"),
    ("sourcetree", "Sourcetree", "bi-diagram-3", "sourcetree://cloneRepo?type=custom&cloneUrl={url}"),
    ("tower", "Tower", "bi-building", "gittower://openRepo/{raw}"),
]


def open_in(clone):
    from urllib.parse import quote
    return [{"key": k, "name": n, "icon": i, "url": t.format(url=quote(clone, safe=""), raw=clone)} for k, n, i, t in EDITORS]
