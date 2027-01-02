import logging

from celery import shared_task

log = logging.getLogger("ehs.ai")


BACKGROUND = "ai:background"


class _Background:
    """Missions and the index use one of the AI worker's two places at most: a person's question never waits for them."""

    def __init__(self, ttl):
        self.ttl, self.ok = ttl, False

    def __enter__(self):
        from django.core.cache import cache
        self.ok = cache.add(BACKGROUND, 1, self.ttl)
        return self.ok

    def __exit__(self, *a):
        if self.ok:
            from django.core.cache import cache
            cache.delete(BACKGROUND)


@shared_task
def warm():
    """Someone opened the chat: the box's own engine loads its model and reads its instructions now, not after Enter."""
    from .local import warm as go
    return go()


@shared_task(soft_time_limit=460, time_limit=480)
def measure():
    """How fast is the box's own AI? (the door, way.py)"""
    from .way import measure as go
    go()


@shared_task(soft_time_limit=900, time_limit=930)
def council(j, text):
    """One question to the whole AI team."""
    from .team import run_council
    run_council(j, text)


@shared_task(soft_time_limit=900, time_limit=930)
def share(j, text):
    """One job, cut into pieces for small agents."""
    from .huddle import run
    run(j, text)


@shared_task
def chat_turn(conv_id, kind="chat"):
    from .llm import LLMError
    from .models import Conversation, Message
    from .services import AiUnavailable, run_turn
    from .tools import REGISTRY
    conv = Conversation.objects.filter(pk=conv_id).first()
    if conv is None:
        return
    only = None
    if kind == "dashboard":
        only = [n for n, t in REGISTRY.items() if t.kind == "read"] + ["create_dashboard"]
    try:
        run_turn(conv, may_act=(kind != "dashboard"), only_tools=only, force_tool=(kind == "dashboard"))
    except (LLMError, AiUnavailable) as e:
        Message.objects.create(conversation=conv, role="note", content=f"AI error: {e}")
        Conversation.objects.filter(pk=conv.pk).update(busy=False, error=str(e)[:1000])
    except Exception as e:
        log.exception("AI turn failed")
        import traceback
        tb = traceback.extract_tb(e.__traceback__)
        where = next((f"{f.filename.split('/apps/')[-1]}:{f.lineno}" for f in reversed(tb) if "/apps/" in f.filename), "")
        Message.objects.create(conversation=conv, role="note",
                               content=f"AI error: {type(e).__name__}: {e}{f' (at {where})' if where else ''}")
        Conversation.objects.filter(pk=conv.pk).update(busy=False, error=str(e)[:1000])


@shared_task
def run_due_missions():
    from .services import run_due_missions as run
    with _Background(1800) as free:
        return run() if free else {"skipped": "another background AI job runs"}


@shared_task
def run_mission_now(mission_id, by="admin"):
    from .models import Mission
    from .services import run_mission
    m = Mission.objects.filter(pk=mission_id).first()
    if m:
        with _Background(1800):
            run_mission(m, triggered_by=by)


# ------------------------------------------------------------------ the box's own AI (apps/ai/local.py, knowledge.py, docs.py)
@shared_task
def ai_job(job_id):
    """A question for the box or a document task, written into the page as it comes."""
    from .docs import run
    run(job_id)


@shared_task
def knowledge_index(budget=240):
    """Read what changed on the file server, the planner, the forms and the box's facts (every 30 minutes)."""
    from apps.core.modules import is_enabled

    from .knowledge import index
    if not is_enabled("ai"):
        return {"skipped": "AI module off"}
    with _Background(budget + 60) as free:
        return index(budget=budget) if free else {"skipped": "another background AI job runs"}


@shared_task
def local_pull(name):
    """(kept for downloads queued before the update)"""
    return local_pull_all([name])


@shared_task
def local_pull_all(names):
    """Download models one after the other: the engine's network opens once and seals again after."""
    from .local import LocalError, pull_all
    try:
        return pull_all(names)
    except LocalError as e:
        return str(e)

@shared_task
def local_install(threads, memory_mb, models):
    """Install & switch on, in the background (downloading Ollama can take longer than a page waits): the engine,
    then its models one after the other. The engine page follows both."""
    from django.core.cache import cache

    from agent import client as agent

    from .local import PULL_KEY, LocalError, pull_all
    cache.set(PULL_KEY, {"name": "the engine (Ollama)", "state": "downloading and installing", "pct": None,
                         "queue": list(models), "at": __import__("time").time()}, 6 * 3600)
    try:
        agent.call("localai_install", threads=threads, memory_mb=memory_mb, timeout=2000)
    except Exception as e:                                 # noqa: BLE001 - shown on the page
        cache.set(PULL_KEY, {"name": "the engine (Ollama)", "state": "failed", "queue": [],
                             "error": f"{e} — press Install & switch on again"[:300]}, 3600)
        return str(e)
    try:
        return pull_all(models)
    except LocalError as e:
        return str(e)
