"""What the box can install: build tools (images pipelines build in) and app templates.

The box carries a copy (packaging/docker/catalog.json) and reads the newest one from its update source every 6 hours,
so a new tool or a newer version arrives without a box update. The images themselves come from their registries."""
import json
import re
import secrets
from pathlib import Path

from django.conf import settings
from django.utils import timezone

from ..models import DockerSettings

BUNDLED = Path(settings.BASE_DIR) / "packaging" / "docker" / "catalog.json"
KEY = re.compile(r"^[a-z][a-z0-9-]{1,29}$")


def bundled():
    try:
        return json.loads(BUNDLED.read_text())
    except (OSError, ValueError):
        return {"version": 0, "tools": [], "apps": []}


def _valid(doc):
    """A catalog read from the network: only well-formed entries; images checked like the agent checks them."""
    from agent.docker import IMAGE
    if not isinstance(doc, dict):
        return None
    tools = []
    for t in doc.get("tools") or []:
        if not isinstance(t, dict) or not KEY.match(str(t.get("key", ""))):
            continue
        tags = [str(x) for x in t.get("tags") or [] if re.match(r"^[A-Za-z0-9_][A-Za-z0-9_.-]{0,60}$", str(x))]
        image = str(t.get("image", ""))
        if not tags or not IMAGE.match(f"{image}:{tags[0]}"):
            continue
        tools.append({**{k: t.get(k) for k in ("key", "name", "group", "icon", "image", "size_gb", "min_ram_gb", "desc",
                                               "recipe", "targets", "cache")},
                      "tags": tags, "tag": str(t.get("tag") or tags[0])})
    apps = []
    for a in doc.get("apps") or []:
        if not isinstance(a, dict) or not KEY.match(str(a.get("key", ""))) or not isinstance(a.get("services"), dict):
            continue
        if all(IMAGE.match(str((s or {}).get("image", ""))) for s in a["services"].values()):
            apps.append(a)
    return {**{k: doc.get(k) for k in ("version", "updated", "note", "windows_pc")}, "tools": tools, "apps": apps}


def current():
    """The newest catalog this box has: the one read from the update source if it is newer than the copy it carries."""
    mine = bundled()
    got = DockerSettings.get().catalog or {}
    return got if (got.get("version") or 0) >= (mine.get("version") or 0) and got.get("tools") else mine


def refresh():
    """Read the catalog from the update source (the same repository the box updates from)."""
    import requests

    from engine.update_source import source
    src = source()
    url = f"https://raw.githubusercontent.com/{src['repo']}/{src['branch']}/packaging/docker/catalog.json"
    headers = {"User-Agent": "EasyHotSpot-box"}
    if src.get("token"):
        headers["Authorization"] = f"token {src['token']}"
    s = DockerSettings.get()
    try:
        r = requests.get(url, timeout=20, headers=headers)
        r.raise_for_status()
        doc = _valid(r.json())
        if not doc or not doc["tools"]:
            raise ValueError("the catalog has no tools")
    except Exception as e:                               # noqa: BLE001 — offline: keep what the box has
        DockerSettings.objects.filter(pk=s.pk).update(catalog_note=f"Could not read the newest catalog: {str(e)[:120]}")
        return None
    DockerSettings.objects.filter(pk=s.pk).update(catalog=doc, catalog_at=timezone.now(), catalog_note="")
    return doc


def tool(key):
    return next((t for t in current().get("tools", []) if t["key"] == key), None)


def template(key):
    return next((a for a in current().get("apps", []) if a["key"] == key), None)


def fill(value, ctx, secrets_):
    """{{secret:name}} (made once per app, the same everywhere in it), {{url}}, {{host}}, {{tz}}."""
    def one(m):
        what = m.group(1)
        if what.startswith("secret:"):
            return secrets_.setdefault(what[7:], secrets.token_urlsafe(18))
        return str(ctx.get(what, ""))
    return re.sub(r"\{\{\s*([a-z]+(?::[a-z0-9_-]+)?)\s*\}\}", one, str(value))
