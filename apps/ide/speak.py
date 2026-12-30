"""What a model means, in the blocks of build.py. Some write their own kind of tool call, name an action a little
differently, or say what they will do and stop there."""
import re

from apps.ai import dialect

NAMES = {"read": "read read_file view view_file open open_file cat get_file file_read read_files", "search": "search grep find search_files search_text codebase_search file_search ripgrep",
         "write": "write write_file create create_file save save_file file_write write_to_file new_file", "delete": "delete delete_file remove remove_file rm",
         "edit": "edit edit_file replace str_replace replace_in_file apply_edit update_file search_replace multi_edit file_edit apply_diff", "move": "move move_file rename rename_file mv",
         "run": "run bash shell execute exec run_command execute_command terminal run_shell_command command", "serve": "serve start_server run_server"}
KIND = {n: k for k, v in NAMES.items() for n in v.split()}


def _first(a, *names):
    return next((str(a[n]) for n in names if a.get(n) not in (None, "")), "")


def _q(s):
    return re.sub(r'["\n<>]', "", s).strip()


def block(name, args):
    """One foreign call as a block of ours; "" when it is nothing we have."""
    a = args if isinstance(args, dict) else {}
    n = re.sub(r"^ehs[-_]", "", name.lower().replace("-", "_").replace("ehs_", "ehs-", 1)).strip("_")
    if n in ("str_replace_editor", "str_replace_based_edit_tool", "text_editor", "editor"):
        n = {"view": "read", "create": "write"}.get(str(a.get("command")), "edit")
    k = KIND.get(n)
    path = _q(_first(a, "path", "file_path", "filepath", "file", "filename", "target_file", "name")).removeprefix("/work/").removeprefix("./")
    if k is None or args is None:
        return ""
    if k in ("read", "delete"):
        return f'<ehs-{k} path="{path}"/>\n' if path else ""
    if k == "move":
        to = _q(_first(a, "to", "destination", "new_path", "target", "dest"))
        old = _q(_first(a, "from", "source", "old_path", "src")) or path
        return f'<ehs-move from="{old}" to="{to}"/>\n' if old and to else ""
    if k == "search":
        text = _first(a, "text", "query", "pattern", "search", "q", "body", "content", "regex")
        return f"<ehs-search>{text}</ehs-search>\n" if text else ""
    if k in ("run", "serve"):
        line = _first(a, "command", "cmd", "line", "text", "body", "content", "script", "code")
        port = re.sub(r"\D", "", _first(a, "port"))
        tool = re.sub(r"[^a-z0-9_-]", "", _first(a, "tool"))
        return f"<ehs-{k}{f' port={chr(34)}{port}{chr(34)}' if port else ''}{f' tool={chr(34)}{tool}{chr(34)}' if tool else ''}>{line}</ehs-{k}>\n" if line else ""
    if not path:
        return ""
    if k == "write":
        return f'<ehs-write path="{path}">\n{_first(a, "content", "contents", "text", "body", "file_text", "code", "data").rstrip(chr(10))}\n</ehs-write>\n'
    whole = _first(a, "body", "content", "text", "edit", "diff", "changes", "patch")
    rows = a.get("edits") if isinstance(a.get("edits"), list) else [a]
    pairs = []
    for r in rows:
        if isinstance(r, dict):
            find = _first(r, "find", "old_string", "old_str", "old_text", "old", "search", "original", "FIND")
            new = _first(r, "change", "new_string", "new_str", "new_text", "new", "replace", "replacement", "updated", "CHANGE")
            if find:
                pairs.append(f"<<<<<<< FIND\n{find}\n=======\n{new}\n>>>>>>> CHANGE\n")
    return f'<ehs-edit path="{path}">\n{"".join(pairs) or whole}\n</ehs-edit>\n' if pairs or whole else ""


def ours(text, build=None):
    """The answer with every action in our own blocks. → (text, was an action not understood)
    What stands inside a file that is being written stays as it is."""
    from .build import BLOCK, OPEN
    out, at, odd = [], 0, [False]

    def put(name, args):
        b = block(name, args)
        odd[0] = odd[0] or not b
        return b

    def words(s):
        s, cut = dialect.swap(s, put)
        odd[0] = odd[0] or cut
        return s
    for m in BLOCK.finditer(text):
        out += [words(text[at:m.start()]), m.group(0)]
        at = m.end()
    rest = text[at:]
    m = OPEN.search(rest)
    out += [words(rest[:m.start()]), rest[m.start():]] if m else [words(rest)]
    return "".join(out), odd[0]


def from_calls(calls):
    """Real tool calls, though none was offered."""
    return "".join(block(dialect.name_of(c.get("name")), c.get("args")) for c in calls or [])


# "I'll switch it to …", "Let me check …", and nothing after it
WILL = re.compile(r"\b(I['’]?ll|I will|I am going to|I['’]m going to|I['’]m (now )?\w+ing|I am (now )?\w+ing|let me(?! know)|let['’]s|going to|now I|next,? I|"
                  r"je vais|voy a|vou|ich werde|ich (ändere|prüfe|schaue)|vado a)\b", re.I)


SOON = re.compile(r"\b(I['’]?ll|I will|I am going to|I['’]m going to|let me(?! know)|next,? I|je vais|voy a|ich werde)\b(?!.*\bif\b)", re.I)


def only_talk(said, prompt, changed):
    """It was asked to build, and its answer holds no action: did it stop before the work?"""
    said = said.strip()
    if re.match(r"\W*nothing to change", said, re.I):
        return False
    last = re.split(r"(?<=[.!?:…])\s+|\n+", said)[-3:]
    if changed:                                          # it has worked: only a promise at the very end counts
        return bool(SOON.search(last[-1])) and not last[-1].endswith("?")
    if any(WILL.search(x) for x in last if not x.rstrip().endswith("?")):
        return True
    if said.endswith("?"):                               # it wants to know something first
        return False
    ask = prompt.strip()
    return not (ask.endswith("?") or re.match(r"(what|why|how|who|where|when|which|is|are|does|do|can you (explain|tell)|explain|tell)\b", ask, re.I)) and len(said) < 1200


NUDGE = ("Nothing has happened yet: your answer had no block in it, so no file was changed. The box does only what stands in blocks, written as plain text in your answer; there are no other tools or functions here. "
         "Do it now, in this answer: <ehs-read path=\"…\"/> when you must see a file first, otherwise <ehs-edit path=\"…\"> with FIND and CHANGE, or <ehs-write path=\"…\">. "
         "If there is truly nothing to do, begin your answer with “Nothing to change:” and say why in one sentence.")
ODD = "One of your actions could not be understood, so it was not done. Write it as a block, as plain text, exactly in the form you were shown."
