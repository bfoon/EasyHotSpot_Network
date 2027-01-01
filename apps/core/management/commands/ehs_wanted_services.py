"""Optional services this box should be running, one per line — read by the updater (`ehs refresh`, in-app
updates) so a service a module needs is enabled even on boxes installed before the module existed.

It runs in the middle of an update, while the old code is still serving, so it must answer fast: no system checks
(those import every URL and view), and it gives up on a busy database after a few seconds instead of waiting."""
from django.core.management.base import BaseCommand
from django.db import connection


class Command(BaseCommand):
    help = "Print the optional systemd services the enabled modules need."
    requires_system_checks = []
    requires_migrations_checks = False

    def handle(self, *a, **o):
        self.stdout.write("ehs-worker-fast")          # the hotspot's own jobs: on every box
        try:
            if connection.vendor == "postgresql":
                with connection.cursor() as c:     # a locked table answers with an error, not a hang
                    c.execute("SET lock_timeout = '5s'; SET statement_timeout = '10s'")
            from apps.core.models import Module
            on = set(Module.objects.filter(enabled=True).values_list("key", flat=True))
        except Exception as e:                      # noqa: BLE001 — the updater keeps enabled services anyway
            self.stderr.write(f"could not read the modules: {e}")
            return
        if "files" in on:
            self.stdout.write("ehs-line")
            try:
                from apps.meetings.ears import wanted
                if wanted():                                              # an admin gave the box ears
                    self.stdout.write("ehs-scribe")
            except Exception:                                             # noqa: BLE001 — before its table is there
                pass
        if "mikrotik" in on:
            self.stdout.write("ehs-radius")
        if "team" in on:
            self.stdout.write("ehs-team")
        if "cctv" in on:
            self.stdout.write("ehs-nvr")
        if "iot" in on:
            self.stdout.write("ehs-iot")
        if "fleet" in on:
            self.stdout.write("ehs-fleet")
        if "proxy" in on:
            self.stdout.write("ehs-proxy")
        if "cdn" in on:
            try:
                from apps.cdn.models import CdnSettings
                if CdnSettings.objects.filter(enabled=True).exists():     # the owner switched taking part on
                    self.stdout.write("ehs-cdn")
            except Exception:                                             # noqa: BLE001
                pass
        if "talk" in on:
            self.stdout.write("asterisk")
