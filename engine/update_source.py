"""Where this box's updates come from — fixed in the code, never on a page.

Every box follows REPO / BRANCH below, and nothing on the web pages can change it. Only the developer does:

* for every box: change REPO / BRANCH here and push. The boxes install that commit like any other update and follow
  the new place from their next check on (leave the old branch on a commit that carries the change until the boxes
  have moved);
* for one box (a developer's test box): EHS_UPDATE_REPO, EHS_UPDATE_BRANCH and EHS_UPDATE_TOKEN (private repository)
  in /etc/easyhotspot/ehs.env — a file only root can write — then restart the services
  (``sudo systemctl restart ehs-agent ehs-web ehs-worker ehs-beat``). The box then shows a "developer source" card on
  System › Updates; without these lines it shows nothing about where updates come from.

The web app only *asks* the root agent to download and install. The agent compares the repository with this same
source (and the root updater does again), so a page — or anything that took over the web app — cannot point the box
anywhere else.

Standard library only: the root agent and the root updater import it too.
"""
import os
import re

REPO = "bfoon/EasyHotSpot_Network"
BRANCH = "master"

_REPO_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
_BRANCH_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_./-]{0,79}$")
HIDDEN = "the official update source"


def source(environ=None):
    """{"repo", "branch", "token", "developer"} — developer is True only when ehs.env names another place."""
    env = os.environ if environ is None else environ
    repo = str(env.get("EHS_UPDATE_REPO") or "").strip().strip("/")
    branch = str(env.get("EHS_UPDATE_BRANCH") or "").strip()
    repo_ok = bool(repo) and bool(_REPO_RE.match(repo)) and ".." not in repo
    branch_ok = bool(branch) and bool(_BRANCH_RE.match(branch)) and ".." not in branch
    out_repo = repo if repo_ok else REPO
    out_branch = branch if branch_ok else BRANCH
    return {"repo": out_repo, "branch": out_branch, "token": str(env.get("EHS_UPDATE_TOKEN") or "").strip(),
            "developer": not same_repo(out_repo, REPO) or out_branch != BRANCH}


def same_repo(a, b):
    """GitHub names are not case sensitive: bfoon/EasyHotSpot_Network == bfoon/easyhotspot_network."""
    return str(a or "").strip().strip("/").lower() == str(b or "").strip().strip("/").lower()


def redact(text, src=None):
    """Text shown on the box's pages (updater logs, errors) without the source's name — unless a developer set one."""
    src = src or source()
    text = str(text or "")
    if src["developer"] or not text:
        return text
    for name, repl in ((src["repo"], HIDDEN), (src["repo"].replace("/", "-"), "update")):   # owner/name, archive folder
        text = re.sub(re.escape(name), repl, text, flags=re.I)
    return text
