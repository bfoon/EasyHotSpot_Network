"""ehs-nvr — EasyHotSpot CCTV: records, analyses and streams the cameras (see apps/cctv/nvr/supervisor.py)."""
import logging

from django.core.management.base import BaseCommand


class Command(BaseCommand):
    help = "Run the CCTV recorder (systemd: ehs-nvr)"

    def handle(self, *a, **o):
        logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
        from apps.cctv.nvr.supervisor import Supervisor
        Supervisor().run()
