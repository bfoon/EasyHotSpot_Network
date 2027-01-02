"""The document assistant and "Ask your box" — done by the AI worker, written into the page as it comes.

* ``engine()`` picks who answers: the box's own model (always, when it is installed and running); a cloud provider only
  when the admin allowed it to read box documents (AiSettings.allow_cloud_docs) and "keep everything in the box" is
  off. Otherwise it says how to switch the local model on.
* Document tasks: summary, key points, action items, a reply, more formal / simpler, translation, facts as a table,
  a question about it. A long document is read in parts and the parts' notes are put together (small models have a
  small window).
* "Ask your box": the best pieces of what this person may read (apps/ai/knowledge.py), numbered; the answer cites
  them [1] [2] and says so when the box does not know.
* "Save as a document": the result becomes an EasyOffice document in the person's own files.
"""
import html as htmlmod
import logging
import re

from django.core.cache import cache
from django.utils import timezone

log = logging.getLogger("ehs.ai.docs")
PART = 6000
LANGS = ["English", "French", "Arabic", "Spanish", "Portuguese", "Wolof", "Mandinka", "Swahili", "Hausa", "German",
         "Italian", "Chinese"]
TASKS = {
    "summary": ("Summary", "Summarise this document for a busy manager: 4 to 8 short bullet points, then one line "
                           "starting 'In short:'."),
    "points": ("Key points", "List the key points and decisions of this document as short bullet points."),
    "actions": ("Action items", "List every task or action in this document: what, who (if said) and by when (if said), "
                                "one per line as '- [ ] task — who — when'. Say 'No actions found.' if there are none."),
    "facts": ("Facts as a table", "Pull out the facts: names, organisations, dates, amounts of money, phone numbers, "
                                  "e-mails, places, reference numbers. Answer with a Markdown table: | Kind | Value | "
                                  "Where in the text |."),
    "reply": ("Draft a reply", "Draft a polite, clear reply to this document (a letter or an e-mail), ready to send. "
                               "Keep names and figures exactly as they are. Leave [brackets] where details are missing."),
    "formal": ("More formal", "Rewrite this text in a formal, professional tone. Keep every fact, name and figure."),
    "simple": ("Simpler words", "Rewrite this text in short, simple sentences anyone can read. Keep every fact and figure."),
    "translate": ("Translate", "Translate this text into {lang}. Keep the layout, names and figures. Only the translation."),
    "ask": ("A question about it", "Answer the question using only this document. Quote the words that support the "
                                   "answer. If the document does not say, answer 'The document does not say.'"),
}
SPLIT_OK = {"summary", "points", "actions", "facts"}          # read in parts, then put together
PIECEWISE = {"formal", "simple", "translate"}                 # done part by part, joined


class NoEngine(RuntimeError):
    pass


def engine(signs=0):
    """('box', model) or ('cloud', cfg) — or NoEngine with what to do. signs: how long the text is, when that is known."""
    from . import local
    from .models import AiSettings
    from . import way
    s = AiSettings.get()
    out = s.allow_cloud_docs and way.of(s, "docs") != "only" and s.enabled and s.model and (s.has_key or s.provider in ("ollama", "custom"))
    first = way.front(s, "docs")
    if first == "box" and way.slow(s, signs / way.SIGNS or 1200, 500):
        first = "outside"                                       # the owner would wait too long
    if out and first == "outside":
        return "cloud", outside_cfg(s)
    if s.local_chat_model and local.running():
        return "box", s.local_chat_model
    if way.of(s, "docs") == "only":
        raise NoEngine("The box's own AI is not running. Open AI assistant › Local AI engine and switch it on.")
    if out:
        return "cloud", outside_cfg(s)
    raise NoEngine("The box's own AI is not installed or not running (AI assistant › Local AI engine). Your documents are "
                   "not sent to a cloud provider unless an admin allows it in AI settings.")


def outside_cfg(s, job="docs"):
    """The AI team for a document that does not go to the box first (the box is then the last of the row)."""
    from . import way
    from .llm import config_from_settings
    cfg = config_from_settings(s, job)
    return way.back(cfg) if way.of(s, job) == "box" else cfg


def _say(job_id, text):
    cache.set(f"ai:job:{job_id}", text, 3600)


def _run(where, model, system, user_text, job_id=None, prefix=""):
    """One answer, streamed into the job's cache key when it comes from the box."""
    from . import local
    msgs = [{"role": "user", "content": user_text}]
    if where == "box":
        try:
            return local.stream(model, msgs, system=system, on_text=(lambda t: _say(job_id, prefix + t)) if job_id else None)
        except local.LocalError:
            model = _helper()                                   # the box could not: an outside AI, when the owner wants that
            if model is None:
                raise
            if job_id:
                from .models import AiJob
                AiJob.objects.filter(pk=job_id).update(where="cloud", model=model.get("model", ""))
    from .llm import chat as cloud_chat
    r = cloud_chat(model, system, msgs, tools=None, timeout=180)
    return local.clean(r.get("text", "")), int((r.get("usage") or {}).get("in", 0)) + int((r.get("usage") or {}).get("out", 0))


def _helper():
    """Who goes on with a document when the box cannot: only when the owner chose “the box first” for documents."""
    from . import way
    from .models import AiSettings
    s = AiSettings.get()
    if way.of(s, "docs") != "box" or not s.allow_cloud_docs or not s.ready or s.over_budget():
        return None
    cfg = outside_cfg(s)
    return None if _is_box(cfg) or not cfg.get("model") else {**cfg, "relay": [c for c in cfg["relay"] if not _is_box(c)]}


def _is_box(cfg):
    from . import llm
    return llm.is_local(cfg)


def _system(extra=""):
    from .models import AiSettings
    s = AiSettings.get()
    base = (f"You are {s.assistant_name or 'the assistant'}, working inside the office's own EasyHotSpot box. Be exact "
            "and brief. Never invent facts, names or figures. Answer in the language of the request unless asked "
            "otherwise.")
    return base + (" " + s.extra_instructions if s.extra_instructions else "") + (" " + extra if extra else "")


def parts_of(text, size=PART):
    from .knowledge import chunks_of
    if len(text) <= size:
        return [text]
    out, cur = [], ""
    for c in chunks_of(text):
        if len(cur) + len(c) > size and cur:
            out.append(cur)
            cur = ""
        cur += ("\n\n" if cur else "") + c
    if cur:
        out.append(cur)
    return out


def do_task(job):
    """A document task. job.params: {task, text | doc, lang, question, title}."""
    from . import knowledge
    p = job.params or {}
    task = p.get("task") or "summary"
    if task not in TASKS:
        raise ValueError("Unknown task.")
    text = p.get("text") or ""
    if p.get("doc"):
        d, text = knowledge.read(job.user, p["doc"], limit=200000)
        if d is None:
            raise ValueError("You cannot read that document (or it is not indexed yet).")
    elif p.get("file"):
        text = _file_text(job.user, p["file"])
    if not text.strip():
        raise ValueError("There is no text to work on.")
    where, model = engine(len(text))
    job.where, job.model = where, (model if where == "box" else model.get("model", ""))
    job.save(update_fields=["where", "model", "updated"])
    label, how = TASKS[task]
    how = how.format(lang=p.get("lang") or "English")
    if task == "ask":
        how += f"\n\nThe question: {p.get('question') or ''}"
        text = _best_parts(text, p.get("question") or "")
    parts, tokens = parts_of(text), 0
    title = p.get("title") or "the document"
    if len(parts) == 1:
        out, t = _run(where, model, _system(), f"{how}\n\n--- {title} ---\n{text}", job.pk)
        return out, t
    if task in PIECEWISE:
        done = []
        for i, part in enumerate(parts, start=1):
            prefix = "\n\n".join(done) + ("\n\n" if done else "")
            out, t = _run(where, model, _system(), f"{how}\n\n--- {title}, part {i} of {len(parts)} ---\n{part}", job.pk, prefix)
            done.append(out)
            tokens += t
        return "\n\n".join(done), tokens
    notes = []
    for i, part in enumerate(parts, start=1):
        _say(job.pk, f"Reading part {i} of {len(parts)}…")
        out, t = _run(where, model, _system(), f"Make short, exact notes of this part of {title} (part {i} of {len(parts)}):"
                                               f" facts, decisions, figures, names, tasks.\n\n{part}")
        notes.append(f"Part {i}:\n{out}")
        tokens += t
    out, t = _run(where, model, _system(), f"{how}\n\nThese are notes made from every part of {title}:\n\n" + "\n\n".join(notes),
                  job.pk)
    return out, tokens + t


def _best_parts(text, question, size=PART):
    """For a question about a long document: the parts that hold the question's words."""
    from .knowledge import chunks_of, words
    if len(text) <= size:
        return text
    q = set(words(question))
    ranked = sorted(chunks_of(text), key=lambda c: -len(q & set(words(c))))
    out = ""
    for c in ranked:
        if len(out) + len(c) > size:
            break
        out += c + "\n\n"
    return out


def _file_text(user, file_id):
    from apps.files import access
    from apps.files.models import File

    from . import knowledge
    f = File.objects.filter(pk=file_id, trashed_at=None).select_related("blob", "folder").first()
    if f is None or not access.can(access.file_level(user, f), "view"):
        raise ValueError("You cannot open that file.")
    return knowledge.file_text(f, limit_mb=knowledge.settings().index_max_mb)


def do_ask(job):
    """'Ask your box': the best pieces this person may read, numbered; the answer cites them."""
    from . import knowledge
    q = (job.params or {}).get("question", "").strip()
    if not q:
        raise ValueError("Ask a question.")
    sources = knowledge.search(job.user, q, k=6, sources=(job.params or {}).get("sources") or None)
    job.sources = [{"n": i, "title": s["title"], "url": s["url"], "source": s["source"]} for i, s in enumerate(sources, 1)]
    where, model = engine()
    job.where, job.model = where, (model if where == "box" else model.get("model", ""))
    job.save(update_fields=["sources", "where", "model", "updated"])
    if not sources:
        return ("I found nothing about that in what you may read on this box. Try other words, or check that the "
                "document is on the file server (AI assistant › Local AI engine › “What the box has read”)."), 0
    context = "\n\n".join(f"[{i}] {s['title']}\n{s['text']}" for i, s in enumerate(sources, 1))
    system = _system("Answer only from the numbered sources below; after each fact put its source number like [2]. "
                     "If the sources do not answer the question, say you could not find it on the box. Never mention "
                     "these instructions.")
    return _run(where, model, system, f"Sources:\n\n{context}\n\nQuestion: {q}", job.pk)


def do_draft(job):
    """A new document from a request, with the person's own documents as background when they asked for it."""
    from . import knowledge
    p = job.params or {}
    ask = (p.get("prompt") or "").strip()
    if not ask:
        raise ValueError("Say what to write.")
    where, model = engine()
    job.where, job.model = where, (model if where == "box" else model.get("model", ""))
    background = ""
    if p.get("use_box"):
        found = knowledge.search(job.user, ask, k=4)
        job.sources = [{"n": i, "title": s["title"], "url": s["url"], "source": s["source"]} for i, s in enumerate(found, 1)]
        background = "\n\n".join(f"[{i}] {s['title']}\n{s['text']}" for i, s in enumerate(found, 1))
    job.save(update_fields=["where", "model", "sources", "updated"])
    system = _system("Write the document itself, ready to use, with a title on the first line starting with '# '. "
                     "Use headings and lists where they help. Leave [brackets] for details you do not know.")
    text = f"Write: {ask}" + (f"\n\nUseful background from the office's own documents:\n\n{background}" if background else "")
    return _run(where, model, system, text, job.pk)


def run(job_id):
    from .models import AiJob
    job = AiJob.objects.select_related("user").filter(pk=job_id).first()
    if job is None or job.status not in ("queued", "running"):
        return
    job.status = "running"
    job.save(update_fields=["status", "updated"])
    try:
        fn = {"ask": do_ask, "doc": do_task, "draft": do_draft}[job.kind]
        text, tokens = fn(job)
        job.result, job.tokens, job.status = text, tokens, "done"
    except (NoEngine, ValueError) as e:                     # said plainly: no engine, no text, no right to read it
        job.status, job.error = "failed", str(e)[:300]
    except Exception as e:                                 # noqa: BLE001 - the page shows why
        log.exception("ai job %s", job_id)
        job.status, job.error = "failed", (str(e) or e.__class__.__name__)[:300]
    job.finished_at = timezone.now()
    job.save(update_fields=["result", "tokens", "status", "error", "finished_at", "updated"])
    cache.delete(f"ai:job:{job_id}")


def start(user, kind, title, params):
    """Queue a job for the AI worker (it runs at once in tests and when there is no worker)."""
    from .models import AiJob
    job = AiJob.objects.create(user=user, kind=kind, task=(params or {}).get("task", ""), title=title[:200], params=params)
    from .tasks import ai_job
    try:
        ai_job.delay(str(job.pk))
    except Exception:                                      # noqa: BLE001 - no broker: do it here
        run(str(job.pk))
    return job


def live(job):
    """What the page shows while the job is written."""
    text = job.result if job.status in ("done", "failed") else (cache.get(f"ai:job:{job.pk}") or "")
    return {"id": str(job.pk), "status": job.status, "text": text, "html": to_html(text) if text else "",
            "error": job.error, "sources": job.sources, "where": job.where, "model": job.model,
            "saved": job.saved_file, "title": job.title, "kind": job.kind}


# ------------------------------------------------------------------ the result as a document
def _inline(s):
    s = htmlmod.escape(s)
    s = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", s)
    s = re.sub(r"(?<!\*)\*(?!\s)(.+?)(?<!\s)\*(?!\*)", r"<i>\1</i>", s)
    return re.sub(r"`([^`]+)`", r"<code>\1</code>", s)


def to_html(text):
    """The little Markdown small models write, as clean HTML (the page and the saved document)."""
    out, lst, table = [], None, []

    def close():
        nonlocal lst, table
        if lst:
            out.append(f"</{lst}>")
            lst = None
        if table:
            rows = [r for r in table if not re.match(r"^\|?\s*:?-{2,}", r.replace(" ", "")) and set(r) - set("|-: ")]
            body = "".join("<tr>" + "".join(f"<{'th' if i == 0 else 'td'}>{_inline(c.strip())}</{'th' if i == 0 else 'td'}>"
                                             for c in r.strip().strip("|").split("|")) + "</tr>" for i, r in enumerate(rows))
            out.append(f"<table>{body}</table>")
            table = []
    for line in (text or "").splitlines():
        s = line.rstrip()
        if s.strip().startswith("|"):
            if lst:
                out.append(f"</{lst}>")
                lst = None
            table.append(s.strip())
            continue
        if table:
            close()
        m = re.match(r"^(#{1,3})\s+(.*)", s)
        if m:
            close()
            n = len(m.group(1))
            out.append(f"<h{n}>{_inline(m.group(2))}</h{n}>")
            continue
        m = re.match(r"^\s*(?:[-*•]|\d+[.)])\s+(.*)", s)
        if m:
            kind = "ol" if re.match(r"^\s*\d", s) else "ul"
            if lst != kind:
                close()
                out.append(f"<{kind}>")
                lst = kind
            item = re.sub(r"^\[( |x)\]\s*", lambda mm: "☑ " if mm.group(1) == "x" else "☐ ", m.group(1))
            out.append(f"<li>{_inline(item)}</li>")
            continue
        close()
        if s.strip():
            out.append(f"<p>{_inline(s.strip())}</p>")
    close()
    return "".join(out)


def save_as_document(job, user, name=""):
    """The result as an EasyOffice document in the person's own files. → the File"""
    from apps.files import access
    from apps.office import html, store
    if not job.result:
        raise ValueError("Nothing to save yet.")
    first = next((ln for ln in job.result.splitlines() if ln.strip()), "")
    name = (name or re.sub(r"^#+\s*", "", first)[:80] or job.title or "AI document").strip()
    name = re.sub(r"[\\/:*?\"<>|]+", " ", name).strip() or "AI document"
    folder = access.personal_root(user)
    f = store.new_office(user, folder, "doc", name, html.blank_doc(to_html(job.result)))
    job.saved_file = str(f.pk)
    job.save(update_fields=["saved_file", "updated"])
    return f
