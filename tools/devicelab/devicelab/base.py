"""What every simulated device has: a name, a model, settings, start / stop, buttons (actions) and a log."""
import random
import threading

from . import bus

FIRST = ["Awa", "Musa", "Fatou", "Lamin", "Isatou", "Ebrima", "Mariama", "Modou", "Haddy", "Ousman", "Binta",
         "Alieu", "Kaddy", "Sainey", "Ndey", "Pa", "Jainaba", "Omar", "Fatoumata", "Bakary"]
LAST = ["Jallow", "Ceesay", "Touray", "Sanneh", "Bah", "Camara", "Darboe", "Njie", "Sowe", "Jobe", "Manneh", "Drammeh",
        "Fofana", "Saidy", "Bojang", "Faal"]


def sample_people(n=8, seed=7):
    r = random.Random(seed)
    out, used = [], set()
    while len(out) < n:
        nm = f"{r.choice(FIRST)} {r.choice(LAST)}"
        if nm in used:
            continue
        used.add(nm)
        i = len(out) + 1
        out.append({"uid": i, "pin": str(i), "name": nm, "card": 1000100 + i * 37, "privilege": 14 if i == 1 else 0})
    return out


class Device:
    kind = "device"
    group = "Other"
    label = "Device"
    models = {}
    defaults = {}

    def __init__(self, lab, cfg):
        self.lab = lab
        m = cfg.get("model") or next(iter(self.models), "")
        self.cfg = dict(self.defaults, **(self.models.get(m, {}).get("defaults") or {}), **cfg)
        self.cfg["model"] = m
        self.name = self.cfg.get("name") or f"{self.label} {random.randint(10, 99)}"
        self.cfg["name"] = self.name
        self.running = False
        self.status = "stopped"
        self.stopped = threading.Event()
        self.threads = []
        self.listeners = []          # the window refreshes when the device changes

    @property
    def spec(self):
        return self.models.get(self.cfg["model"], {})

    def log(self, msg, level="info"):
        bus.log(self.name, msg, level)

    def changed(self):
        for fn in list(self.listeners):
            try:
                fn(self)
            except Exception:
                pass

    def set_status(self, s):
        self.status = s
        self.changed()

    def thread(self, fn, *a):
        t = threading.Thread(target=self._guard, args=(fn,) + a, daemon=True, name=f"{self.kind}-{self.name}")
        t.start()
        self.threads.append(t)
        return t

    def _guard(self, fn, *a):
        try:
            fn(*a)
        except Exception as e:
            self.log(f"{fn.__name__}: {e}", "error")

    def start(self):
        self.stopped.clear()
        self.running = True
        self.set_status("running")

    def stop(self):
        self.stopped.set()
        self.running = False
        self.set_status("stopped")

    def actions(self):
        """[(key, label)] buttons for the window and the terminal."""
        return []

    def act(self, key, **kw):
        raise ValueError(f"{self.name}: unknown action {key}")

    def describe(self):
        """Lines that tell how to add this device on the box."""
        return []

    def to_cfg(self):
        return dict(self.cfg, kind=self.kind)

    def random_event(self):
        """Something plausible, for the "traffic" switch."""
        acts = [a for a, _ in self.actions() if not a.startswith(("cfg", "_"))]
        if acts:
            self.act(random.choice(acts))
