"""The service behind the apps' public address (systemd ehs-share, apps/docker/share/client.py)."""
import asyncio

from django.core.management.base import BaseCommand


class Command(BaseCommand):
    help = "Keep the web apps' public address open through TapTap's relay."

    def handle(self, *args, **opts):
        from apps.docker.services import share
        from apps.docker.share.client import Client
        try:
            asyncio.run(Client().forever(share.open_line, share.note))
        except KeyboardInterrupt:
            pass
