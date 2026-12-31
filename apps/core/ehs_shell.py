"""`ehs shell` — an `ehs›` prompt: type commands without the `ehs` in front, Tab completes commands, sub-commands,
options and choices (built from the same command tree `ehs` uses, so it never goes out of date), ↑/↓ and Ctrl+R
search the history, Ctrl+C stops what is running.

The web app's System › Terminal runs exactly this, in a real terminal on the box, as the signed-in admin.  There
a few things are kept off: the console menu (it holds a raw shell), the box's own screen settings, and address
changes that would cut the browser off mid-command — those have their own pages that follow the box.
"""
import os
import shlex
import sys
import time

G, R, Y, B, D, X = "\033[32m", "\033[31m", "\033[33m", "\033[34m", "\033[2m", "\033[0m"
if not sys.stdout.isatty():
    G = R = Y = B = D = X = ""

BLOCKED_WEB = {
    "menu": "The console menu holds a raw shell — it stays on the box's own screen. Every option of it is a command "
            "here: try `help`.",
    "shell": "You are in it.",
    "console": "The box's own screen (PIN, recovery key, lockdown) is managed on System › Console Guard.",
    "gate": "The first page of a new box belongs to its own screen or SSH.",
    "setup": "Use the setup wizard page (it follows the box if its address changes).",
}
TIPS = [
    "status", "session list where data > 1GB", "router list", "net check", "voucher gen \"1 Hour\" 20",
    "help filters", "serve status", "security status", "update status", "help reset password",
]


TAKES_WORDS = {}


def tree(cmd):
    """{"ip": {"help": ..., "subs": {"fixed": {"opts": [...], "choices": [...]}}, "opts": [...]}, ...}"""
    import argparse
    parser = cmd.create_parser("manage.py", "ehs")
    out = {}
    takes = set()
    for a in parser._actions:                     # the commands that take words of their own (`security tail`)
        if isinstance(a, argparse._SubParsersAction):
            for name, sp in a.choices.items():
                if any(not b.option_strings and not isinstance(b, argparse._HelpAction) for b in sp._actions):
                    takes.add(name)
    TAKES_WORDS["set"] = takes
    for a in parser._actions:
        if isinstance(a, argparse._SubParsersAction):
            helps = {c.dest: c.help or "" for c in a._choices_actions}
            for name, sp in a.choices.items():
                if helps.get(name) == "==SUPPRESS==":
                    continue                                   # hidden: what other programs run (git-serve)
                node = {"help": helps.get(name, ""), "subs": {}, "opts": [], "choices": []}
                for b in sp._actions:
                    if isinstance(b, argparse._SubParsersAction):
                        h2 = {c.dest: c.help or "" for c in b._choices_actions}
                        for n2, sp2 in b.choices.items():
                            sub = {"help": h2.get(n2, ""), "opts": [], "choices": []}
                            for c in sp2._actions:
                                if c.option_strings and c.help != argparse.SUPPRESS:
                                    sub["opts"] += [s for s in c.option_strings if s.startswith("--")]
                                elif c.choices:
                                    sub["choices"] += [str(x) for x in c.choices]
                            node["subs"][n2] = sub
                    elif b.option_strings and b.help != argparse.SUPPRESS:
                        node["opts"] += [s for s in b.option_strings if s.startswith("--")]
                    elif b.choices:
                        node["choices"] += [str(x) for x in b.choices]
                out[name] = node
    return out


def complete_words(t, words, text):
    """Candidates for `text` after the completed `words` (pure, tested)."""
    if not words:
        pool = sorted(list(t) + ["exit", "clear", "history"])
    else:
        node = t.get(words[0]) or {}
        if len(words) == 1 and node.get("subs"):
            pool = sorted(node["subs"]) + node.get("opts", [])
        else:
            sub = node.get("subs", {}).get(words[1]) if len(words) > 1 else None
            src = sub or node
            pool = src.get("opts", []) + src.get("choices", [])
    return [w for w in pool if w.startswith(text)]


def _history_file(web_user):
    from django.conf import settings
    d = settings.DATA_DIR / "term"
    d.mkdir(parents=True, exist_ok=True)
    return str(d / f"history-{''.join(c for c in (web_user or 'console') if c.isalnum() or c in '-_.')}")


def _print_help(t):
    print(f"\n  {B}Commands{X} (type them without `ehs`; Tab completes, `CMD -h` explains one):\n")
    for name in sorted(t):
        print(f"   {G}{name:<10}{X} {t[name]['help'][:92]}")
    print(f"\n   {G}{'exit':<10}{X} leave   {G}clear{X} clear the screen   {G}history{X} what you typed")
    print(f"\n  {B}Ask any list a question{X}: session list where data > 2GB sort data desc top 10 · "
          f"plan list > 1.5 · … | count · … | kick · if … then … · save NAME = … · every 10m …")
    print(f"  {D}All of it: help filters{X}\n")


def prepare(args, t, web_user=""):
    """The words of one command as they will run, or (None, why not): the same rules for a typed command and for
    one run by a question (`… | kick`, `each …`)."""
    if args and args[0] == "ehs":
        args = args[1:]
    if not args:
        return None, ""
    if args[0] in ("su", "sudo") or args == ["sudo", "-i"]:
        args = ["root"]
    elif args[0] not in t:
        from agent.shell import TOOLS
        if args[0] in TOOLS:              # a Linux tool by its own name: `ping 8.8.8.8`, `ss -tulpn`
            args = ["linux"] + args
    if args[0] not in t:
        near = [n for n in t if n.startswith(args[0][:2])]
        return None, f"{R}Unknown command{X} {args[0]!r}." + (f" Did you mean: {', '.join(near)}?" if near else
                                                            " Type `help`.")
    if web_user:
        why = BLOCKED_WEB.get(args[0])
        if why:
            return None, f"{Y}{why}{X}"
        if args[0] == "root":
            args = ["root", "--web-user", web_user]
        if args[0] == "apply" and "--no-safe" in args:
            print(f"  {Y}Here apply runs in safe mode{X} (a change that cut this page off rolls back by itself).")
            args = [a for a in args if a != "--no-safe"]
        if args[0] == "ip" and len(args) > 1 and args[1] in ("fixed", "dhcp") and "--no-apply" not in args:
            print(f"  {Y}Saved only{X} — apply it from Network › Box address &amp; DHCP/DNS, which follows the box "
                  "to its new address.".replace("&amp;", "&"))
            args.append("--no-apply")
    return args, ""


def query_session(t, web_user=""):
    """The terminal's questions (apps/core/ehs_query.py), running commands with the shell's own rules."""
    from django.core.management import call_command
    from django.core.management.base import CommandError

    from apps.core.ehs_query import QueryError, Session

    def runner(args):
        ready, why = prepare(list(args), t, web_user)
        if ready is None:
            raise QueryError(strip(why) or "Nothing to run.")
        try:
            call_command("ehs", *ready)
        except SystemExit:
            raise CommandError("That command stopped (try it with -h).")
    subs = {k: set(v.get("subs") or {}) | set(v.get("choices") or []) for k, v in t.items()}
    choices = {k: set(v.get("choices") or []).union(*[set(x.get("choices") or []) for x in (v.get("subs") or {}).values()])
               for k, v in t.items()}
    return Session(runner, set(t), user=web_user, subs=subs, choices=choices, takes=TAKES_WORDS.get("set") or set())


def strip(text):
    import re
    return re.sub(r"\x1b\[[0-9;]*m", "", text or "")


def run_shell(cmd, web_user=""):
    from django.core.management import call_command
    from django.core.management.base import CommandError

    from apps.core.ehs_query import INLINE, STATEMENTS, QueryError
    web = bool(web_user)
    if web:
        os.environ["EHS_WEB_USER"] = web_user          # commands that act on someone's behalf (a router's terminal)
    t = tree(cmd)
    sess = query_session(t, web_user)
    try:
        import readline
    except ImportError:          # pragma: no cover
        readline = None
    hist = _history_file(web_user)
    if readline:
        with __import__("contextlib").suppress(OSError):
            readline.read_history_file(hist)
        readline.set_history_length(1000)
        readline.set_completer_delims(" \t\n\"'")

        def completer(text, state):
            line = readline.get_line_buffer()[:readline.get_begidx()]
            try:
                words = shlex.split(line)
            except ValueError:
                words = line.split()
            words = [w for w in words if w != "ehs"]
            opts = None
            try:                                   # in a question: its words and the list's columns
                qcmd, stage_text, verbs = sess.split(line + text)
                if stage_text or (len(words) >= 2 and text and text in INLINE):
                    cols = sess.headers.get(" ".join(qcmd[:2]).lower(), [])
                    pool = sorted(INLINE | set(verbs) | {"and", "or", "not", "desc", "by"}) + \
                        [c.replace(" ", "_") for c in cols]
                    opts = [w for w in pool if w.lower().startswith(text.lower())]
            except Exception:
                opts = None
            if opts is None:
                opts = complete_words(t, words, text)
                if not words:
                    opts += [w for w in sorted(set(STATEMENTS) | set(sess.saved())) if w.startswith(text)]
            return (opts[state] + " ") if state < len(opts) else None
        readline.set_completer(completer)
        if "libedit" in (readline.__doc__ or ""):           # macOS-style Pythons: different key syntax
            readline.parse_and_bind("bind ^I rl_complete")
        else:
            readline.parse_and_bind("tab: complete")
            readline.parse_and_bind("set show-all-if-ambiguous on")
    from apps.core.models import ApplianceSettings
    s = ApplianceSettings.get()
    print(f"\n  {G}EasyHotSpot terminal{X} — {s.business_name} · {s.hostname}"
          + (f" · signed in as {B}{web_user}{X}" if web else ""))
    print(f"  {D}Type a command (Tab completes). `help` lists them all, `help QUESTION` searches the manual."
          f" Try: {', '.join(TIPS[:5])}{X}\n")
    user = _user(web_user)
    while True:
        try:
            line = input(f"\001{G}\002ehs›\001{X}\002 ").strip()
        except EOFError:
            print()
            break
        except KeyboardInterrupt:
            print("^C")
            continue
        if not line:
            continue
        if line in ("exit", "quit", "logout"):
            break
        if line == "clear":
            print("\033[H\033[2J", end="")
            continue
        if line == "history":
            if readline:
                n = readline.get_current_history_length()
                for i in range(max(1, n - 30), n + 1):
                    print(f"  {D}{i:>4}{X}  {readline.get_history_item(i)}")
            continue
        if sess.is_query(line):                      # where, sort, count, | kick, if, every, save…
            started = time.monotonic()
            _audit(user, web_user, line)
            try:
                sess.run(line)
            except QueryError as e:
                print(f"  {Y}{e}{X}\n  {D}`help filters` shows what can be asked.{X}")
            except KeyboardInterrupt:
                print(f"\n  {D}stopped{X}")
            except CommandError as e:
                print(f"  {R}{e}{X}")
            except Exception as e:            # a bug must not close the terminal
                print(f"  {R}Error:{X} {e}")
            if time.monotonic() - started > 5:
                print(f"  {D}({time.monotonic() - started:.0f} s){X}")
            if readline:
                with __import__("contextlib").suppress(OSError):
                    readline.write_history_file(hist)
            continue
        try:
            args = shlex.split(line)
        except ValueError as e:
            print(f"  {R}{e}{X}")
            continue
        if args and args[0] == "ehs":
            args = args[1:]
        if not args:
            continue
        if args[0] == "help" and len(args) == 1:
            _print_help(t)
            continue
        if args[0] in ("su", "sudo") or args == ["sudo", "-i"]:
            args = ["root"]
        elif args[0] not in t:
            from agent.shell import TOOLS
            if args[0] in TOOLS:              # a Linux tool by its own name: `ping 8.8.8.8`, `ss -tulpn`
                args = ["linux"] + args
        if args[0] not in t:
            near = [n for n in t if n.startswith(args[0][:2])]
            print(f"  {R}Unknown command{X} {args[0]!r}." + (f" Did you mean: {', '.join(near)}?" if near else
                                                            " Type `help`."))
            continue
        if web:
            why = BLOCKED_WEB.get(args[0])
            if why:
                print(f"  {Y}{why}{X}")
                continue
            if args[0] == "root":
                args = ["root", "--web-user", web_user]
            if args[0] == "apply" and "--no-safe" in args:
                print(f"  {Y}Here apply runs in safe mode{X} (a change that cut this page off rolls back by itself).")
                args = [a for a in args if a != "--no-safe"]
            if args[0] == "ip" and len(args) > 1 and args[1] in ("fixed", "dhcp") and "--no-apply" not in args:
                print(f"  {Y}Saved only{X} — apply it from Network › Box address &amp; DHCP/DNS, which follows the box "
                      "to its new address.".replace("&amp;", "&"))
                args.append("--no-apply")
        started = time.monotonic()
        _audit(user, web_user, line)
        try:
            call_command("ehs", *args)
        except KeyboardInterrupt:
            print(f"\n  {D}stopped{X}")
        except CommandError as e:
            print(f"  {R}{e}{X}")
        except SystemExit:
            pass
        except Exception as e:            # a bug must not close the terminal
            print(f"  {R}Error:{X} {e}")
        took = time.monotonic() - started
        if took > 5:
            print(f"  {D}({took:.0f} s){X}")
        if readline:
            with __import__("contextlib").suppress(OSError):
                readline.write_history_file(hist)


def _user(name):
    if not name:
        return None
    from django.contrib.auth import get_user_model
    return get_user_model().objects.filter(username=name).first()


def _audit(user, web_user, line):
    from apps.core.models import audit
    try:
        audit(user, "terminal", None, command=line[:500], where="web terminal" if web_user else "console",
              tty=os.environ.get("EHS_TERM_SESSION", ""))
    except Exception:
        pass
    sys.stdout.flush()
