"""
ehs-secd — EasyHotSpot Shield's log collector.

* follows Suricata's eve.json (handles rotation and truncation),
* follows sshd in the systemd journal,
and feeds every record through apps.security.services.ingest (scoring, incidents,
alerts, active response).  Runs as the `ehs` user (groups: systemd-journal).
"""
import json
import os
import signal
import subprocess
import threading
import time

from django.core.management.base import BaseCommand
from django.db import close_old_connections

EVE = "/var/log/easyhotspot/suricata/eve.json"
STATE = "/var/lib/easyhotspot/secd-offset.json"


class Follower:
    """tail -F with a remembered offset (so a restart does not replay or lose alerts)."""

    def __init__(self, path, state=STATE):
        self.path, self.state = path, state
        self.f, self.inode = None, None

    def _saved(self):
        try:
            d = json.load(open(self.state))
            return d.get("inode"), d.get("offset", 0)
        except (OSError, ValueError):
            return None, 0

    def save(self):
        if self.f:
            try:
                with open(self.state + ".tmp", "w") as fh:
                    json.dump({"inode": self.inode, "offset": self.f.tell()}, fh)
                os.replace(self.state + ".tmp", self.state)
            except OSError:
                pass

    def _open(self):
        try:
            st = os.stat(self.path)
        except OSError:
            return False
        self.f = open(self.path, "r", errors="replace")
        self.inode = st.st_ino
        inode, off = self._saved()
        if inode == st.st_ino and off <= st.st_size:
            self.f.seek(off)
        else:
            self.f.seek(max(0, st.st_size - 256 * 1024))   # new file: take only the recent tail
            self.f.readline()
        return True

    def lines(self):
        if self.f is None and not self._open():
            return []
        out = []
        while len(out) < 2000:
            pos = self.f.tell()
            line = self.f.readline()
            if not line:
                break
            if not line.endswith("\n"):
                self.f.seek(pos)        # partial line: wait for the rest
                break
            out.append(line)
        if not out:
            try:
                st = os.stat(self.path)
                if st.st_ino != self.inode or st.st_size < self.f.tell():
                    self.f.close()
                    self.f = None        # rotated or truncated: reopen from start
                    try:
                        os.remove(self.state)
                    except OSError:
                        pass
                    if self._open():
                        self.f.seek(0)
            except OSError:
                pass
        return out


class Command(BaseCommand):
    help = "EasyHotSpot Shield log collector (eve.json + sshd journal)"

    def add_arguments(self, p):
        p.add_argument("--eve", default=EVE)
        p.add_argument("--once", action="store_true", help="Read what is there and exit (for tests / backfill)")
        p.add_argument("--from-start", action="store_true")

    def handle(self, *a, **o):
        from apps.security.services.ingest import handle_journal, ingest_eve_line
        self.stop = False
        signal.signal(signal.SIGTERM, lambda *_: setattr(self, "stop", True))
        fol = Follower(o["eve"])
        if o["from_start"]:
            try:
                os.remove(STATE)
            except OSError:
                pass
            if fol._open():
                fol.f.seek(0)
        if not o["once"]:
            threading.Thread(target=self._journal, args=(handle_journal,), daemon=True).start()
        n, last_save = 0, time.time()
        while not self.stop:
            batch = fol.lines()
            for line in batch:
                try:
                    if ingest_eve_line(line):
                        n += 1
                except Exception as e:      # never die on one bad record
                    self.stderr.write(f"ingest error: {e}")
                    close_old_connections()
            if time.time() - last_save > 5:
                fol.save()
                last_save = time.time()
            if o["once"] and not batch:
                break
            if not batch:
                time.sleep(1)
                close_old_connections()
        fol.save()
        self.stdout.write(f"ingested {n} events")

    def _journal(self, handle):
        # sshd logins, and USB devices plugged into the box (Console Guard udev rule: logger -t ehs-usb)
        cmd = ["journalctl", "-f", "-n", "0", "-o", "json", "SYSLOG_IDENTIFIER=sshd", "+",
               "SYSLOG_IDENTIFIER=sshd-session", "+", "SYSLOG_IDENTIFIER=ehs-usb"]
        while not self.stop:
            try:
                p = subprocess.Popen(cmd, stdout=subprocess.PIPE, text=True)
            except OSError:
                return
            for line in p.stdout:
                if self.stop:
                    break
                try:
                    handle(json.loads(line))
                except Exception:
                    close_old_connections()
            p.wait()
            time.sleep(5)
