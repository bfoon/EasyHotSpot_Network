from celery import shared_task


@shared_task
def terminal_rules():
    """Every minute: the terminal's rules that are due (`every 10m …`, apps/core/ehs_rules.py)."""
    from .ehs_rules import tick
    return tick()
