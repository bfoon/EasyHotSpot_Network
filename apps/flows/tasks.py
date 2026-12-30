from celery import shared_task


@shared_task
def draw(flow_id, wish):
    from .mind import make
    make(flow_id, wish)


@shared_task
def look(step_id):
    from .mind import look as go
    go(step_id)


@shared_task
def tick():
    from .engine import tick as go
    return go()


@shared_task
def keep(case_id, node_id):
    """The record of a request as a PDF in Files."""
    from apps.files import access
    from apps.files.models import Folder
    from apps.files.services import ops
    from apps.office import store

    from . import engine, paper
    from .models import Case
    case = Case.objects.select_related("flow", "flow__owner", "version").get(pk=case_id)
    owner, c = case.flow.owner, next(n["cfg"] for n in case.version.graph["nodes"] if n["id"] == node_id)
    if owner is None:
        return None
    d = Folder.objects.filter(pk=c["folder"], trashed_at=None).first() if c["folder"] else None
    if d is None or not access.can(access.folder_level(owner, d), "edit"):
        root = access.personal_root(owner)
        top = Folder.objects.filter(parent=root, name="Workflows", trashed_at=None).first() or ops.make_folder(root, "Workflows", owner, unique=False)
        name = ops.clean_name(case.flow.title)[:80] or "Requests"
        d = Folder.objects.filter(parent=top, name=name, trashed_at=None).first() or ops.make_folder(top, name, owner, unique=False)
    f = store.create(owner, d, f"{case.number:04d} {case.title}"[:120] + ".pdf", paper.record(case), "application/pdf", via="flows")
    with engine._locked(case.pk, open_=False) as cc:
        cc.docs = cc.docs + [{"id": str(f.pk), "name": f.name, "by": "", "at": f.created.isoformat(), "what": "The record"}]
        cc.save(update_fields=["docs", "updated"])
    return str(f.pk)
