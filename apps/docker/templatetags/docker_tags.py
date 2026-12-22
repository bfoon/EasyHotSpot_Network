from django import template

register = template.Library()


@register.filter
def bits(value):
    """Bits per second, readable: 1.2 Mb/s."""
    try:
        n = float(value or 0)
    except (TypeError, ValueError):
        return "—"
    for unit in ("b/s", "kb/s", "Mb/s", "Gb/s"):
        if n < 1000 or unit == "Gb/s":
            return f"{n:.0f} {unit}" if unit == "b/s" else f"{n:.1f} {unit}"
        n /= 1000
