"""One file that brings a repository to a person's computer and builds it there (Code › Connect & editors): it makes git
trust this box, clones (or updates), makes the project's environment, installs what it needs, builds, and offers to
start it. get-<name>.cmd for Windows, get-<name>.sh for macOS and Linux. No password is in it: git asks for that."""
import re
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent / "setup"
NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,99}$")
URL = re.compile(r"^(https?://|ssh://|[A-Za-z0-9_-]+@)[A-Za-z0-9@:/._\[\]-]+$")
SAFE = re.compile(r"^[A-Za-z0-9:/._+=-]+$")


def script(kind, name, url, settings=()):
    """→ the bytes of the file. settings: [(git setting, value)] that make git trust the box."""
    if kind not in ("cmd", "sh") or not NAME.match(name) or not URL.match(url) or not all(SAFE.match(k) and SAFE.match(v) for k, v in settings):
        raise ValueError("bad repository or address")
    text = (HERE / f"get.{kind}").read_text(encoding="ascii")
    text = text.replace("@@TRUST_PS@@", ", ".join(f"@('{k}', '{v}')" for k, v in settings) if len(settings) != 1 else f",@('{settings[0][0]}', '{settings[0][1]}')")
    text = text.replace("@@TRUST_SH@@", "\n".join(f"git config --global '{k}' '{v}'" for k, v in settings))
    text = text.replace("@@NAME@@", name).replace("@@URL@@", url)
    return (text.replace("\n", "\r\n") if kind == "cmd" else text).encode("ascii")
