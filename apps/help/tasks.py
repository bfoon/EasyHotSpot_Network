from celery import shared_task


@shared_task
def check_manual():
    """After an update the manual on disk is new: record which tips changed, and have the PDF ready."""
    from . import changes, pdf
    from . import manual as man
    m = man.get(force=True)
    ch = changes.check(m)
    pdf.path(m)
    return {"tips": len(m.sections), "changed": bool(ch)}
