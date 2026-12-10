"""Map tiles, served by the box itself: /maps/tiles/<layer>/<z>/<x>/<y>.png

Why the box fetches them instead of the browser:
  * CARTO's basemaps now need an API key — without one every tile is an "API KEY REQUIRED" picture.
  * OpenStreetMap's volunteer servers answer 403 "Access blocked" to browsers that send no Referer (our pages are
    served from a LAN address with a same-origin referrer policy), and they ask apps to identify themselves.
  * Hotspot customers who have not paid yet cannot reach the internet at all, but they can always reach the box.

So the box asks upstream with an honest User-Agent, keeps every tile on disk (OSM's tile policy asks for at least
7 days of caching), and hands the browser a same-origin picture.  No keys, no tracking, works behind the walled garden,
and a tile seen once keeps working when the uplink is down.
"""
import logging
import os
import tempfile
import time
from pathlib import Path

import requests
from django.conf import settings
from django.http import FileResponse, Http404, HttpResponse
from django.views.decorators.http import require_GET

log = logging.getLogger(__name__)

# Each layer: upstream URLs tried in order ({z}/{x}/{y}), content type, and its attribution text.
LAYERS = {
    "streets": {
        "urls": ["https://tile.openstreetmap.org/{z}/{x}/{y}.png",
                 "https://server.arcgisonline.com/ArcGIS/rest/services/World_Street_Map/MapServer/tile/{z}/{y}/{x}"],
        "type": "image/png", "max_zoom": 19,
        "attribution": "&copy; OpenStreetMap contributors",
    },
    "satellite": {
        "urls": ["https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}"],
        "type": "image/jpeg", "max_zoom": 19,
        "attribution": "Imagery &copy; Esri, Maxar, Earthstar Geographics",
    },
    "topo": {
        "urls": ["https://server.arcgisonline.com/ArcGIS/rest/services/World_Topo_Map/MapServer/tile/{z}/{y}/{x}"],
        "type": "image/jpeg", "max_zoom": 19,
        "attribution": "Tiles &copy; Esri, HERE, Garmin, &copy; OpenStreetMap contributors",
    },
}

FRESH = 30 * 86400          # refetch a cached tile after 30 days (an old one is still served if refetching fails)
TIMEOUT = (4, 8)            # connect, read
BROWSER_CACHE = 7 * 86400


def tile_dir():
    return Path(getattr(settings, "EHS_TILE_DIR", "") or Path(settings.DATA_DIR) / "tiles")


def _user_agent():
    return (f"EasyHotSpot/{getattr(settings, 'VERSION', '1')} (hotspot gateway tile cache; "
            "+https://github.com/bfoon/EasyHotSpot_Network)")


def _fetch(layer, z, x, y):
    """The tile's bytes from the first upstream that gives a real image, or None."""
    headers = {"User-Agent": _user_agent(), "Accept": "image/png,image/jpeg,image/*;q=0.8"}
    for url in LAYERS[layer]["urls"]:
        try:
            r = requests.get(url.format(z=z, x=x, y=y), headers=headers, timeout=TIMEOUT)
        except requests.RequestException as e:
            log.info("map tile %s/%s/%s/%s from %s failed: %s", layer, z, x, y, url.split("/")[2], e)
            continue
        if r.status_code == 200 and r.headers.get("content-type", "").startswith("image/") and len(r.content) > 60:
            return r.content
        log.info("map tile %s/%s/%s/%s from %s: HTTP %s", layer, z, x, y, url.split("/")[2], r.status_code)
    return None


def _store(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".t")
    with os.fdopen(fd, "wb") as f:
        f.write(data)
    os.replace(tmp, path)       # atomic: a half-written tile is never served


def _serve(path, ctype):
    resp = FileResponse(open(path, "rb"), content_type=ctype)
    resp["Cache-Control"] = f"public, max-age={BROWSER_CACHE}"
    return resp


@require_GET
def tile(request, layer, z, x, y):
    if layer not in LAYERS:
        raise Http404("no such map layer")
    spec = LAYERS[layer]
    if not (0 <= z <= spec["max_zoom"]) or not (0 <= x < 2 ** z) or not (0 <= y < 2 ** z):
        raise Http404("tile out of range")
    path = tile_dir() / layer / str(z) / str(x) / f"{y}"
    try:
        age = time.time() - path.stat().st_mtime
    except OSError:
        age = None
    if age is not None and age < FRESH:
        return _serve(path, spec["type"])
    data = _fetch(layer, z, x, y)
    if data:
        try:
            _store(path, data)
        except OSError as e:            # full or read-only disk: still answer, just without keeping it
            log.warning("could not cache map tile %s: %s", path, e)
            resp = HttpResponse(data, content_type=spec["type"])
            resp["Cache-Control"] = f"public, max-age={BROWSER_CACHE}"
            return resp
        return _serve(path, spec["type"])
    if age is not None:                 # offline: an old tile beats a hole in the map
        return _serve(path, spec["type"])
    resp = HttpResponse(status=502)     # the browser's tileerror fires and the page says so
    resp["Cache-Control"] = "no-store"
    return resp

