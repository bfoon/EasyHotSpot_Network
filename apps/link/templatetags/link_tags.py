from django import template

register = template.Library()


@register.simple_tag
def phone_app():
    """{'version': …} when the Android app can be downloaded from this box, else None."""
    try:
        from apps.core.modules import is_enabled
        if not is_enabled("link"):
            return None
        from apps.link.services import apk
        return apk.info() if apk.path() else None
    except Exception:
        return None
