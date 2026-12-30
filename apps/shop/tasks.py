from celery import shared_task


@shared_task
def evening():
    """Once, in the evening: what to buy, while there is time to call the supplier."""
    from apps.files import parts
    from apps.monitoring.services import notify

    from .models import ShopSettings
    from .stock import shelf
    if not parts.on("shop") or not ShopSettings.get().evening:
        return 0
    rows = [r for r in shelf() if r["due"]]
    if rows:
        rows.sort(key=lambda r: (r["state"] != "out", r["left"] if r["left"] is not None else 99))
        notify("info", "shop", f"{len(rows)} {'product' if len(rows) == 1 else 'products'} to order for the shop",
               ", ".join(r["p"].name + (" (sold out)" if r["state"] == "out" else "") for r in rows[:12]) + (f" and {len(rows) - 12} more" if len(rows) > 12 else "")
               + ". The list is ready on Shop & stock.", dedupe_minutes=600)
    return len(rows)
