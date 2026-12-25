from celery import shared_task


@shared_task
def cleanup_tick():
    """Every 15 minutes: System › Clean-up's safe clean-ups, once a day and when the disk runs low."""
    from .cleanup import tick
    return tick()


@shared_task
def terminal_rules():
    """Every minute: the terminal's rules that are due (`every 10m …`, apps/core/ehs_rules.py)."""
    from .ehs_rules import tick
    return tick()
