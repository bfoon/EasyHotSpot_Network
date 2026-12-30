import logging

from celery import shared_task
from django.utils import timezone

log = logging.getLogger("ehs.docker")


@shared_task(soft_time_limit=170, time_limit=200)
def go_live(pipeline_id):
    """The fast lane of a push: when only a few files changed, they are live in seconds. Anything else goes the usual way."""
    from apps.forge.models import Pipeline
    from apps.forge.tasks import run_pipeline

    from .services import fast
    p = Pipeline.objects.select_related("repo").filter(pk=pipeline_id, status="pending").first()
    if p is not None and not fast.run(p):
        run_pipeline.delay(p.pk)


@shared_task(ignore_result=True, soft_time_limit=4000, time_limit=4200)
def install_engine(source="docker"):
    from .services import engine
    return engine.install(source)


@shared_task(ignore_result=True, soft_time_limit=2000, time_limit=2100)
def engine_action(action):
    from .services import engine
    try:
        engine.engine(action)
        engine.say("done", {"update": "Docker is up to date.", "restart": "Docker restarted.", "start": "Docker started.",
                            "stop": "Docker stopped: the apps are down until it starts."}.get(action, "Done."))
    except engine.DockerError as e:
        engine.say("failed", f"Docker could not {action}: {e}")


@shared_task(ignore_result=True, soft_time_limit=2000, time_limit=2100)
def app_start(app_id, pull=False):
    from .models import WebApp
    from .services import webapps
    from .services.engine import DockerError
    app = WebApp.objects.filter(pk=app_id).first()
    if app is None:
        return False
    try:
        return webapps.start(app, pull=pull)
    except DockerError as e:
        log.warning("app %s: %s", app.name, e)
        return False


@shared_task(ignore_result=True, soft_time_limit=2000, time_limit=2100)
def app_heal(app_id):
    """“Find out why”: put right what the doctor found."""
    from .models import WebApp
    from .services import doctor, webapps
    from .services.engine import DockerError
    app = WebApp.objects.filter(pk=app_id).first()
    if app is None:
        return False
    try:
        found = doctor.look(app)
        if found["fix"]:
            doctor.heal(app, found)
        ok = webapps.check_health(app, wait=120, progress=webapps.Progress(app))
        if ok and app.status == "failed":
            webapps.late(app)
        return ok
    except DockerError as e:
        log.warning("app %s: %s", app.name, e)
        return False


@shared_task(ignore_result=True, soft_time_limit=400, time_limit=420)
def app_wake(app_id):
    from .models import WebApp
    from .services import webapps
    a = WebApp.objects.filter(pk=app_id).first()
    return webapps.wake(a, wait=60) if a else False


@shared_task(ignore_result=True, soft_time_limit=2000, time_limit=2100)
def app_update(app_id):
    """Download newer images of the app (WordPress, Ghost…) and run them; the version before it if they don't answer."""
    from .models import WebApp
    from .services import webapps
    from .services.engine import DockerError
    app = WebApp.objects.filter(pk=app_id).first()
    if app is None:
        return False
    image = (app.spec.get("services", {}).get(app.main) or {}).get("image", "")
    try:
        webapps.deploy(app, app.image_tag or image, message="update: newer images", by="update")
        return True
    except DockerError as e:
        log.warning("app %s update: %s", app.name, e)
        return False


@shared_task(ignore_result=True, soft_time_limit=4000, time_limit=4200)
def tool_install(key, tag=""):
    """Download a build tool (or a newer build of it). The box's own updates have nothing to do with it."""
    from .models import ToolPack
    from .services import catalog
    from .services.engine import DockerError, call
    t = catalog.tool(key)
    pack = ToolPack.objects.filter(key=key).first()
    if t is None and pack is None:
        return False
    image = f"{t['image']}:{tag or (pack.tag if pack else t['tag'])}" if t else pack.image
    pack, _ = ToolPack.objects.update_or_create(key=key, defaults={"image": image})
    first = pack.status in ("none", "failed") or not pack.image_id
    ToolPack.objects.filter(pk=pack.pk).update(status="installing" if first else "updating", note="")
    try:
        r = call("docker_pull", timeout=3700, ref=image)
    except DockerError as e:
        ToolPack.objects.filter(pk=pack.pk).update(status="failed" if first else "ready", note=str(e)[:300],
                                                   checked_at=timezone.now())
        return False
    now = timezone.now()
    ToolPack.objects.filter(pk=pack.pk).update(
        status="ready", image_id=r.get("id", "")[:80], bytes=r.get("bytes", 0), checked_at=now,
        installed_at=pack.installed_at or now, updated_at=now if r.get("changed") or first else pack.updated_at,
        note="A newer build was downloaded." if r.get("changed") and not first else ("Up to date." if not first else ""))
    return True


@shared_task(ignore_result=True, soft_time_limit=600, time_limit=660)
def tool_remove(key):
    from .models import ToolPack
    from .services.engine import DockerError, call
    pack = ToolPack.objects.filter(key=key).first()
    if pack is None:
        return False
    ToolPack.objects.filter(pk=pack.pk).update(status="removing")
    try:
        call("docker_image_rm", ref=pack.image, timeout=200)
    except DockerError as e:
        if "No such image" not in str(e):
            ToolPack.objects.filter(pk=pack.pk).update(status="ready", note=str(e)[:300])
            return False
    try:
        call("docker_volume_rm", name=f"ehs-cache-{pack.key}", timeout=200)
    except DockerError:
        pass
    pack.delete()
    return True


@shared_task(ignore_result=True, soft_time_limit=120, time_limit=150)
def sample():
    from apps.core.modules import is_enabled
    if not is_enabled("docker"):
        return 0
    from .services import monitor
    return monitor.sample()


@shared_task(ignore_result=True, soft_time_limit=300, time_limit=330)
def health_round():
    """Every 2 minutes: ask each running app for its page; a change of answer is a box alert."""
    from apps.core.modules import is_enabled
    if not is_enabled("docker"):
        return 0
    from apps.monitoring.services import notify

    from django.core.cache import cache

    from .models import WebApp
    from .services import doctor, webapps
    from .services import share
    share.expire()
    if cache.get("docker-proxy-rev") != webapps.PROXY_REV and WebApp.objects.exclude(status="new").exists():
        try:                                 # after an update of the box: its apps' sites as this version writes them
            webapps.sync_proxy()
            cache.set("docker-proxy-rev", webapps.PROXY_REV, None)
        except Exception:                    # noqa: BLE001 — next round
            pass
    n = 0
    for app in WebApp.objects.filter(status="running"):
        was = app.health
        ok = webapps.check_health(app)
        if was == "ok" and not ok:
            notify("warning", "docker", f"The web app {app.name} does not answer", webapps.url(app), dedupe_minutes=30)
        elif was == "down" and not ok:           # the second round without an answer: can the box do something?
            try:
                done = doctor.heal_running(app)
                if done:
                    notify("info", "docker", f"The box repaired {app.name}", done, dedupe_minutes=60)
            except Exception as e:               # noqa: BLE001 — the other apps are looked after too
                log.warning("app %s: %s", app.name, e)
        n += 1
    for app in WebApp.objects.filter(status="failed"):
        try:
            if webapps.late(app):
                notify("info", "docker", f"{app.title} is live", f"It needed longer than usual: {webapps.url(app)}", dedupe_minutes=60)
        except Exception as e:                   # noqa: BLE001
            log.warning("app %s: %s", app.name, e)
    return n


@shared_task(ignore_result=True, soft_time_limit=120, time_limit=150)
def refresh_catalog():
    from apps.core.modules import is_enabled
    if not is_enabled("docker"):
        return False
    from .services import catalog
    return bool(catalog.refresh())


@shared_task(ignore_result=True, soft_time_limit=7000, time_limit=7200)
def nightly():
    """Clean up (old build containers, unused layers, week-old build cache); on Sunday night newer builds of the
    tools, when that is switched on."""
    from apps.core.modules import is_enabled
    if not is_enabled("docker"):
        return False
    from .models import DockerSettings, ToolPack
    from .services.engine import DockerError, call
    s = DockerSettings.get()
    if not s.installed:
        return False
    if s.auto_clean:
        try:
            call("docker_prune", what="safe", timeout=1000)
        except DockerError as e:
            log.warning("docker prune: %s", e)
    if s.auto_update_tools and timezone.localtime().weekday() == 6:
        for pack in ToolPack.objects.filter(status="ready"):
            tool_install(pack.key)
    return True
