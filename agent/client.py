"""Client used by the Django side. In dry-run mode the agent runs in-process with a recording runner."""
import json
import socket

from django.conf import settings

_dry_agent = None


class AgentError(RuntimeError):
    pass


def dry_agent():
    global _dry_agent
    if _dry_agent is None:
        from agent.core import Agent, RecordingRunner
        _dry_agent = Agent(runner=RecordingRunner(), state_file="/dev/null")
    return _dry_agent


def call(cmd, timeout=30, **args):
    # RPC deadlines and nftables lifetimes are independent.
    if cmd == "hs_login" and "session_timeout" in args:
        args["timeout"] = args.pop("session_timeout")
    if settings.DRY_RUN:
        resp = dry_agent().handle({"cmd": cmd, "args": args})
    else:
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
                s.settimeout(timeout)
                s.connect(settings.AGENT_SOCKET)
                s.sendall((json.dumps({"cmd": cmd, "args": args}) + "\n").encode())
                buf = b""
                while not buf.endswith(b"\n"):
                    chunk = s.recv(65536)
                    if not chunk:
                        break
                    buf += chunk
            resp = json.loads(buf or b"{}")
        except (OSError, json.JSONDecodeError) as exc:
            raise AgentError(f"agent unreachable: {exc}") from exc
    if not resp.get("ok"):
        raise AgentError(resp.get("error", "unknown agent error"))
    return resp.get("result")


def available():
    try:
        call("ping", timeout=2)
        return True
    except AgentError:
        return False
