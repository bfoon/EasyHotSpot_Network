"""
The live pulse: a tiny "what changed" signal that makes open pages update within seconds.

Every save or delete of a model marks two topics as changed: its app ("iot") and the model ("iot.punch").
A mark is just a new value under ``ehs:pulse:<topic>`` in the shared cache (Redis on a box), written after
the transaction commits, so the web workers, Celery, the Sense service and the print daemon all feed the
same pulse. Open pages ask ``/account/live/pulse/?t=iot,cctv`` every few seconds; the answer is a handful
of numbers, and a page refetches its data only when one of its topics moved.

Writes that send no signals are covered too: ``queryset.update()``, ``bulk_create()`` and ``bulk_update()``
mark their model's topics as well (``install()`` wraps them), so a Sense reading or an alarm stored with an
UPDATE reaches the page as fast as a save. Pages keep their own timers for what lives outside the database
(interface counters, CPU) and for raw SQL: the pulse only makes things faster, it is never required.

Code that changes data without a save can mark a topic itself: ``pulse.bump("network")``.
"""
import threading
import time

from django.core.cache import cache
from django.db import transaction

PREFIX = "ehs:pulse:"
MAX_TOPICS = 40
# models whose writes nobody watches on a page (sessions, logins, caches, the pulse would only add noise)
SKIP_APPS = {"sessions", "admin", "contenttypes", "django_celery_beat", "django_celery_results"}
SKIP_MODELS = {"auth.permission"}

_local = threading.local()


def _stamp():
    return time.time_ns() // 1000          # µs: unique enough, and orders the marks


def _write(topics):
    if not topics:
        return
    try:
        now = _stamp()
        cache.set_many({PREFIX + t: now for t in topics}, timeout=None)
    except Exception:                       # the cache being down must never break a save
        pass


def _flush():
    topics = getattr(_local, "pending", None)
    _local.pending = None
    _write(topics)


def bump(*topics):
    """Mark topics as changed once the current transaction commits (at once outside a transaction)."""
    topics = {t for t in topics if t}
    if not topics:
        return
    try:
        conn = transaction.get_connection()
        in_tx = conn.in_atomic_block
    except Exception:
        in_tx = False
    if not in_tx:
        _write(topics)
        return
    pending = getattr(_local, "pending", None)
    queued = any(len(f) > 1 and f[1] is _flush for f in conn.run_on_commit)
    if pending is not None and queued:      # one write per transaction, however many rows it touched
        pending |= topics
        return
    _local.pending = set(topics)            # (a rolled-back savepoint drops its callback: start over)
    transaction.on_commit(_flush)


def topics_for(model):
    meta = model._meta
    app, name = meta.app_label, f"{meta.app_label}.{meta.model_name}"
    if app in SKIP_APPS or name in SKIP_MODELS:
        return ()
    return app, name


def versions(topics):
    """{topic: version} for the asked topics; a topic never marked is 0."""
    topics = [t for t in dict.fromkeys(topics) if t][:MAX_TOPICS]
    if not topics:
        return {}
    try:
        got = cache.get_many([PREFIX + t for t in topics])
    except Exception:
        got = {}
    return {t: got.get(PREFIX + t, 0) for t in topics}


def on_change(sender, **kwargs):
    if kwargs.get("raw"):                   # loading fixtures
        return
    bump(*topics_for(sender))


def on_m2m(sender, action=None, instance=None, **kwargs):
    if action in ("post_add", "post_remove", "post_clear") and instance is not None:
        bump(*topics_for(type(instance)))


_installed = False


def install():
    """Make queryset.update(), bulk_create() and bulk_update() mark their model's topics too."""
    global _installed
    if _installed:
        return
    _installed = True
    from django.db.models.query import QuerySet

    def wrap(name, changed):
        orig = getattr(QuerySet, name)

        def method(self, *args, **kwargs):
            result = orig(self, *args, **kwargs)
            try:
                if changed(result):
                    bump(*topics_for(self.model))
            except Exception:
                pass
            return result
        method.__name__, method.__doc__, method.__wrapped__ = orig.__name__, orig.__doc__, orig
        setattr(QuerySet, name, method)

    wrap("update", lambda n: bool(n))
    wrap("bulk_create", lambda objs: bool(objs))
    wrap("bulk_update", lambda n: bool(n))
