from celery import shared_task


@shared_task
def housekeeping():
    from .services.pipeline import agent, expire_unreleased
    n = expire_unreleased()
    try:
        agent("print_gc", days=7)
    except Exception:
        pass
    # uploaded files are only needed until CUPS has spooled them
    import time
    from .public import UPLOAD_DIR
    removed = 0
    if UPLOAD_DIR.exists():
        for f in UPLOAD_DIR.iterdir():
            try:
                if f.is_file() and f.stat().st_mtime < time.time() - 2 * 86400:
                    f.unlink()
                    removed += 1
            except OSError:
                pass
    return {"expired": n, "uploads_removed": removed}


@shared_task
def printer_health():
    from .services.printers import health_alerts, sync_state
    res = sync_state()
    res["alerts"] = health_alerts()
    return res


@shared_task
def monthly_statements():
    from .services.statements import close_month
    return close_month()
