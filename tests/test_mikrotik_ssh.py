"""Talking to a MikroTik over SSH exactly like over its API (services/rossh.py), and api() choosing: the API first,
SSH when the API does not answer — repairing the API from SSH on the way (services/routeros.py)."""
import unittest
import io
import json
from unittest import mock

from django.core.cache import cache
from django.test import TestCase

from apps.mikrotik.models import MikroTik
from apps.mikrotik.services import rossh, routeros

K, P, R = rossh.KV, rossh.PAIR, rossh.ROW


def line(**kv):
    return R + "".join(f"{k}{K}{v}{P}" for k, v in kv.items())


class FakeSSH(rossh.SSHConn):
    """An SSHConn whose router is a dict of canned answers (command → output)."""

    def __init__(self, answers):                                   # noqa: super().__init__ would dial out
        self.answers, self.sent, self.transport, self.timeout, self._sftp = answers, [], "ssh", 5, None

    def run(self, cmd, timeout=None):
        self.sent.append(cmd)
        for needle, out in self.answers.items():
            if needle in cmd:
                return out(cmd) if callable(out) else out
        return ""

    def close(self):
        self.closed = True


class ParsingTests(TestCase):
    def test_rows_like_the_api(self):
        text = "Welcome\n" + line(**{".id": "*1", "address": "192.168.2.1/24", "disabled": "false",
                                     "uptime": "\x1d1d03:04:05"}) + "\n" + line(**{".id": "*2", "address": "10.0.0.1/8"})
        rows = rossh.parse_rows(text)
        self.assertEqual(rows[0], {"id": "*1", "address": "192.168.2.1/24", "disabled": "false", "uptime": "1d3h4m5s"})
        self.assertEqual(rows[1]["id"], "*2")

    def test_times_and_quoting(self):
        self.assertEqual(rossh.ros_time("00:00:00"), "0s")
        self.assertEqual(rossh.ros_time("1w2d00:10:00.250"), "1w2d10m250ms")
        self.assertEqual(rossh.q('a "b" $c?'), '"a \\"b\\" \\$c\\?"')
        self.assertEqual(rossh.cli_path("/ip/traffic-flow/target"), "/ip traffic-flow target")

    def test_errors_read_like_the_api(self):
        cmd = '/ip traffic-flow target add dst-address="192.168.1.178" port="2055" comment="EasyHotSpot"'
        col = cmd.index("comment") + 1
        e = rossh.router_error(f"expected end of command (line 1 column {col})", cmd)
        self.assertIn("unknown parameter comment", str(e))
        self.assertEqual(routeros.router_message(e), "unknown parameter comment")
        self.assertIn("no such command prefix", str(rossh.router_error("bad command name target (line 1 column 18)", cmd)))


class ResourceTests(TestCase):
    def test_get_add_set_remove_call(self):
        ssh = FakeSSH({
            "/ip address print as-value": line(**{".id": "*1", "address": "192.168.2.1/24", "interface": "bridge"})
            + "\n" + line(**{".id": "*2", "address": "10.5.50.1/24", "interface": "hs"}),
            "add ": R + f"ret{K}*7{P}",
            "monitor-traffic": line(**{"name": "ether1", "rx-bits-per-second": "1200"}),
            "/system resource print as-value": line(**{"version": "7.16 (stable)", "cpu-load": "3"}),
        })
        r = ssh.get_resource("/ip/address")
        self.assertEqual([x["address"] for x in r.get()], ["192.168.2.1/24", "10.5.50.1/24"])
        self.assertEqual([x["id"] for x in r.get(interface="hs")], ["*2"])
        self.assertEqual(r.add(address="10.9.0.1/24", interface="ether3", comment="EasyHotSpot"), "*7")
        self.assertIn('/ip address add address="10.9.0.1/24" interface="ether3" comment="EasyHotSpot"', ssh.sent[-1])
        r.set(id="*7", comment="x")
        self.assertEqual(ssh.sent[-1], '/ip address set numbers="*7" comment="x"')
        r.remove(id="*7")
        self.assertEqual(ssh.sent[-1], '/ip address remove numbers="*7"')
        m = ssh.get_resource("/interface").call("monitor-traffic", {"interface": "ether1", "once": ""})
        self.assertEqual(m[0]["rx-bits-per-second"], "1200")
        self.assertIn('monitor-traffic interface="ether1" once as-value', ssh.sent[-1])
        self.assertEqual(ssh.get_resource("/system/resource").get()[0]["cpu-load"], "3")

    def test_a_refused_parameter_raises_like_the_api(self):
        def refuse(cmd):
            inner = cmd[cmd.index("[") + 1:cmd.rindex("]")]
            return f"expected end of command (line 1 column {cmd.index('comment') + 1})" if "comment" in inner else \
                R + f"ret{K}*3{P}"
        ssh = FakeSSH({"add ": refuse})
        tg = ssh.get_resource("/ip/traffic-flow/target")
        with self.assertRaises(rossh.SSHError) as cm:
            tg.add(**{"dst-address": "192.168.1.178", "port": "2055", "comment": "EasyHotSpot"})
        self.assertIn("unknown parameter", str(cm.exception))
        self.assertEqual(tg.add(**{"dst-address": "192.168.1.178", "port": "2055"}), "*3")


class ChoosingTests(TestCase):
    def setUp(self):
        cache.clear()
        self.mt = MikroTik.objects.create(name="Shop", host="192.168.2.1", username="easyhotspot", password="pw")

    def test_api_silent_ssh_works_api_repaired_or_ssh_used(self):
        ssh = FakeSSH({})
        with mock.patch.object(routeros, "_api_conn", side_effect=routeros.RouterError("No answer from 192.168.2.1:8728")), \
                mock.patch.object(routeros, "_ssh_conn", return_value=ssh), \
                mock.patch.object(routeros, "box_address", return_value="192.168.2.10"), \
                mock.patch.object(rossh, "repair_api", return_value=(True, ["switched api on"])) as rep:
            with routeros.api(self.mt) as c:
                self.assertIs(c, ssh)                         # the API still silent after the repair: SSH does it
            rep.assert_called_once()
            self.mt.refresh_from_db()
            tr = self.mt.setup["transport"]
            self.assertEqual((tr["via"], tr["repaired"]), ("ssh", ["switched api on"]))
            with routeros.api(self.mt) as c:                  # remembered: SSH first, no second repair
                self.assertIs(c, ssh)
            rep.assert_called_once()

    def test_both_down_says_both(self):
        with mock.patch.object(routeros, "_api_conn", side_effect=routeros.RouterError("No answer from x:8728")), \
                mock.patch.object(routeros, "_ssh_conn", side_effect=routeros.RouterError("SSH: no SSH answer")):
            with self.assertRaises(routeros.RouterError) as cm:
                with routeros.api(self.mt):
                    pass
        self.assertIn("SSH: no SSH answer", str(cm.exception))

    def test_ssh_only_and_api_only(self):
        self.mt.setup = {"transport": {"mode": "ssh"}}
        api = mock.Mock(side_effect=AssertionError("the API must not be tried"))
        with mock.patch.object(routeros, "_api_conn", api), mock.patch.object(routeros, "_ssh_conn", return_value=FakeSSH({})):
            with routeros.api(self.mt) as c:
                self.assertEqual(c.transport, "ssh")
        self.mt.setup = {"transport": {"mode": "api"}}
        with mock.patch.object(routeros, "_api_conn", side_effect=routeros.RouterError("No answer")), \
                mock.patch.object(routeros, "_ssh_conn", side_effect=AssertionError("SSH must not be tried")):
            with self.assertRaises(routeros.RouterError):
                with routeros.api(self.mt):
                    pass


class FixLoginTests(TestCase):
    def setUp(self):
        cache.clear()
        self.mt = MikroTik.objects.create(name="hAP", host="192.168.2.1", username="easyhotspot", password="old")

    def test_wrong_password_never_hammers_ssh(self):
        ssh = mock.Mock(side_effect=AssertionError("SSH must not be tried with a refused password"))
        with mock.patch.object(routeros, "_api_conn",
                               side_effect=routeros.RouterError("The router refused the user name or password.")), \
                mock.patch.object(routeros, "_ssh_conn", ssh):
            with self.assertRaises(routeros.RouterError) as cm:
                with routeros.api(self.mt):
                    pass
        self.assertIn("Fix the box's login", str(cm.exception))

    def test_ssh_failure_is_not_retried_at_once(self):
        ssh = mock.Mock(side_effect=routeros.RouterError("SSH: no SSH answer at 192.168.2.1:22 (timed out)"))
        with mock.patch.object(routeros, "_api_conn", side_effect=routeros.RouterError("No answer from 192.168.2.1:8728")), \
                mock.patch.object(routeros, "_ssh_conn", ssh), mock.patch.object(routeros, "_pings", return_value=True), \
                mock.patch.object(routeros, "box_address", return_value="192.168.1.178"):
            for _ in range(3):
                with self.assertRaises(routeros.RouterError) as cm:
                    with routeros.api(self.mt):
                        pass
        self.assertEqual(ssh.call_count, 1)
        self.assertNotIn("drops this box", str(cm.exception))             # later calls: the API error + quiet time

    def test_repair_access_puts_the_login_right(self):
        from apps.mikrotik.services import adopt
        sent = []

        class Cli:
            def exec_command(self, cmd, timeout=None):
                sent.append(cmd)
                out = "0 name=api port=8728 available-from=192.168.2.1/32\n" if "service print" in cmd else ""
                return None, io.BytesIO(out.encode()), io.BytesIO(b"")

            def close(self):
                pass
        with mock.patch.object(adopt, "_ssh", return_value=(Cli(), "ssh-ed25519 ab")), \
                mock.patch.object(adopt, "box_address_for", return_value=(None, None)), \
                mock.patch.object(adopt, "source_address", return_value="192.168.1.178"):
            box = adopt.repair_access(self.mt, "admin", "secret")
        self.assertEqual(box, "192.168.1.178")
        self.mt.refresh_from_db()
        self.assertNotEqual(self.mt.password, "old")
        self.assertTrue(any(f'password="{self.mt.password}"' in c and "/user set" in c for c in sent))
        api = next(c for c in sent if c.startswith("/ip service set api"))
        self.assertEqual(api, "/ip service set api disabled=no available-from=192.168.1.178/32,192.168.2.1/32")
        self.assertTrue(any('list="ehs-bruteforce" address="192.168.1.178"' in c for c in sent))
        self.assertNotIn("secret", json.dumps(self.mt.setup))


class LongErrorTests(TestCase):
    """Found in the field: Add → the router answered neither → the 300-character error field refused the message."""

    def test_both_silent_is_short_and_saves(self):
        mt = MikroTik.objects.create(name="hAP", host="192.168.1.124", username="easyhotspot", password="pw")
        with mock.patch.object(routeros, "_api_conn", side_effect=routeros.RouterError(
                "No answer from 192.168.1.124:8728 — is the API service on (IP → Services → api)?")), \
                mock.patch.object(routeros, "_ssh_conn", side_effect=routeros.RouterError(
                    "SSH: no SSH answer at 192.168.1.124:22 (timed out)")), \
                mock.patch.object(routeros, "box_address", return_value="192.168.1.239"), \
                mock.patch.object(routeros, "_pings", return_value=True):
            with self.assertRaises(routeros.RouterError) as cm:
                routeros.probe(mt)
        msg = str(cm.exception)
        self.assertLessEqual(len(msg), 300)
        self.assertIn("drops this box (192.168.1.239)", msg)
        mt.status, mt.error = "error", msg + " " + "x" * 500          # anything longer is cut, never a crash
        mt.save()
        mt.refresh_from_db()
        self.assertEqual(len(mt.error), 300)

    def test_router_off_says_so(self):
        mt = MikroTik(name="x", host="192.168.1.124", api_port=8728, ssh_port=22)
        with mock.patch.object(routeros, "box_address", return_value="192.168.1.239"), \
                mock.patch.object(routeros, "_pings", return_value=False):
            msg = routeros._both_failed(mt, routeros.RouterError("No answer from 192.168.1.124:8728"),
                                        routeros.RouterError("SSH: no SSH answer (timed out)"))
        self.assertIn("does not answer at all", msg)


class LetInTests(TestCase):
    def test_one_line_lets_the_box_in_and_can_be_pasted_again(self):
        from apps.mikrotik.services import adopt
        from apps.mikrotik.views import paste_commands
        line = adopt.let_in_line("192.168.1.126")
        self.assertNotIn("\n", line)
        self.assertTrue(line.startswith(':do {/ip firewall filter remove [find where comment="EasyHotSpot box" and '
                                        'dynamic=no]} on-error={};'))   # never doubled, never a dynamic rule
        self.assertIn('src-address=192.168.1.126 action=accept comment="EasyHotSpot box" place-before=[:pick $f 0]', line)
        self.assertEqual(line.count("{"), line.count("}"))
        self.assertEqual(paste_commands("easyhotspot", "192.168.1.126", "pw").splitlines()[1], line)

    def test_same_network_matches_the_mac_so_a_new_dhcp_address_still_works(self):
        import ipaddress

        from apps.mikrotik.services import adopt
        from apps.mikrotik.views import paste_commands
        line = adopt.let_in_line("192.168.1.126", "AA:BB:CC:00:11:22")
        self.assertIn("src-mac-address=AA:BB:CC:00:11:22", line)
        self.assertNotIn("src-address=", line)
        with mock.patch.object(adopt, "box_mac_for", return_value="AA:BB:CC:00:11:22"), \
                mock.patch.object(adopt, "box_networks",
                                  return_value=[("enp0s31f6", ipaddress.IPv4Interface("192.168.1.126/24"))]):
            allow, mac = adopt.box_allow_for("192.168.1.124", "192.168.1.126")
        self.assertEqual((allow, mac), ("192.168.1.0/24", "AA:BB:CC:00:11:22"))
        cmds = paste_commands("easyhotspot", "192.168.1.126", "pw", mac=mac, allow=allow)
        self.assertIn("address=192.168.1.0/24", cmds)
        self.assertIn("available-from=192.168.1.0/24", cmds)
        # through a route: the box's address only, never a MAC (it would be the upstream router's)
        with mock.patch.object(adopt, "box_mac_for", return_value=None):
            self.assertEqual(adopt.box_allow_for("10.9.0.1", "192.168.1.126"), ("192.168.1.126/32", None))

    def test_ssh_silent_but_ping_answers_explains_the_default_firewall(self):
        from apps.mikrotik.services import adopt
        with mock.patch.object(adopt, "source_address", return_value="192.168.1.239"), \
                mock.patch.object(adopt, "box_mac_for", return_value=None), \
                mock.patch("subprocess.run", return_value=mock.Mock(returncode=0)):
            msg = adopt.why_silent("192.168.1.124", 22)
        self.assertIn("default firewall", msg)
        self.assertIn(adopt.let_in_line("192.168.1.239"), msg)


class ReopenTests(unittest.TestCase):
    """Connect said "[Errno 9] Bad file descriptor": the RouterOS-api library had closed the socket after a reply it
    could not read, and every later command failed. The box now opens the connection again and goes on."""

    def _wrap(self, conns):
        from apps.mikrotik.services import routeros
        from unittest import mock
        made = iter(conns[1:])
        mt = mock.Mock(host="192.168.1.124", name="TapTap K")
        with mock.patch.object(routeros, "_api_conn", side_effect=lambda m, t: (mock.Mock(), next(made))):
            r = routeros._Resilient(mt, 8, "auto", mock.Mock(), conns[0])
            return r, mock.patch.object(routeros, "_api_conn", side_effect=lambda m, t: (mock.Mock(), next(made)))

    def _conn(self, error=None, rows=None):
        from unittest import mock
        res = mock.Mock()
        if error:
            res.get.side_effect = error
            res.add.side_effect = error
        else:
            res.get.return_value = rows or [{"name": "ok"}]
            res.add.return_value = "*1"
        c = mock.Mock()
        c.get_resource.return_value = res
        return c

    def test_read_is_sent_again_on_a_new_connection(self):
        dead, fresh = self._conn(OSError(9, "Bad file descriptor")), self._conn(rows=[{"name": "TapTap K"}])
        r, patch = self._wrap([dead, fresh])
        with patch:
            self.assertEqual(r.get_resource("/system/identity").get(), [{"name": "TapTap K"}])
        self.assertEqual(r.reopened, 1)

    def test_change_never_sent_is_sent_again(self):
        dead, fresh = self._conn(OSError(9, "Bad file descriptor")), self._conn()
        r, patch = self._wrap([dead, fresh])
        with patch:
            self.assertEqual(r.get_resource("/radius").add(address="1.2.3.4"), "*1")

    def test_change_cut_halfway_is_not_sent_twice(self):
        class RouterOsApiConnectionError(Exception):
            pass
        dead = self._conn(RouterOsApiConnectionError("reset"))
        r, patch = self._wrap([dead, self._conn()])
        with patch, self.assertRaises(RouterOsApiConnectionError):
            r.get_resource("/radius").add(address="1.2.3.4")

    def test_other_errors_pass_through(self):
        from routeros_api.exceptions import RouterOsApiCommunicationError
        dead = self._conn(RouterOsApiCommunicationError("failure: already have such entry", b""))
        r, patch = self._wrap([dead, self._conn()])
        with patch, self.assertRaises(RouterOsApiCommunicationError):
            r.get_resource("/radius").get()
        self.assertEqual(r.reopened, 0)


class SilentSSHTests(TestCase):
    """"answers ping but not SSH :22": the let-in line also clears raw and the drop lists, and when SSH stays silent
    the admin login is tried over the API (the router's own page often shows it Online — the API gets through)."""

    def test_line_covers_raw_and_drop_lists(self):
        from apps.mikrotik.services import adopt
        line = adopt.let_in_line("192.168.1.126", "48:4D:7E:D8:EF:2B")
        self.assertIn('/ip firewall raw remove [find where comment="EasyHotSpot box" and dynamic=no]', line)
        self.assertNotIn("!dynamic", line)
        self.assertIn("/ip firewall raw add chain=prerouting src-mac-address=48:4D:7E:D8:EF:2B action=accept", line)
        self.assertIn('place-before=[:pick $r 0]', line)
        self.assertIn('address-list remove [find where address="192.168.1.126"', line)
        self.assertEqual(line.count("{"), line.count("}"))
        self.assertEqual(line.count("["), line.count("]"))

    def test_api_cli_reads_menus_and_runs_commands_as_a_script(self):
        from apps.mikrotik.services import adopt
        c = mock.Mock()
        svc, scripts = mock.Mock(), mock.Mock()
        svc.get.return_value = [{"id": "*7", "name": "api", "available-from": "192.168.1.0/24"}]
        scripts.get.return_value = [{"id": "*9"}]
        c.get_resource.side_effect = lambda p: scripts if p == "/system/script" else svc
        cli = adopt._APICli(mock.Mock(), c)
        text = adopt._run(cli, "/ip service print terse where name=api")
        self.assertIn("available-from=192.168.1.0/24", text)
        svc.get.assert_called_with(name="api")
        adopt._run(cli, "/ip service set ssh disabled=no")
        self.assertEqual(scripts.add.call_args.kwargs["source"], "/ip service set ssh disabled=no")
        scripts.call.assert_called_with("run", {"number": "*9"})
        scripts.remove.assert_called_with(id="*9")
        scripts.call.side_effect = Exception("failure: no such item")
        with self.assertRaises(adopt.AdoptError):
            adopt._run(cli, "/ip service set nope disabled=no")

    def test_silent_ssh_falls_back_to_the_api(self):
        import paramiko

        from apps.mikrotik.services import adopt
        fake = object()
        with mock.patch.object(paramiko.SSHClient, "connect", side_effect=OSError("timed out")), \
                mock.patch.object(adopt, "_admin_api", return_value=fake) as viaapi:
            cli, key = adopt._ssh("192.168.1.124", 22, "admin", "pw")
        self.assertIs(cli, fake)
        viaapi.assert_called_once()
        with mock.patch.object(paramiko.SSHClient, "connect", side_effect=OSError("timed out")), \
                mock.patch.object(adopt, "_admin_api", return_value=None), \
                mock.patch.object(adopt, "why_silent", return_value="silent both"), \
                self.assertRaisesRegex(adopt.AdoptError, "silent both"):
            adopt._ssh("192.168.1.124", 22, "admin", "pw")
