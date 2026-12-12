"""The lab's log: every device writes here; the window, the terminal and the tests read it."""
import collections
import threading
import time

_lock = threading.Lock()
_subs = []
history = collections.deque(maxlen=2000)


def log(src, msg, level="info"):
    item = {"at": time.time(), "src": src, "msg": msg, "level": level}
    with _lock:
        history.append(item)
        subs = list(_subs)
    for fn in subs:
        try:
            fn(item)
        except Exception:
            pass


def subscribe(fn):
    with _lock:
        _subs.append(fn)


def unsubscribe(fn):
    with _lock:
        if fn in _subs:
            _subs.remove(fn)


def to_terminal(item):
    t = time.strftime("%H:%M:%S", time.localtime(item["at"]))
    mark = {"error": "!!", "warn": "! ", "event": "> "}.get(item["level"], "  ")
    print(f"{t} {mark}[{item['src']}] {item['msg']}", flush=True)
