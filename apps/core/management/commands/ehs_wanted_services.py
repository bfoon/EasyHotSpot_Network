"""Optional services this box should be running, one per line — read by the updater (`ehs refresh`, in-app
updates) so a service a module needs is enabled even on boxes installed before the module existed."""
from django.core.management.base import BaseCommand


class Command(BaseCommand):
    help = "Print the optional systemd services the enabled modules need."

    def handle(self, *a, **o):
        from apps.core.models import Module
        self.stdout.write("ehs-worker-fast")          # the hotspot's own jobs: on every box
        on = set(Module.objects.filter(enabled=True).values_list("key", flat=True))
        if "mikrotik" in on:
            self.stdout.write("ehs-radius")
