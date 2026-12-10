from rest_framework.permissions import BasePermission

from .models import LAB_USERNAME


class Authenticated(BasePermission):
    """The project-wide API default: signed in, and the lab engine's own account only reaches /api/v1/lab/."""

    def has_permission(self, request, view):
        u = request.user
        if not (u and u.is_authenticated):
            return False
        if u.username == LAB_USERNAME:
            return request.path.startswith("/api/v1/lab/")
        from apps.core.models import role_of
        if role_of(u) == "files":        # file-server-only people: the phone app may ask who they are, nothing else
            return request.path == "/api/v1/m/me"
        return True


class LabEngine(BasePermission):
    """The lab engine (its token) or an administrator."""

    def has_permission(self, request, view):
        from .models import LabSettings
        u = request.user
        if not (u and u.is_authenticated):
            return False
        if not LabSettings.get().enabled:
            return False
        if u.username == LAB_USERNAME or u.is_superuser:
            return True
        from apps.core.models import role_of
        return role_of(u) in ("admin", "superadmin")
