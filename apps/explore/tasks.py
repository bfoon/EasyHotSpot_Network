from celery import shared_task


@shared_task(soft_time_limit=240, time_limit=260)
def analyse(pk):
    """One deep look, in the worker: a router may take a minute to answer."""
    from . import deep
    from .models import Analysis
    a = Analysis.objects.filter(pk=pk, state="run").first()
    if a is None:
        return None
    try:
        return deep.run(a).score
    except Exception:
        Analysis.objects.filter(pk=pk).update(state="failed")
        raise


@shared_task(soft_time_limit=240, time_limit=260)
def design(user_id, job, text):
    from django.contrib.auth import get_user_model

    from apps.buddy import mind

    from . import ai
    u = get_user_model().objects.filter(pk=user_id, is_active=True).first()
    if u is None:
        return
    try:
        panels, minutes, title = ai.design(u, text)
    except Exception:
        mind.put(job, state="done", panels=[], text="Something tripped me up. Try again.")
        raise
    mind.put(job, state="done", panels=panels, minutes=minutes, text=title)


@shared_task(soft_time_limit=280, time_limit=300)
def explain(user_id, job, pk):
    """The result of a deep look in plain words, by the model Easy uses."""
    from django.contrib.auth import get_user_model

    from apps.ai import llm, tools
    from apps.ai.models import AiSettings
    from apps.buddy import mind
    from apps.buddy.models import BuddySettings

    from . import deep
    from .models import Analysis
    u, a = get_user_model().objects.filter(pk=user_id, is_active=True).first(), Analysis.objects.filter(pk=pk, state="done").first()
    cfg, where, why = mind.engine()
    if u is None or a is None or cfg is None:
        return mind.put(job, state="done", text=why or "No AI is set up for me.")
    text = deep.in_words(a)[:4500]
    if where == "outside" and AiSettings.get().privacy == "masked":
        text = tools.mask(text)
    cfg = {**cfg, "max_tokens": 420, "on_text": lambda t: mind.put(job, text=mind.tidy(t))}
    ask = f"FACTS:\n{text}\n\nQUESTION: What does this mean, what is probably the cause, and what do I do first, second and third?"
    try:
        res = llm.chat(cfg, mind.prompt(BuddySettings.get(), where).replace("two to four short", "five to eight short"), [{"role": "user", "content": ask}], timeout=250 if where == "box" else 60)
    except llm.LLMError as e:
        mind.brain.log.warning("explain: %s", e)
        return mind.put(job, state="done", text="My head is not working just now. The list on this page is right all the same.")
    use = res.get("usage") or {}
    AiSettings.get().charge(int(use.get("in", 0)) + int(use.get("out", 0)))
    mind.put(job, state="done", text=mind.tidy(res.get("text") or "") or "I have nothing to add.")
