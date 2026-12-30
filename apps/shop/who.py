"""Who works in the shop: managers do everything, cashiers sell. Administrators are managers."""


def _ids(xs):
    return {int(x) for x in xs or [] if str(x).isdigit()}


def _s():
    from .models import ShopSettings
    return ShopSettings.get()


def can_manage(u):
    from apps.files.access import is_admin
    return bool(u and u.is_authenticated and u.is_active and (u.is_superuser or is_admin(u) or u.pk in _ids(_s().managers)))


def can_sell(u):
    return bool(u and u.is_authenticated and u.is_active) and (can_manage(u) or u.pk in _ids(_s().cashiers))
