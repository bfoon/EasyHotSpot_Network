def delayed_apply():
    """Re-apply firewall/walled garden after TapTap changed bindings (runs in the worker, 5 s later)."""
    from apps.taptap.tasks import apply_after_taptap
    apply_after_taptap.apply_async(countdown=5)
