import tempfile
from unittest import mock

from django.test import TestCase, override_settings

PNG = b"\x89PNG\r\n\x1a\n" + b"\0" * 100


def _resp(status=200, ctype="image/png", body=PNG):
    r = mock.Mock(status_code=status, content=body)
    r.headers = {"content-type": ctype}
    return r


class MapTileTests(TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        o = override_settings(EHS_TILE_DIR=self.tmp.name)
        o.enable()
        self.addCleanup(o.disable)

    def body(self, r):
        return b"".join(r.streaming_content) if r.streaming else r.content

    def test_tiles_are_public_fetched_with_an_honest_user_agent_and_cached(self):
        with mock.patch("apps.core.maptiles.requests.get", return_value=_resp()) as get:
            r = self.client.get("/maps/tiles/streets/3/4/2.png")     # no login: hotspot customers see maps too
            self.assertEqual(r.status_code, 200)
            self.assertEqual(self.body(r), PNG)
            self.assertIn("max-age", r["Cache-Control"])
            url = get.call_args[0][0]
            self.assertEqual(url, "https://tile.openstreetmap.org/3/4/2.png")
            self.assertIn("EasyHotSpot/", get.call_args[1]["headers"]["User-Agent"])
            self.client.get("/maps/tiles/streets/3/4/2.png")
            self.assertEqual(get.call_count, 1)                         # second time from the box's disk

    def test_streets_fall_back_to_esri_when_openstreetmap_refuses(self):
        with mock.patch("apps.core.maptiles.requests.get", side_effect=[_resp(403), _resp()]) as get:
            r = self.client.get("/maps/tiles/streets/1/0/1.png")
        self.assertEqual(r.status_code, 200)
        self.assertIn("arcgisonline.com", get.call_args_list[1][0][0])
        self.assertTrue(get.call_args_list[1][0][0].endswith("/tile/1/1/0"))   # Esri is z/y/x

    def test_satellite_uses_esri_and_bad_tiles_are_refused(self):
        with mock.patch("apps.core.maptiles.requests.get", return_value=_resp(ctype="image/jpeg")):
            r = self.client.get("/maps/tiles/satellite/2/1/3.png")
        self.assertEqual(r["Content-Type"], "image/jpeg")
        self.assertEqual(self.client.get("/maps/tiles/carto/1/0/0.png").status_code, 404)
        self.assertEqual(self.client.get("/maps/tiles/streets/2/4/0.png").status_code, 404)
        self.assertEqual(self.client.get("/maps/tiles/streets/25/0/0.png").status_code, 404)

    def test_no_upstream_gives_502_so_the_page_can_say_so(self):
        import requests
        with mock.patch("apps.core.maptiles.requests.get", side_effect=requests.ConnectionError("down")):
            r = self.client.get("/maps/tiles/streets/1/0/0.png")
        self.assertEqual(r.status_code, 502)

    def test_no_page_asks_the_browser_for_keyed_or_blocked_tile_servers(self):
        from pathlib import Path
        root = Path(__file__).resolve().parent.parent
        for f in [root / "templates/devices/map.html", root / "static/printing/geo.js"]:
            text = f.read_text()
            self.assertNotIn("cartocdn", text)
            self.assertNotIn("tile.openstreetmap.org", text)
            self.assertIn("/maps/tiles/", text)
