"""A project on GitHub (or any Git host) as a repository of the box, linked both ways when asked (git.link_pull /
link_push): its changes come in every 15 minutes, work done here goes out when someone says so — or by itself."""
from django.utils import timezone
from django.utils.text import slugify

from apps.devices.models import encrypt

from . import boxconfig
from . import git as G


def free_name(want):
    from ..models import Repo
    base = slugify(want)[:56] or "project"
    name = base
    for i in range(2, 100):
        if not Repo.objects.filter(name=name).exists() and name != boxconfig.NAME:
            return name
        name = f"{base}-{i}"
    raise G.GitError("No free name for the repository.")


def import_into(r, text, secret="", link=False, push_auto=False):
    """A project from GitHub (or any Git host) into the box's repo r. link: stay linked — its changes come in every
    15 minutes, and mine go out when I say (or by themselves). Without: a copy, once."""
    try:
        url, asked = G.remote_url(text)
    except G.GitError:
        if link:
            raise
        url, asked = text.strip(), ""                   # ssh:// git:// for a one-off copy, as before
    secret = (secret or "").strip()
    if link:
        r.mirror_url, r.mirror_mode, r.link_push_auto = url, "link", push_auto and bool(secret)
        if secret:
            r.mirror_secret_enc = encrypt(secret)
        head = G.remote_heads(url, secret)
        G.link_pull(r, url, secret)
        r.link_state, r.mirrored = G.link_state(r), timezone.now()
    else:
        head = {"head": "", "heads": {}}
        G.mirror(r, url, "pull", secret)
    heads = G.refs(r)["heads"]
    want = G.pick_branch(asked, heads, head["head"])
    if want and want != r.default_branch:
        r.default_branch = want
        G.git(r, "symbolic-ref", "HEAD", f"refs/heads/{G.ref_ok(want)}")
    r.save()
    from django.db import transaction

    from ..tasks import look_for_leaks
    transaction.on_commit(lambda: look_for_leaks.delay(str(r.pk)))      # passwords in the code? (services/leaks.py)
    return r


def adopt(text, secret="", name="", description="", link=True, push_auto=False):
    """A new repository of the box from a pasted address. Nothing stays behind when it fails."""
    from ..models import Repo
    url, _asked = G.remote_url(text)
    r = Repo(name=free_name(name or url.rstrip("/").removesuffix(".git").rsplit("/", 1)[-1]),
             description=(description or f"From {url.removesuffix('.git')}")[:200])
    G.init(r)
    r.save()
    try:
        import_into(r, text, secret, link=link, push_auto=push_auto)
    except G.GitError:
        G.delete(r)
        r.delete()
        raise
    return r
