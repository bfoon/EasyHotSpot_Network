"""The proxy service (systemd ehs-proxy): web, secure sites by name, the office proxy, the cache."""
import asyncio
import logging

from django.core.management.base import BaseCommand


class Command(BaseCommand):
    help = "Run the EasyHotSpot proxy & cache (ports 3128, 3129, 3130)."

    def add_arguments(self, parser):
        parser.add_argument("--host", default="0.0.0.0")
        parser.add_argument("--once", action="store_true", help="Start, do one round, stop (for testing)")

    def handle(self, *a, **o):
        logging.getLogger("ehs.proxy").setLevel(logging.INFO)
        try:
            import uvloop  # faster when installed; plain asyncio otherwise
            uvloop.install()
        except ImportError:
            pass
        from apps.proxy.service import Service
        asyncio.run(Service(o["host"]).run(once=o["once"]))
