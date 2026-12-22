"""Windows build PCs: a small PowerShell helper on a Windows PC asks the box for pipeline steps that say
`runs_on: windows` (Flutter for Windows, Visual Studio / MSBuild…), runs them in a fresh folder, and sends back the
log as it goes and the files the step made. The PC only ever talks to the box; the box never reaches into it."""
import hashlib
import secrets
import zipfile
from pathlib import Path

from django.conf import settings
from django.utils import timezone

from ..models import BuildHelper, HelperJob

SCRIPT = Path(settings.BASE_DIR) / "packaging" / "docker" / "ehs-build-helper.ps1"
VERSION = "1"


def _hash(token):
    return hashlib.sha256(token.encode()).hexdigest()


def add(name):
    token = secrets.token_urlsafe(32)
    h = BuildHelper.objects.create(name=name.strip()[:60], token_hash=_hash(token))
    return h, token


def new_token(helper):
    token = secrets.token_urlsafe(32)
    BuildHelper.objects.filter(pk=helper.pk).update(token_hash=_hash(token))
    return token


def by_token(token):
    if not token or len(token) < 30:
        return None
    return BuildHelper.objects.filter(token_hash=_hash(token), enabled=True).first()


def online(h):
    return bool(h.last_seen and h.last_seen > timezone.now() - timezone.timedelta(minutes=2))


def script(box_url, token, name):
    """The helper for one PC, with the box's address and its key already in it."""
    text = SCRIPT.read_text(encoding="utf-8")
    return (text.replace("__EHS_BOX__", box_url.rstrip("/")).replace("__EHS_TOKEN__", token)
            .replace("__EHS_NAME__", name.replace("'", "")).replace("__EHS_VERSION__", VERSION))


def seen(h, info, ip):
    tools = {str(k)[:30]: str(v)[:60] for k, v in (info.get("tools") or {}).items() if v}
    BuildHelper.objects.filter(pk=h.pk).update(
        last_seen=timezone.now(), last_ip=(ip or "")[:45], os=str(info.get("os") or "")[:120], tools=tools,
        cpus=int(info.get("cpus") or 0), memory_mb=int(info.get("memory_mb") or 0), version=str(info.get("version") or "")[:20])
    h.tools = tools
    return h


def next_job(h):
    """The oldest waiting step this PC has the tools for (a step it already runs comes first: the PC restarted)."""
    from apps.forge.services import ci
    mine = HelperJob.objects.filter(helper=h, status="running").select_related("pjob__pipeline__repo").first()
    if mine is None:
        for hj in HelperJob.objects.filter(status="queued").select_related("pjob__pipeline__repo").order_by("created"):
            if all(n in (h.tools or {}) for n in hj.needs or []):
                n = HelperJob.objects.filter(pk=hj.pk, status="queued").update(status="running", helper=h, started=timezone.now())
                if n:
                    mine = HelperJob.objects.select_related("pjob__pipeline__repo").get(pk=hj.pk)
                    ci._say(mine.pjob, f"$ on the Windows PC {h.name}")
                    break
    if mine is None:
        return None
    job = mine.pjob
    env, _mask = ci._env(job)
    return {"id": str(mine.pk), "name": job.name, "repo": job.pipeline.repo.name, "script": job.spec.get("script", []),
            "env": env, "timeout": min(job.spec.get("timeout") or 3600, 6 * 3600),
            "artifacts": job.spec.get("artifacts", [])}


def log(hj, text):
    from apps.forge.services import ci
    if hj.status == "running":
        ci._say(hj.pjob, str(text)[-200000:])


def finish(hj, code, archive=None):
    """The step ended on the PC: its files go into the step's folder, where the box keeps the artifacts."""
    from apps.forge.services import ci
    job = hj.pjob
    p = job.pipeline
    work = ci.data("work") / f"p{p.pk}-j{job.pk}"
    kept = 0
    if archive is not None and work.is_dir():
        real = work.resolve()
        with zipfile.ZipFile(archive) as z:
            for i in z.infolist():
                if i.is_dir() or len(z.infolist()) > 50000:
                    continue
                target = (real / i.filename).resolve()
                if real not in target.parents or (i.external_attr >> 16) & 0o170000 == 0o120000:
                    continue
                target.parent.mkdir(parents=True, exist_ok=True)
                with z.open(i) as src, open(target, "wb") as dst:
                    while True:
                        chunk = src.read(1 << 20)
                        if not chunk:
                            break
                        dst.write(chunk)
                kept += 1
    ok = int(code) == 0
    HelperJob.objects.filter(pk=hj.pk).update(status="success" if ok else "failed", exit_code=int(code), finished=timezone.now())
    if hj.helper_id:
        BuildHelper.objects.filter(pk=hj.helper_id).update(builds=(hj.helper.builds if hj.helper else 0) + 1)
    ci._say(job, f"The Windows PC finished: exit {code}, {kept} file{'s' if kept != 1 else ''} back.")
    return kept
