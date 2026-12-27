"""Code › Connect & editors: reach the box's Git from anywhere (the office, or home through the box's own tunnel), with
an SSH key or a password, from any editor."""
from django.contrib import messages
from django.http import Http404, HttpResponse, HttpResponseForbidden
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import path, re_path
from django.views import View

from apps.core.models import audit, role_of
from apps.core.modules import is_enabled

from .githttp import READ_ROLES, WRITE_ROLES
from .models import ForgeSettings, Repo, SshKey
from .services import getit, sshgit, trust

ADMIN = ("superadmin", "admin")


def _tunnel_devices(user):
    from apps.link.models import LinkDevice
    return list(LinkDevice.objects.filter(user=user, revoked=False, platform="computer").order_by("-created"))


class ConnectView(View):
    def dispatch(self, request, *a, **kw):
        if role_of(request.user) not in READ_ROLES:
            return HttpResponseForbidden("Your account cannot open this page.")
        return super().dispatch(request, *a, **kw)

    def get(self, request):
        role = role_of(request.user)
        s = ForgeSettings.get()
        repos = list(Repo.objects.order_by("-last_push", "name"))
        cur = next((r for r in repos if r.name == request.GET.get("repo")), repos[0] if repos else None)
        st = sshgit.status(refresh=bool(request.GET.get("refresh")))
        port = s.ssh_public_port or (st.get("ports") or [22])[0]
        name = cur.name if cur else "name"
        addrs = sshgit.addresses(request)
        for a in addrs:
            a["ssh"] = sshgit.ssh_url(name, a["host"], s.ssh_user, port) if s.ssh_enabled else ""
            a["https"] = f"{request.scheme}://{a['host']}/git/{name}.git"
        mine = list(SshKey.objects.filter(user=request.user))
        # the address this computer reaches the box at right now: the tunnel's works only for one that has joined it
        best = addrs[0] if addrs else {"host": request.get_host()}
        use_ssh = s.ssh_enabled and bool(mine)
        clone = sshgit.ssh_url(name, best["host"], s.ssh_user, port) if use_ssh else \
            f"{request.scheme}://{best['host']}/git/{name}.git"
        link_on = is_enabled("link")
        devices = _tunnel_devices(request.user) if link_on else []
        trusted = [c for a in addrs for c in trust.commands(a["host"]) if a["kind"] in ("here", "tunnel") and (a["kind"] == "here" or devices)] \
            if request.is_secure() else []
        fresh = None
        if link_on and request.GET.get("paired"):
            fresh = next((d for d in devices if str(d.pk) == request.GET["paired"]), None)
        tunnel_host = next((a["host"] for a in addrs if a["kind"] == "tunnel"), "")
        return render(request, "forge/connect.html", {
            "s": s, "st": st, "port": port, "repos": repos, "cur": cur, "addrs": addrs, "clone": clone, "use_ssh": use_ssh,
            "editors": sshgit.open_in(clone), "mine": mine, "is_admin": role in ADMIN, "can_write": role in WRITE_ROLES,
            "deploy": list(SshKey.objects.filter(repo__isnull=False).select_related("repo")) if role in WRITE_ROLES else [],
            "link_on": link_on, "devices": devices, "fresh": fresh, "tunnel_host": tunnel_host,
            "alias_host": tunnel_host if tunnel_host and devices else best["host"], "trust": trusted, "me": request.user.get_username()})

    def post(self, request):
        act = request.POST.get("action", "")
        role = role_of(request.user)
        try:
            msg, extra = self._do(request, act, role)
        except sshgit.KeyError_ as e:
            messages.error(request, str(e))
            return redirect(request.path + "#keys")
        except PermissionError as e:
            return HttpResponseForbidden(str(e))
        except Exception as e:                             # noqa: BLE001 - agent or tunnel failures: say so
            messages.error(request, f"That did not work: {e}")
            return redirect(request.path)
        if msg:
            audit(request, f"forge.connect.{act}", None, result=msg[:200])
            messages.success(request, msg)
        return redirect(request.path + (extra or ""))

    def _do(self, request, act, role):
        if act == "add_key":
            k = sshgit.add(request.user, request.POST.get("key", ""), request.POST.get("name", ""))
            return f"Key {k.name} added ({k.fingerprint}).", "#keys"
        if act == "del_key":
            k = get_object_or_404(SshKey, pk=request.POST.get("id"))
            if k.user_id != request.user.pk and not (role in ADMIN or (k.repo_id and role in WRITE_ROLES)):
                raise PermissionError("That is not your key.")
            sshgit.remove(k)
            return f"Key {k.name} removed.", "#keys"
        if act == "add_deploy":
            if role not in WRITE_ROLES:
                raise PermissionError("Only developers and admins add deploy keys.")
            repo = get_object_or_404(Repo, pk=request.POST.get("repo"))
            k = sshgit.add(None, request.POST.get("key", ""), request.POST.get("name", ""), repo=repo,
                           write=bool(request.POST.get("write")))
            return f"Deploy key {k.name} added to {repo.name}{' (may push)' if k.write else ''}.", "#deploy"
        if act in ("ssh_on", "ssh_off", "ssh_port"):
            if role not in ADMIN:
                raise PermissionError("Only an admin turns Git over SSH on or off.")
            if act == "ssh_port":
                s = ForgeSettings.get()
                v = (request.POST.get("port") or "").strip()
                s.ssh_public_port = int(v) if v.isdigit() and 0 < int(v) < 65536 else None
                s.save(update_fields=["ssh_public_port", "updated"])
                return "Saved.", "#ssh"
            st = sshgit.enable(act == "ssh_on")
            if act == "ssh_off":
                return "Git over SSH is off; HTTPS keeps working.", "#ssh"
            return (f"Git over SSH is on: git clone {st.get('user', 'git')}@<box>:name.git"
                    + (f" — but sshd shuts it out: {st['blocked']}" if st.get("blocked") else "")), "#ssh"
        if act == "pair":
            if not is_enabled("link"):
                raise PermissionError("The tunnel is off on this box (System › Modules › Phone app & secure tunnel).")
            from apps.link.services import tunnel
            if len(_tunnel_devices(request.user)) >= 5:
                raise ValueError("You have 5 computers connected already — disconnect one first.")
            label = (request.POST.get("name") or "").strip()[:50] or "Computer"
            d = tunnel.pair(f"{label} · {request.user.get_username()}", request.user, role="viewer")
            type(d).objects.filter(pk=d.pk).update(platform="computer")
            return f"{label} can join the box's tunnel: download its file below (15 minutes).", f"?paired={d.pk}#tunnel"
        if act == "unpair":
            from apps.link.models import LinkDevice
            from apps.link.services import tunnel
            d = get_object_or_404(LinkDevice, pk=request.POST.get("id"), platform="computer")
            if d.user_id != request.user.pk and role not in ADMIN:
                raise PermissionError("That is not your computer.")
            tunnel.revoke(d)
            return f"{d.name} is disconnected from the tunnel.", "#tunnel"
        raise ValueError("Unknown action.")


def tunnel_conf(request, pk):
    """The WireGuard file of a computer just connected (its owner only, while the pairing window is open)."""
    if role_of(request.user) not in READ_ROLES or not is_enabled("link"):
        raise Http404()
    from apps.link.models import LinkDevice
    from apps.link.services import tunnel
    d = get_object_or_404(LinkDevice, pk=pk, user=request.user, revoked=False, platform="computer")
    sec = tunnel.secret(d)
    if sec is None:
        raise Http404("This file can only be downloaded in the 15 minutes after connecting — connect again.")
    conf = tunnel.wireguard_conf(d, sec)
    name = "".join(ch for ch in d.name.split(" · ")[0] if (ch.isascii() and ch.isalnum()) or ch in "-_")[:11] or "box"
    r = HttpResponse(conf, content_type="application/octet-stream")
    r["Content-Disposition"] = f'attachment; filename="ehs-{name}.conf"'
    r["Cache-Control"] = "no-store"
    return r


def get_it(request, name, kind):
    """The file that clones a repository and builds it, for the address this page is opened at."""
    if role_of(request.user) not in READ_ROLES:
        raise Http404()
    repo = get_object_or_404(Repo, name=name)
    s = ForgeSettings.get()
    host, port = trust.here(request)
    if s.ssh_enabled and SshKey.objects.filter(user=request.user).exists():
        url, known = sshgit.ssh_url(repo.name, host, s.ssh_user, s.ssh_public_port or (sshgit.status().get("ports") or [22])[0]), []
    else:
        url, known = request.build_absolute_uri(f"/git/{repo.name}.git"), trust.settings(host, port) if request.is_secure() else []
    try:
        r = HttpResponse(getit.script(kind, repo.name, url, known), content_type="application/octet-stream")
    except ValueError as e:
        raise Http404(str(e)) from None
    r["Content-Disposition"] = f'attachment; filename="get-{repo.name}.{kind}"'
    r["Cache-Control"] = "no-store"
    return r


urlpatterns = [re_path(r"^connect/get-(?P<name>[A-Za-z0-9][A-Za-z0-9._-]*)\.(?P<kind>cmd|sh)$", get_it), path("connect/", ConnectView.as_view()), path("connect/tunnel/<uuid:pk>.conf", tunnel_conf)]
