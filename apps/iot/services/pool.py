"""Slow work (pictures, Telegram, cameras, other devices) runs beside the listener, never in its way.
Tests (and `SYNC = True`) run it at once, in order."""
import concurrent.futures
import logging

from django.db import close_old_connections

log = logging.getLogger("ehs.iot")
SYNC = False
_pool = None


def submit(fn, *a, **kw):
    global _pool
    if SYNC:
        return _run(fn, *a, **kw)
    if _pool is None:
        _pool = concurrent.futures.ThreadPoolExecutor(max_workers=6, thread_name_prefix="iot")
    return _pool.submit(_run, fn, *a, **kw)


def _run(fn, *a, **kw):
    try:
        return fn(*a, **kw)
    except Exception:
        log.exception("iot job %s", getattr(fn, "__name__", fn))
    finally:
        if not SYNC:
            close_old_connections()
