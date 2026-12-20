from decimal import Decimal, InvalidOperation

from django import template
from django.utils.html import format_html

register = template.Library()


@register.filter
def cash(v, cur=""):
    """1234.5 → 1,234.50 (with the currency, small, when it is given)."""
    try:
        n = Decimal(str(v if v not in (None, "") else 0))
    except (InvalidOperation, ValueError):
        return "—"
    text = f"{n:,.2f}"
    if n < 0:
        text = f"({-n:,.2f})"
    if cur:
        return format_html('<span class="biz-money">{} <small>{}</small></span>', text, cur)
    return text


@register.filter
def pick(d, k):
    try:
        return d.get(k, "") if hasattr(d, "get") else d[k]
    except (KeyError, IndexError, TypeError):
        return ""
