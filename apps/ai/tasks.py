import logging

from celery import shared_task

log = logging.getLogger("ehs.ai")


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
    return run()


@shared_task
def run_mission_now(mission_id, by="admin"):
    from .models import Mission
    from .services import run_mission
    m = Mission.objects.filter(pk=mission_id).first()
    if m:
        run_mission(m, triggered_by=by)
