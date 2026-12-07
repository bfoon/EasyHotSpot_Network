from celery import shared_task


@shared_task
def scheduled_backup():
    from .services import create_backup
    return create_backup(kind="scheduled").filename
