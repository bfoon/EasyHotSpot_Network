"""May this engine be kept from starting? Only while the vehicle surely stands: nobody loses the power on the road."""
from django.utils import timezone


def may_stop(v):
    """→ "" or why not"""
    now = timezone.now()
    if not v.stop_cmd or not v.go_cmd:
        return "Write down both commands of this tracker first: the one to stop and the one to release."
    if v.at is None or (now - v.at).total_seconds() > 180:
        return "Its last place is older than three minutes. Nobody knows whether it stands."
    if v.kmh >= 3 or v.moved and (now - v.moved).total_seconds() < 120:
        return "It drives, or drove less than two minutes ago. An engine is never stopped on the road."
    return ""
