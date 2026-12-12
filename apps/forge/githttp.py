"""Git over HTTP(S): `git clone http://box/git/<name>.git`.  The work is done by git's own `http-backend`; this view
signs people in (user + password, or an access token as the password), checks who may push, and after a push
starts the pipelines."""
import base64
import os
import subprocess

from django.contrib.auth import authenticate
from django.http import HttpResponse, StreamingHttpResponse
from django.urls import re_path
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt

from apps.core.models import role_of

from .models import AccessToken, Repo
from .services import git as G

WRITE_ROLES = ("superadmin", "admin", "dev")
READ_ROLES = WRITE_ROLES + ("viewer",)


def _who(request, repo):
    """(name, can_read, can_write)"""
    h = request.META.get("HTTP_AUTHORIZATION", "")
    if h.startswith("Basic "):
        try:
            user, _, pw = base64.b64decode(h[6:]).decode().partition(":")
        except ValueError:
            return None, repo.public, False
        if pw.startswith("ehsg_"):
            t = AccessToken.find(pw)
            if t and (t.repo_id in (None, repo.pk)):
                AccessToken.objects.filter(pk=t.pk).update(last_used=timezone.now())
                return f"token:{t.name}", True, t.write
            return None, repo.public, False
        u = authenticate(request, username=user, password=pw)
        if u is None:
            from rest_framework.authtoken.models import Token
            t = Token.objects.select_related("user").filter(key=pw).first()
            u = t.user if t and t.user.is_active and t.user.get_username() == user else None
        if u is not None and u.is_active:
            role = role_of(u)
            return u.get_username(), role in READ_ROLES, role in WRITE_ROLES
    return None, repo.public, False


def _ask():
    r = HttpResponse("Sign in.\n", status=401, content_type="text/plain")
    r["WWW-Authenticate"] = 'Basic realm="EasyHotSpot Git"'
    return r


@csrf_exempt
def backend(request, name, rest):
    from apps.core.modules import is_enabled
    repo = Repo.objects.filter(name=name).first()
    if not is_enabled("forge") or repo is None or not G.path(repo).exists():
        return HttpResponse("No such repository.\n", status=404, content_type="text/plain")
    push = request.GET.get("service") == "git-receive-pack" or rest.endswith("git-receive-pack")
    who, can_read, can_write = _who(request, repo)
    if (push and not can_write) or not can_read:
        return _ask() if who is None else HttpResponse("You may not do that here.\n", status=403, content_type="text/plain")
    before = G.refs(repo) if push and request.method == "POST" else None
    env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "GIT_PROJECT_ROOT": str(G.base()), "GIT_HTTP_EXPORT_ALL": "1",
           "PATH_INFO": f"/{name}.git/{rest}", "REQUEST_METHOD": request.method, "QUERY_STRING": request.META.get("QUERY_STRING", ""),
           "CONTENT_TYPE": request.META.get("CONTENT_TYPE", ""), "REMOTE_USER": who or "anonymous",
           "REMOTE_ADDR": request.META.get("REMOTE_ADDR", ""), "GIT_CONFIG_NOSYSTEM": "1", "HOME": str(G.base()),
           "GIT_HTTP_MAX_REQUEST_BUFFER": "200M"}
    for k in ("HTTP_CONTENT_ENCODING", "HTTP_GIT_PROTOCOL"):
        if request.META.get(k):
            env[k] = request.META[k]
    if request.META.get("CONTENT_LENGTH"):
        env["CONTENT_LENGTH"] = request.META["CONTENT_LENGTH"]
    try:
        p = subprocess.Popen(["git", "http-backend"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, env=env)
    except FileNotFoundError:
        return HttpResponse("git is not installed on the box.\n", status=500, content_type="text/plain")
    try:
        while True:
            chunk = request.read(1 << 16)
            if not chunk:
                break
            p.stdin.write(chunk)
        p.stdin.close()
    except (BrokenPipeError, OSError):
        pass
    status, headers = 200, {}
    while True:
        line = p.stdout.readline()
        if line in (b"\r\n", b"\n", b""):
            break
        k, _, v = line.decode(errors="replace").partition(":")
        if k.lower() == "status":
            status = int(v.strip().split()[0])
        else:
            headers[k.strip()] = v.strip()

    def body():
        try:
            for chunk in iter(lambda: p.stdout.read(1 << 16), b""):
                yield chunk
        finally:
            p.stdout.close()
            p.wait()
            if before is not None:
                try:
                    from .services import ci
                    ci.after_push(repo, before, G.refs(repo), who or "")
                except Exception:                              # noqa: BLE001 - the push itself succeeded
                    import logging
                    logging.getLogger("forge").exception("after push")
    resp = StreamingHttpResponse(body(), status=status)
    for k, v in headers.items():
        resp[k] = v
    return resp


urlpatterns = [re_path(r"^(?P<name>[a-z0-9][a-z0-9._-]{0,59})\.git/(?P<rest>.*)$", backend)]
