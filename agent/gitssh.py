"""Git over SSH: `git clone git@box:name.git`, with a key per person (apps/forge/services/sshgit.py drives it).

* One system user (``git``, or ``ehsgit`` when a ``git`` user of something else exists) in the ehs group, so it
  writes the shared repositories like the web pages do. No password; it can't get a shell: every key line runs
  /usr/local/sbin/ehs-git-serve with the key's id (``restrict``: no terminal, no forwarding).
* Its keys live in /etc/ssh/ehs-git/authorized_keys, written by root only from lines the web app renders and this
  checks again (only that command, only real key types).
* sshd gets a marked ``Match User`` block at the end of the main sshd_config (a drop-in is included at the top of
  Debian's file, where a Match block would swallow everything after it), checked with ``sshd -t`` and put back as
  it was when sshd refuses it.
"""
import os
import re

SERVE = "/usr/local/sbin/ehs-git-serve"
KEYS_DIR = "/etc/ssh/ehs-git"
KEYS = f"{KEYS_DIR}/authorized_keys"
SSHD = "/etc/ssh/sshd_config"
HOME = "/var/lib/easyhotspot-git"
BEGIN = "# >>> EasyHotSpot Git over SSH (managed by the box: Code › Connect & editors)"
END = "# <<< EasyHotSpot Git over SSH"
KEY_LINE = re.compile(r'^command="/usr/local/sbin/ehs-git-serve k[0-9a-f]{8,32}",restrict '
                      r'(ssh-ed25519|ssh-rsa|ecdsa-sha2-nistp(256|384|521)|sk-ssh-ed25519@openssh\.com|'
                      r'sk-ecdsa-sha2-nistp256@openssh\.com) [A-Za-z0-9+/]{40,2400}={0,3}( [A-Za-z0-9 ._@+:-]{0,80})?$')
SCRIPT = """#!/bin/sh
# EasyHotSpot: what a Git SSH key runs (each key line of /etc/ssh/ehs-git/authorized_keys names its key id).
# Only git's own transfer programs, on the box's repositories, with the key owner's rights — never a shell.
exec /usr/local/bin/ehs git-serve "$1"
"""
LOCK_FREE = {"gitssh_status"}
OWN = {k: "gitssh" for k in ("gitssh_enable", "gitssh_disable", "gitssh_keys")}


def _user(self):
    """git, unless a git user of something else (Gitea, GitLab…) exists: then ehsgit."""
    rc, out, _ = self.runner.run(["getent", "passwd", "git"], timeout=10)
    if rc != 0 or not (out or "").strip():
        return "git"
    home = (out or "").strip().split(":")[5] if (out or "").count(":") >= 6 else ""
    return "git" if home == HOME else "ehsgit"


def block(user):
    return "\n".join([
        BEGIN,
        f"Match User {user}",
        f"    AuthorizedKeysFile {KEYS}",
        "    AuthorizedKeysCommand none",
        "    AuthenticationMethods publickey",
        "    PubkeyAuthentication yes",
        "    PermitTTY no",
        "    AllowTcpForwarding no",
        "    AllowAgentForwarding no",
        "    X11Forwarding no",
        "    PermitTunnel no",
        "    GatewayPorts no",
        "    AcceptEnv GIT_PROTOCOL",
        "    MaxSessions 4",
        "Match all",
        END, ""])


def strip_block(text):
    return re.sub(rf"\n*{re.escape(BEGIN)}.*?{re.escape(END)}\n?", "\n", text or "", flags=re.S).rstrip("\n") + "\n"


def _sshd_reload(self):
    self.runner.run("systemctl reload ssh 2>/dev/null || systemctl reload sshd 2>/dev/null || true", timeout=30)


def _set_sshd(self, new_text):
    old = self.runner.read(SSHD) or ""
    self.runner.write(SSHD, new_text, 0o644)
    rc, _, err = self.runner.run(["sshd", "-t"], timeout=15)
    if rc != 0:
        self.runner.write(SSHD, old, 0o644)
        raise ValueError(f"sshd refused the Git settings, nothing changed: {(err or '').strip()[-200:]}")
    _sshd_reload(self)


def cmd_gitssh_enable(self):
    user = _user(self)
    rc, _, _ = self.runner.run(["id", "-u", user], timeout=10)
    if rc != 0:
        rc, _, err = self.runner.run(["useradd", "--system", "--home-dir", HOME, "--create-home", "--shell", "/bin/sh",
                                      "--gid", "ehs", "--comment", "EasyHotSpot Git over SSH", user], timeout=30)
        if rc != 0:
            raise RuntimeError(f"could not make the {user} user: {(err or '').strip()[-200:]}")
    self.runner.run(["usermod", "-p", "*", user], timeout=10)       # no password, but not "locked" for sshd
    self.runner.run(["chmod", "0750", HOME], timeout=10)
    self.runner.write(SERVE, SCRIPT, 0o755)
    self.runner.run(["mkdir", "-p", KEYS_DIR], timeout=10)
    self.runner.run(["chmod", "0755", KEYS_DIR], timeout=10)
    if self.runner.read(KEYS) is None:
        self.runner.write(KEYS, "", 0o644)
    text = strip_block(self.runner.read(SSHD) or "")
    _set_sshd(self, text + "\n" + block(user))
    return cmd_gitssh_status(self)


def cmd_gitssh_disable(self):
    text = self.runner.read(SSHD) or ""
    if BEGIN in text:
        _set_sshd(self, strip_block(text))
    self.runner.write(KEYS, "", 0o644)
    return cmd_gitssh_status(self)


def cmd_gitssh_keys(self, text):
    """The whole key file, as the web app rendered it; every line is checked again here."""
    lines = [ln.strip() for ln in (text or "").splitlines() if ln.strip()]
    bad = [ln[:60] for ln in lines if not KEY_LINE.match(ln)]
    if bad:
        raise ValueError(f"refused key line(s): {bad[:3]}")
    self.runner.run(["mkdir", "-p", KEYS_DIR], timeout=10)
    self.runner.write(KEYS, "\n".join(lines) + ("\n" if lines else ""), 0o644)
    return {"keys": len(lines)}


def cmd_gitssh_status(self):
    text = self.runner.read(SSHD) or ""
    m = re.search(r"Match User (\S+)", text[text.find(BEGIN):]) if BEGIN in text else None
    user = m.group(1) if m else _user(self)
    rc, out, _ = self.runner.run(["sshd", "-T", "-C", f"user={user},host=localhost,addr=127.0.0.1"], timeout=15)
    eff = {}
    for ln in (out or "").splitlines():
        k, _, v = ln.partition(" ")
        if k in ("port", "authorizedkeysfile", "authenticationmethods", "allowusers", "allowgroups", "denyusers",
                 "denygroups", "passwordauthentication"):
            eff.setdefault(k, []).append(v.strip())
    blocked = ""
    if eff.get("allowusers") and user not in " ".join(eff["allowusers"]).split():
        blocked = "AllowUsers in sshd_config does not list it"
    elif eff.get("allowgroups") and "ehs" not in " ".join(eff["allowgroups"]).split():
        blocked = "AllowGroups in sshd_config does not list the ehs group"
    elif user in " ".join(eff.get("denyusers") or []).split():
        blocked = "DenyUsers in sshd_config lists it"
    keys = self.runner.read(KEYS)
    prints = []
    for kt in ("ed25519", "ecdsa", "rsa"):
        p = f"/etc/ssh/ssh_host_{kt}_key.pub"
        if os.path.exists(p) or self.runner.read(p):
            rc2, fp, _ = self.runner.run(["ssh-keygen", "-l", "-E", "sha256", "-f", p], timeout=10)
            if rc2 == 0 and fp:
                parts = fp.split()
                prints.append({"type": parts[-1].strip("()") if parts else kt, "fingerprint": parts[1] if len(parts) > 1 else ""})
    rc3, _, _ = self.runner.run(["id", "-u", user], timeout=10)
    ours = KEYS in " ".join(eff.get("authorizedkeysfile") or [])
    return {"enabled": BEGIN in text, "user": user, "user_exists": rc3 == 0, "effective": ours, "blocked": blocked,
            "ports": [int(p) for p in eff.get("port") or [] if p.isdigit()] or [22],
            "keys": len([ln for ln in (keys or "").splitlines() if ln.strip()]), "host_keys": prints,
            "serve": os.path.exists(SERVE) or bool(self.runner.read(SERVE))}


COMMANDS = {k: v for k, v in globals().items() if k.startswith("cmd_gitssh_")}


def attach(agent_cls):
    for k, fn in COMMANDS.items():
        setattr(agent_cls, k, fn)
