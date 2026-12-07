from celery import shared_task


@shared_task
def tick():
    from .services.tunnel import tick as t
    return t()


@shared_task
def reach():
    from .services.tunnel import check_reach
    r = check_reach()
    return {"summary": r.get("summary"), "paths": len(r.get("paths", []))}
