"""Git over SSH and Code › Connect & editors: keys, the root side (sshd's Match block, the key file), a real clone and
push through ``ehs git-serve`` (a tiny stand-in for ssh carries git's protocol over a socket), rights, the tunnel
for a computer, editor links."""
import base64
import io
import os
import socket
import struct
import subprocess
import sys
from unittest import mock

from django.core.cache import cache
from django.test import TestCase

from apps.core.models import Module, UserProfile
from apps.core.modules import invalidate
from apps.forge.models import ForgeSettings, SshKey
from apps.forge.services import sshgit

from .test_forge import API, U, Mixin


def pub(kind="ssh-ed25519", comment="dev@laptop", bits=None):
    if kind == "ssh-rsa":
        n = (1 << (bits - 1)) | 1
        blob = b"".join(struct.pack(">I", len(x)) + x for x in (b"ssh-rsa", b"\x01\x00\x01", n.to_bytes(bits // 8 + 1, "big")))
    else:
        blob = struct.pack(">I", len(kind)) + kind.encode() + struct.pack(">I", 32) + os.urandom(32)
    return f"{kind} {base64.b64encode(blob).decode()} {comment}".strip()


RELAY = r'''
import os, socket, sys, threading
s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
s.connect(sys.argv[1])
s.sendall((os.environ.get("GIT_PROTOCOL", "") + "\t" + sys.argv[-1] + "\n").encode())
def up():
    while True:
        d = os.read(0, 65536)
        if not d:
            s.shutdown(socket.SHUT_WR)
            return
        s.sendall(d)
threading.Thread(target=up, daemon=True).start()
while True:
    d = s.recv(65536)
    if not d:
        break
    os.write(1, d)
'''


class KeyTests(TestCase):
    def test_parsing(self):
        k = sshgit.parse(pub())
        self.assertEqual((k["kind"], k["comment"], k["bits"]), ("ssh-ed25519", "dev@laptop", 256))
        self.assertTrue(k["fingerprint"].startswith("SHA256:"))
        self.assertNotIn("=", k["fingerprint"])
        self.assertEqual(sshgit.parse(pub("ssh-rsa", bits=3072))["bits"], 3072)
        for bad, why in [(pub("ssh-rsa", bits=1024), "1024 bits"), ("ssh-dss AAAAB3NzaC1kc3M=", "DSA"),
                         ("-----BEGIN OPENSSH PRIVATE KEY-----\nb3Bl\n", "private key"), ("hello", "whole line"),
                         ('command="sh" ' + pub(), "options"), ("ssh-ed25519 not*base64", "damaged")]:
            with self.assertRaises(sshgit.KeyError_) as e:
                sshgit.parse(bad)
            self.assertIn(why, str(e.exception))
        # the type inside must match the one written in front
        b64 = pub().split()[1]
        with self.assertRaises(sshgit.KeyError_):
            sshgit.parse(f"ecdsa-sha2-nistp256 {b64}")
        # PuTTY's block
        b64 = pub().split()[1]
        putty = f'---- BEGIN SSH2 PUBLIC KEY ----\nComment: "awa laptop"\n{b64[:40]}\n{b64[40:]}\n---- END SSH2 PUBLIC KEY ----'
        k = sshgit.parse(putty)
        self.assertEqual((k["kind"], k["comment"]), ("ssh-ed25519", "awa laptop"))
        # the comment can't carry anything into the key file
        self.assertEqual(sshgit.parse(pub(comment='x" ,command="evil')).get("comment"), "x commandevil")

    def test_what_git_may_ask(self):
        for cmd, name in [("git-upload-pack '/shop.git'", "shop"), ("git-upload-pack 'shop.git'", "shop"),
                          ("git-receive-pack 'shop'", "shop"), ("git-upload-pack '/git/my.app.git'", "my.app"),
                          ("git-upload-archive '~/shop.git'", "shop")]:
            self.assertEqual(sshgit.CMD.match(cmd).group(2), name, cmd)
        for cmd in ["sh", "git-upload-pack '../etc/passwd'", "git-upload-pack 'shop'; rm -rf /", "scp -t /tmp",
                    "git-upload-pack '/var/lib/x.git'"]:
            self.assertIsNone(sshgit.CMD.match(cmd), cmd)


class AgentTests(TestCase):
    class Runner:
        def __init__(self, sshd="Include /etc/ssh/sshd_config.d/*.conf\nPort 22\n", sshd_ok=True):
            self.files = {"/etc/ssh/sshd_config": sshd}
            self.cmds, self.sshd_ok, self.users = [], sshd_ok, set()

        def run(self, cmd, timeout=None):
            self.cmds.append(cmd)
            c = cmd if isinstance(cmd, list) else [cmd]
            if c[0] == "sshd" and c[1:] == ["-t"]:
                return (0, "", "") if self.sshd_ok else (255, "", "Bad configuration option: Nonsense")
            if c[0] == "sshd":
                return 0, "port 22\nauthorizedkeysfile /etc/ssh/ehs-git/authorized_keys\nallowusers boss\n", ""
            if c[0] == "getent":
                return 2, "", ""
            if c[0] == "id":
                return (0, "998", "") if c[-1] in self.users else (1, "", "")
            if c[0] == "useradd":
                self.users.add(c[-1])
            return 0, "", ""

        def write(self, path, text, mode=0o644):
            self.files[path] = text

        def read(self, path):
            return self.files.get(path)

        def remove(self, path):
            self.files.pop(path, None)

    def agent(self, **kw):
        from agent import gitssh as A

        class Ag:
            runner = self.Runner(**kw)
        return A, Ag()

    def test_enable_keys_disable(self):
        A, ag = self.agent()
        st = A.cmd_gitssh_enable(ag)
        conf = ag.runner.files["/etc/ssh/sshd_config"]
        self.assertTrue(conf.startswith("Include /etc/ssh/sshd_config.d/*.conf\nPort 22\n"))
        self.assertIn("Match User git\n    AuthorizedKeysFile /etc/ssh/ehs-git/authorized_keys", conf)
        self.assertTrue(conf.rstrip().endswith(A.END))
        self.assertIn("Match all", conf)
        self.assertIn('exec /usr/local/bin/ehs git-serve "$1"', ag.runner.files[A.SERVE])
        self.assertIn(["usermod", "-p", "*", "git"], ag.runner.cmds)
        self.assertTrue(st["enabled"])
        self.assertEqual(st["blocked"], "AllowUsers in sshd_config does not list it")
        # twice: still one block
        A.cmd_gitssh_enable(ag)
        self.assertEqual(ag.runner.files["/etc/ssh/sshd_config"].count(A.BEGIN), 1)
        # keys: only our command, only real key types
        k = SshKey(kind="ssh-ed25519", key=pub().split()[1], comment="dev laptop", keyid="0123456789abcdef")
        good = sshgit.line(k)
        self.assertEqual(A.cmd_gitssh_keys(ag, good + "\n")["keys"], 1)
        for evil in [good.replace("ehs-git-serve k", "ehs-git-serve k; sh #"), 'command="/bin/sh" ' + pub(),
                     good + "\nssh-ed25519 " + pub().split()[1], good.replace(",restrict", ",no-pty")]:
            with self.assertRaises(ValueError):
                A.cmd_gitssh_keys(ag, evil)
        self.assertEqual(ag.runner.files[A.KEYS], good + "\n")
        A.cmd_gitssh_disable(ag)
        self.assertNotIn(A.BEGIN, ag.runner.files["/etc/ssh/sshd_config"])
        self.assertEqual(ag.runner.files[A.KEYS], "")

    def test_sshd_refuses_nothing_changes(self):
        A, ag = self.agent(sshd_ok=False)
        before = ag.runner.files["/etc/ssh/sshd_config"]
        with self.assertRaises(ValueError) as e:
            A.cmd_gitssh_enable(ag)
        self.assertIn("nothing changed", str(e.exception))
        self.assertEqual(ag.runner.files["/etc/ssh/sshd_config"], before)

    def test_a_git_user_of_something_else(self):
        A, ag = self.agent()
        ag.runner.run = (lambda orig: lambda cmd, timeout=None: (0, "git:x:997:997::/home/git:/usr/bin/git-shell\n", "")
                         if isinstance(cmd, list) and cmd[0] == "getent" else orig(cmd, timeout))(ag.runner.run)
        A.cmd_gitssh_enable(ag)
        self.assertIn("Match User ehsgit", ag.runner.files["/etc/ssh/sshd_config"])


class ServeTests(Mixin, TestCase):
    def setUp(self):
        self.boot()
        m = mock.patch("apps.forge.services.ci.transaction.on_commit", lambda f: f())
        m.start()
        self.addCleanup(m.stop)
        self.agent = mock.patch("agent.client.call", return_value={"user": "git", "enabled": True, "ports": [22]})
        self.calls = self.agent.start()
        self.addCleanup(self.agent.stop)
        sshgit.enable(True)
        self.viewer = U.objects.create_user("vera", password="pw-vera-1234")
        UserProfile.objects.update_or_create(user=self.viewer, defaults={"role": "viewer"})
        self.sock = str(self.tmp / "ssh.sock")
        self.relay = self.tmp / "relay.py"
        self.relay.write_text(RELAY)

    def git(self, *args, cwd=None):
        env = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "GIT_CONFIG_NOSYSTEM": "1", "HOME": str(self.tmp),
               "GIT_AUTHOR_NAME": "Dev", "GIT_AUTHOR_EMAIL": "d@x", "GIT_COMMITTER_NAME": "Dev", "GIT_COMMITTER_EMAIL": "d@x",
               "GIT_SSH_VARIANT": "simple", "GIT_SSH_COMMAND": f"{sys.executable} -I {self.relay} {self.sock}"}
        return subprocess.run(["git", *args], cwd=cwd, env=env, capture_output=True, text=True, timeout=120)

    def over_ssh(self, key, *args, cwd=None):
        """Run a git command whose 'ssh' lands in serve() here. → (git returncode, serve's exit, what serve said)"""
        if os.path.exists(self.sock):
            os.remove(self.sock)
        srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        srv.bind(self.sock)
        srv.listen(1)
        srv.settimeout(60)
        env = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "GIT_CONFIG_NOSYSTEM": "1", "HOME": str(self.tmp),
               "GIT_AUTHOR_NAME": "Dev", "GIT_AUTHOR_EMAIL": "d@x", "GIT_COMMITTER_NAME": "Dev", "GIT_COMMITTER_EMAIL": "d@x",
               "GIT_SSH_VARIANT": "simple", "GIT_SSH_COMMAND": f"{sys.executable} -I {self.relay} {self.sock}"}
        p = subprocess.Popen(["git", "-c", "push.negotiate=false", *args], cwd=cwd, env=env, stdout=subprocess.PIPE,
                             stderr=subprocess.PIPE, text=True)
        said = []
        try:
            conn, _ = srv.accept()
            head = b""
            while not head.endswith(b"\n"):
                head += conn.recv(1)
            proto, _, cmd = head.decode().rstrip("\n").partition("\t")
            with mock.patch.dict(os.environ, {"GIT_PROTOCOL": proto} if proto else {}), \
                    mock.patch.object(sshgit, "_say", side_effect=said.append):
                rc = sshgit.serve(key.keyid, cmd, "10.250.7.9 50000 10.250.7.1 22", stdin=conn.fileno(), stdout=conn.fileno())
            conn.shutdown(socket.SHUT_RDWR)
            conn.close()
        finally:
            srv.close()
        p.communicate(timeout=60)
        return p.returncode, rc, " ".join(said)

    def test_clone_push_rights_and_protection(self):
        r = self.repo()
        dk = sshgit.add(self.dev, pub(comment="dev laptop"))
        self.assertTrue(any(c.args[0] == "gitssh_keys" and "dev laptop" in c.kwargs["text"] for c in self.calls.call_args_list))
        w = self.tmp / "work"
        code, rc, _ = self.over_ssh(dk, "clone", "git@box:shop.git", str(w))
        self.assertEqual((code, rc), (0, 0))
        self.assertTrue((w / "README.md").exists())
        dk.refresh_from_db()
        self.assertEqual(dk.last_from, "10.250.7.9")
        self.assertIsNotNone(dk.last_used)
        (w / "app.py").write_text("print('hi')\n")
        self.git("add", ".", cwd=w)
        self.git("commit", "-m", "Over SSH", cwd=w)
        with mock.patch("apps.forge.services.ci.after_push") as after:
            code, rc, _ = self.over_ssh(dk, "push", "origin", "main", cwd=w)
        self.assertEqual((code, rc), (0, 0))
        self.assertEqual(after.call_args[0][3], "dev")
        self.assertIn("app.py", self.get("repos/shop/tree/")["items"].__repr__())
        # protected branches hold over SSH too (the repository's own hook)
        self.post("repos/shop/", {"protected": ["main"]})
        (w / "x.txt").write_text("x")
        self.git("add", ".", cwd=w)
        self.git("commit", "-m", "Direct", cwd=w)
        code, rc, _ = self.over_ssh(dk, "push", "origin", "main", cwd=w)
        self.assertNotEqual(code, 0)
        code, rc, _ = self.over_ssh(dk, "push", "origin", "main:feature", cwd=w)
        self.assertEqual(code, 0)
        # a viewer reads but can't push
        vk = sshgit.add(self.viewer, pub(comment="vera"))
        code, rc, _ = self.over_ssh(vk, "clone", "git@box:shop.git", str(self.tmp / "vera"))
        self.assertEqual(code, 0)
        code, rc, said = self.over_ssh(vk, "push", "git@box:shop.git", "HEAD:refs/heads/vera", cwd=w)
        self.assertNotEqual(code, 0)
        self.assertIn("may not push", said)
        # a deploy key: one repository, clone only
        self.repo("other")
        d = sshgit.add(None, pub(comment="web server"), repo=r)
        self.assertEqual(self.over_ssh(d, "clone", "git@box:shop.git", str(self.tmp / "srv"))[0], 0)
        code, rc, said = self.over_ssh(d, "clone", "git@box:other.git", str(self.tmp / "srv2"))
        self.assertNotEqual(code, 0)
        self.assertIn("may not read", said)
        # a person who left
        self.dev.is_active = False
        self.dev.save()
        code, rc, said = self.over_ssh(dk, "clone", "git@box:shop.git", str(self.tmp / "gone"))
        self.assertNotEqual(code, 0)
        self.assertNotIn("dev laptop", sshgit.render())

    def test_no_shell_and_friendly_answers(self):
        self.repo()
        k = sshgit.add(self.dev, pub())
        said = []
        with mock.patch.object(sshgit, "_say", side_effect=said.append):
            self.assertEqual(sshgit.serve(k.keyid, "", ""), 0)
            self.assertEqual(sshgit.serve(k.keyid, "bash -i", ""), 1)
            self.assertEqual(sshgit.serve(k.keyid, "git-upload-pack 'nope.git'", ""), 1)
            self.assertEqual(sshgit.serve("k" + "f" * 16, "git-upload-pack 'shop.git'", ""), 1)
        self.assertIn("Hi dev!", said[0])
        self.assertIn("shop", said[0])
        self.assertIn("only be used by git", said[1])
        self.assertIn("no repository called 'nope'", said[2])
        self.assertIn("not allowed", said[3])
        sshgit.enable(False)
        with mock.patch.object(sshgit, "_say", side_effect=said.append):
            self.assertEqual(sshgit.serve(k.keyid, "git-upload-pack 'shop.git'", ""), 1)

    def test_the_repository_page_offers_ssh_and_editors(self):
        self.repo()
        info = self.get("repos/shop/")
        self.assertEqual(info["clone_ssh"], "git@testserver:shop.git")
        self.assertFalse(info["prefer_ssh"])
        sshgit.add(self.boss, pub())
        info = self.get("repos/shop/")
        self.assertTrue(info["prefer_ssh"])
        vs = next(e for e in info["editors"] if e["key"] == "vscode")
        self.assertEqual(vs["url"], "vscode://vscode.git/clone?url=git%40testserver%3Ashop.git")
        s = ForgeSettings.get()
        s.ssh_public_port = 2222
        s.save()
        self.assertEqual(self.get("repos/shop/")["clone_ssh"], "ssh://git@testserver:2222/shop.git")


class ConnectPageTests(Mixin, TestCase):
    def setUp(self):
        self.boot()
        Module.objects.update_or_create(key="link", defaults={"enabled": True})
        invalidate()
        p = mock.patch("agent.client.call", return_value={"user": "git", "enabled": True, "effective": True, "ports": [22],
                                                          "keys": 0, "host_keys": [{"type": "ED25519",
                                                                                    "fingerprint": "SHA256:abcHOST"}]})
        p.start()
        self.addCleanup(p.stop)
        t = mock.patch("apps.link.services.tunnel.agent_call",
                       return_value={"public_key": "PUB" + "A" * 41, "private_key": "PRIV" + "B" * 40})
        t.start()
        self.addCleanup(t.stop)
        from apps.link.models import LinkSettings
        ls = LinkSettings.get()
        ls.box_public_key = "BOX" + "C" * 41
        ls.save()

    def test_the_address_on_top_is_the_one_in_use_and_git_gets_to_know_the_box(self):
        from apps.forge.services import trust
        self.repo()
        c = self.client
        c.force_login(self.dev)
        P = "sha256//" + "A" * 43 + "="
        with mock.patch.object(trust, "pin", return_value=P):
            r = c.get("/forge/connect/?repo=shop", secure=True, HTTP_HOST="10.10.10.2")
            self.assertContains(r, 'id="cnClone">git clone https://10.10.10.2/git/shop.git<')
            self.assertContains(r, f'git config --global http.https://10.10.10.2/.pinnedPubkey &quot;{P}&quot;')
            self.assertEqual(r.content.decode().count(".sslVerify false"), 1, "the tunnel's only for a computer that joined it")
            self.assertNotContains(c.get("/forge/connect/?repo=shop", HTTP_HOST="10.10.10.2"), "sslVerify")       # plain http: nothing to trust
            self.assertEqual(trust.commands("box.example.com"), [], "a public name has a certificate of its own")
            self.assertEqual(len(c.get("/api/v1/forge/repos/shop/", secure=True, HTTP_HOST="10.10.10.2").json()["trust"]), 4)
            self.assertContains(r, "credential.https://10.10.10.2.provider generic")

    def test_one_file_gets_a_project_and_builds_it(self):
        import subprocess
        import tempfile

        from apps.forge.services import trust
        self.repo()
        c = self.client
        P = "sha256//" + "A" * 43 + "="
        c.logout()
        self.assertNotEqual(c.get("/forge/connect/get-shop.cmd", secure=True, HTTP_HOST="10.10.10.2").status_code, 200, "not for strangers")
        c.force_login(self.dev)
        with mock.patch.object(trust, "pin", return_value=P):
            page = c.get("/forge/connect/?repo=shop", secure=True, HTTP_HOST="10.10.10.2")
            self.assertContains(page, 'href="/forge/connect/get-shop.cmd"')
            win = c.get("/forge/connect/get-shop.cmd", secure=True, HTTP_HOST="10.10.10.2")
            sh = c.get("/forge/connect/get-shop.sh", secure=True, HTTP_HOST="10.10.10.2")
            plain = c.get("/forge/connect/get-shop.sh", HTTP_HOST="10.10.10.2").content.decode()
        self.assertIn('filename="get-shop.cmd"', win["Content-Disposition"])
        self.assertIn("no-store", win["Cache-Control"])
        w, u = win.content.decode("ascii"), sh.content.decode("ascii")
        self.assertTrue(w.startswith("<# :"))
        self.assertEqual(w.count("\n"), w.count("\r\n"), "cmd.exe wants its own line ends")
        self.assertNotIn("\r", u)
        for text in (w, u):
            self.assertIn("https://10.10.10.2/git/shop.git", text)
            self.assertIn(P, text)
            self.assertNotIn("@@", text)
        self.assertIn("core.autocrlf=input", w)
        self.assertNotIn("sslVerify", plain, "plain http: nothing to trust")
        with tempfile.NamedTemporaryFile("w", suffix=".sh") as f:
            f.write(u)
            f.flush()
            self.assertEqual(subprocess.run(["bash", "-n", f.name], capture_output=True).returncode, 0)
        self.assertEqual(c.get("/forge/connect/get-nothere.sh").status_code, 404)

    def test_nothing_can_slip_into_the_file(self):
        from apps.forge.services import getit
        for name, url, known in (("a'b", "https://10.0.0.1/git/a.git", []), ("a", "https://10.0.0.1/$(id).git", []),
                                 ("a", "https://10.0.0.1/a.git", [("http.x", "a'; id; '")]), ("a", "file:///etc", [])):
            with self.assertRaises(ValueError):
                getit.script("sh", name, url, known)

    def test_the_pin_is_of_the_box_s_own_key(self):
        import base64
        import hashlib

        from cryptography.hazmat.primitives.asymmetric import ec
        from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
        from cryptography import x509
        from cryptography.hazmat.primitives import hashes
        from cryptography.x509.oid import NameOID
        from django.core.cache import cache

        from apps.forge.services import trust
        key = ec.generate_private_key(ec.SECP256R1())
        want = "sha256//" + base64.b64encode(hashlib.sha256(key.public_key().public_bytes(Encoding.DER, PublicFormat.SubjectPublicKeyInfo)).digest()).decode()
        import datetime
        now = datetime.datetime(2026, 1, 1)
        for issuer, expect in (("box", want), ("A public CA", "")):
            name = lambda n: x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, n)])                      # noqa: E731
            cert = x509.CertificateBuilder().subject_name(name("box")).issuer_name(name(issuer)).public_key(key.public_key()).serial_number(5) \
                .not_valid_before(now).not_valid_after(now + datetime.timedelta(days=9)).sign(key, hashes.SHA256())
            cache.delete(trust.KEY)
            with mock.patch.object(trust, "_certificate", return_value=cert.public_bytes(Encoding.DER)):
                self.assertEqual(trust.pin(), expect)
        cache.delete(trust.KEY)
        with mock.patch.object(trust, "_certificate", side_effect=OSError):
            self.assertEqual(trust.pin(), "")
        cache.delete(trust.KEY)

    def test_a_developer_connects(self):
        self.repo()
        c = self.client
        c.force_login(self.dev)
        r = c.get("/forge/connect/?repo=shop")
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "https://testserver/git/shop.git".replace("https", "http"))
        self.assertContains(r, "vscode://vscode.git/clone?url=")
        self.assertContains(r, "Git over SSH is off on this box")
        self.assertNotContains(r, "Turn on Git over SSH")                    # admins only
        r = c.post("/forge/connect/", {"action": "add_key", "key": pub(comment="dev box"), "name": "Laptop"})
        self.assertEqual(r.status_code, 302)
        self.assertEqual(SshKey.objects.get().name, "Laptop")
        r = c.post("/forge/connect/", {"action": "add_key", "key": "ssh-dss AAAA"}, follow=True)
        self.assertContains(r, "DSA keys are too weak")
        self.assertEqual(c.post("/forge/connect/", {"action": "ssh_on"}).status_code, 403)
        # the tunnel for this computer
        r = c.post("/forge/connect/", {"action": "pair", "name": "Dev's laptop"})
        self.assertIn("paired=", r.url)
        from apps.link.models import LinkDevice
        d = LinkDevice.objects.get()
        self.assertEqual((d.role, d.platform, d.user), ("viewer", "computer", self.dev))
        r = c.get(r.url)
        self.assertContains(r, "Download the tunnel file")
        conf = c.get(f"/forge/connect/tunnel/{d.pk}.conf")
        self.assertEqual(conf.status_code, 200)
        self.assertIn(b"[Interface]", conf.content)
        self.assertIn(b"PrivateKey = PRIV", conf.content)
        self.assertRegex(conf["Content-Disposition"], r'filename="ehs-[A-Za-z0-9_-]{1,11}\.conf"')
        c.force_login(self.boss)
        self.assertEqual(c.get(f"/forge/connect/tunnel/{d.pk}.conf").status_code, 404)    # the owner only
        c.force_login(self.dev)
        c.post("/forge/connect/", {"action": "unpair", "id": d.pk})
        d.refresh_from_db()
        self.assertTrue(d.revoked)

    def test_an_admin_turns_ssh_on(self):
        self.repo()
        c = self.client
        r = c.post("/forge/connect/", {"action": "ssh_on"}, follow=True)
        self.assertContains(r, "Git over SSH is on")
        self.assertTrue(ForgeSettings.get().ssh_enabled)
        cache.clear()
        r = c.get("/forge/connect/")
        self.assertContains(r, "SHA256:abcHOST")
        self.assertContains(r, "Host ehs")
        self.assertContains(r, "git@")
        k = pub(comment="srv")
        c.post("/forge/connect/", {"action": "add_deploy", "repo": self.repo("site").pk, "key": k, "name": "web", "write": "on"})
        d = SshKey.objects.get(name="web")
        self.assertTrue(d.write)
        self.assertIsNone(d.user)

    def test_terminal(self):
        from django.core.management import call_command
        self.repo()
        s = ForgeSettings.get()
        s.ssh_enabled = True
        s.save()
        out = io.StringIO()
        with mock.patch("sys.stdout", out):
            call_command("ehs", "git", "key", "add", "dev", *pub(comment="term").split())
            call_command("ehs", "git", "keys")
            call_command("ehs", "git", "ssh", "status")
            call_command("ehs", "git", "connect", "shop")
        text = out.getvalue()
        self.assertIn("added", text)
        self.assertIn("SHA256:", text)
        self.assertIn("host key ED25519", text)
        self.assertIn("git@", text)
        self.assertIn("/git/shop.git", text)


class RolesTests(Mixin, TestCase):
    def setUp(self):
        self.boot()

    def test_who_may_open_it(self):
        files = U.objects.create_user("fatou", password="pw-fatou-123")
        UserProfile.objects.update_or_create(user=files, defaults={"role": "files"})
        self.client.force_login(files)
        self.assertNotEqual(self.client.get("/forge/connect/").status_code, 200)
        self.assertEqual(self.client.get(API + "repos/").status_code, 403)
