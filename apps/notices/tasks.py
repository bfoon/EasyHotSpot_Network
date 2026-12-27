from celery import shared_task
from django.utils import timezone


@shared_task(ignore_result=True, soft_time_limit=600, time_limit=660)
def send_due():
    from .services import rules
    n = rules.send_due()
    if timezone.now().hour == 4 and timezone.now().minute < 2:
        rules.tidy()
    return n
