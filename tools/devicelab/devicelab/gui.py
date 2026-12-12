"""The window: settings for the box at the top, devices on the left, the chosen device's buttons and staff on the
right, the log at the bottom."""
import queue
import time
import tkinter as tk
from tkinter import messagebox, simpledialog, ttk

from . import VERSION, bus, zkproto
from .lab import KINDS, Lab

INK, GREEN, PAPER, RED = "#0d1f17", "#0b7a4b", "#f7f6f1", "#ce1126"


class App:
    def __init__(self, path=None):
        self.path = path
        self.lab = Lab.load(path)
        self.root = tk.Tk()
        self.root.title(f"EHS Device Lab {VERSION}")
        self.root.geometry("1280x800")
        self.root.minsize(980, 620)
        self.root.configure(bg=PAPER)
        self.q = queue.Queue()
        self.sel = None
        self._style()
        self._build()
        bus.subscribe(self.q.put)
        for d in self.lab.devices:
            d.listeners.append(lambda _d: self.q.put({"refresh": True}))
        self.refresh()
        self.root.after(150, self._pump)
        self.root.protocol("WM_DELETE_WINDOW", self.quit)

    def _style(self):
        st = ttk.Style(self.root)
        try:
            st.theme_use("clam")
        except tk.TclError:
            pass
        st.configure(".", background=PAPER, font=("Segoe UI", 10))
        st.configure("Top.TFrame", background=INK)
        st.configure("Top.TLabel", background=INK, foreground="#e6f1ea")
        st.configure("Title.TLabel", background=INK, foreground="white", font=("Segoe UI", 13, "bold"))
        st.configure("Go.TButton", background=GREEN, foreground="white")
        st.map("Go.TButton", background=[("active", "#0a6a41")])
        st.configure("Stop.TButton", background=RED, foreground="white")
        st.configure("Treeview", rowheight=24)
        st.configure("H.TLabel", font=("Segoe UI", 12, "bold"))

    # -------------------------------------------------------------- layout
    def _build(self):
        top = ttk.Frame(self.root, style="Top.TFrame", padding=(10, 8))
        top.pack(fill="x")
        ttk.Label(top, text="EHS Device Lab", style="Title.TLabel").grid(row=0, column=0, rowspan=2, padx=(0, 16),
                                                                         sticky="w")
        self.vars = {}
        rows = ((("box", "Box address", 14), ("zk_port", "attendance port", 6), ("hook_token", "webhook token", 16)),
                (("mqtt_host", "MQTT (empty = box)", 14), ("mqtt_port", "port", 6), ("mqtt_user", "user", 8),
                 ("mqtt_pass", "password", 10)))
        for r, fields in enumerate(rows):
            col = 1
            for key, label, w in fields:
                ttk.Label(top, text=label, style="Top.TLabel").grid(row=r, column=col, sticky="e", padx=(8, 3), pady=2)
                v = tk.StringVar(value=str(self.lab.settings.get(key) or ""))
                ttk.Entry(top, textvariable=v, width=w, show="•" if key == "mqtt_pass" else "").grid(
                    row=r, column=col + 1, sticky="w", pady=2)
                self.vars[key] = v
                col += 2
        top.columnconfigure(9, weight=1)
        ttk.Button(top, text="Open a box file…", command=self.open_file).grid(row=0, column=10, sticky="e", padx=4)
        ttk.Button(top, text="Save", command=self.save).grid(row=1, column=10, sticky="e", padx=4)

        bar = ttk.Frame(self.root, padding=(10, 8))
        bar.pack(fill="x")
        ttk.Button(bar, text="＋ Add a device", command=self.add_dialog).pack(side="left")
        ttk.Button(bar, text="Demo: one of everything", command=self.demo).pack(side="left", padx=6)
        ttk.Button(bar, text="▶ Start all", style="Go.TButton", command=self.start_all).pack(side="left", padx=(16, 4))
        ttk.Button(bar, text="■ Stop all", command=self.stop_all).pack(side="left")
        self.traffic = tk.IntVar(value=0)
        ttk.Label(bar, text="   Things happen by themselves every").pack(side="left")
        sp = ttk.Spinbox(bar, from_=0, to=600, width=5, textvariable=self.traffic, command=self.set_traffic)
        sp.pack(side="left")
        ttk.Label(bar, text="s (0 = off)").pack(side="left")
        ttk.Button(bar, text="Probe a real ZKTeco…", command=self.probe).pack(side="right")

        pan = ttk.PanedWindow(self.root, orient="vertical")
        pan.pack(fill="both", expand=True, padx=10, pady=(0, 10))
        upper = ttk.PanedWindow(pan, orient="horizontal")
        pan.add(upper, weight=4)

        left = ttk.Frame(upper)
        upper.add(left, weight=1)
        self.tree = ttk.Treeview(left, columns=("model", "status"), show="tree headings", selectmode="browse")
        self.tree.heading("#0", text="Device")
        self.tree.heading("model", text="Model")
        self.tree.heading("status", text="Status")
        self.tree.column("#0", width=200)
        self.tree.column("model", width=120)
        self.tree.column("status", width=70)
        self.tree.pack(fill="both", expand=True)
        self.tree.bind("<<TreeviewSelect>>", lambda e: self.select())
        row = ttk.Frame(left, padding=(0, 6))
        row.pack(fill="x")
        ttk.Button(row, text="Start", command=lambda: self._one("start")).pack(side="left")
        ttk.Button(row, text="Stop", command=lambda: self._one("stop")).pack(side="left", padx=4)
        ttk.Button(row, text="Remove", command=self.remove).pack(side="right")

        self.right = ttk.Frame(upper, padding=(12, 0))
        upper.add(self.right, weight=3)
        self.root.after(100, lambda: upper.sashpos(0, 420))

        logf = ttk.Frame(pan)
        pan.add(logf, weight=2)
        self.log = tk.Text(logf, height=10, bg=INK, fg="#cfe3d7", insertbackground="white", font=("Consolas", 9),
                           relief="flat", wrap="word")
        sb = ttk.Scrollbar(logf, command=self.log.yview)
        self.log.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        self.log.pack(fill="both", expand=True)
        self.log.tag_configure("event", foreground="#ffd479")
        self.log.tag_configure("error", foreground="#ff8a8a")
        self.log.tag_configure("warn", foreground="#ffb36b")

    # -------------------------------------------------------------- events from the devices
    def _pump(self):
        refresh = False
        try:
            for _ in range(200):
                item = self.q.get_nowait()
                if item.get("refresh"):
                    refresh = True
                    continue
                t = time.strftime("%H:%M:%S", time.localtime(item["at"]))
                self.log.insert("end", f"{t} [{item['src']}] {item['msg']}\n", item["level"])
                self.log.see("end")
        except queue.Empty:
            pass
        if refresh:
            self.refresh(keep=True)
        self.root.after(250, self._pump)

    def refresh(self, keep=False):
        groups = {}
        cur = self.tree.selection()
        self.tree.delete(*self.tree.get_children())
        for d in self.lab.devices:
            g = groups.get(d.group)
            if g is None:
                g = groups[d.group] = self.tree.insert("", "end", text=d.group, open=True)
            self.tree.insert(g, "end", iid=d.name, text=d.name, values=(d.cfg.get("model", ""), d.status))
        if cur and self.tree.exists(cur[0]):
            self.tree.selection_set(cur[0])
        if keep and self.sel:
            self._fill_status()

    def select(self):
        s = self.tree.selection()
        d = self.lab.get(s[0]) if s else None
        if d is None:
            return
        self.sel = d
        self.show(d)

    # -------------------------------------------------------------- the chosen device
    def show(self, d):
        for w in self.right.winfo_children():
            w.destroy()
        ttk.Label(self.right, text=d.name, style="H.TLabel").pack(anchor="w")
        ttk.Label(self.right, text=d.spec.get("label", d.label), foreground="#555").pack(anchor="w")
        self.status_box = tk.Text(self.right, height=4, wrap="word", relief="flat", bg="white", font=("Segoe UI", 9))
        self.status_box.pack(fill="x", pady=6)
        self._fill_status()
        if d.kind == "zk":
            self._zk_panel(d)
        acts = ttk.LabelFrame(self.right, text="Make it happen", padding=8)
        acts.pack(fill="both", expand=True, pady=(6, 0))
        canvas = tk.Canvas(acts, highlightthickness=0, bg=PAPER)
        inner = ttk.Frame(canvas)
        canvas.create_window((0, 0), window=inner, anchor="nw")
        inner.bind("<Configure>", lambda e: canvas.configure(scrollregion=canvas.bbox("all")))
        sb = ttk.Scrollbar(acts, orient="vertical", command=canvas.yview)
        canvas.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        canvas.pack(fill="both", expand=True)
        for i, (key, label) in enumerate(d.actions()):
            ttk.Button(inner, text=label, command=lambda k=key: self._act(d, k)).grid(
                row=i // 3, column=i % 3, sticky="ew", padx=3, pady=3)

    def _fill_status(self):
        d = self.sel
        if not d or not hasattr(self, "status_box") or not self.status_box.winfo_exists():
            return
        self.status_box.configure(state="normal")
        self.status_box.delete("1.0", "end")
        self.status_box.insert("end", f"Status: {d.status}\n" + "\n".join(d.describe()))
        self.status_box.configure(state="disabled")

    def _zk_panel(self, d):
        f = ttk.LabelFrame(self.right, text="At the machine", padding=8)
        f.pack(fill="x", pady=(6, 0))
        ttk.Label(f, text="Who").grid(row=0, column=0, sticky="w")
        names = [f"{u['pin']} — {u['name']}" for u in d.users]
        who = ttk.Combobox(f, values=names + ["9999 — someone not enrolled"], width=30, state="readonly")
        who.current(0) if names else None
        who.grid(row=0, column=1, padx=4)
        ttk.Label(f, text="How").grid(row=0, column=2)
        how = ttk.Combobox(f, values=d.spec.get("methods", ["finger"]), width=8, state="readonly")
        how.current(0)
        how.grid(row=0, column=3, padx=4)
        ttk.Label(f, text="Key").grid(row=1, column=0, sticky="w", pady=(4, 0))
        state = ttk.Combobox(f, values=["auto", "in", "out", "break_out", "break_in", "ot_in", "ot_out"], width=9,
                             state="readonly")
        state.current(0)
        state.grid(row=1, column=1, padx=4, sticky="w", pady=(4, 0))
        ttk.Button(f, text="Punch", style="Go.TButton",
                   command=lambda: d.punch(pin=who.get().split(" — ")[0], method=how.get(), state=state.get())
                   ).grid(row=1, column=2, columnspan=2, padx=4, sticky="ew", pady=(4, 0))
        ttk.Label(f, text=f"Serial {d.sn} · mode {d.cfg['mode']} · network port {d.cfg['lan_port']} · Comm Key "
                          f"{d.cfg['comm_key'] or 'none'} · {len(d.users)} staff · {len(d.records)} punches stored",
                  foreground="#555", wraplength=520).grid(row=2, column=0, columnspan=7, sticky="w", pady=(6, 0))
        row = ttk.Frame(f)
        row.grid(row=3, column=0, columnspan=7, sticky="w", pady=(6, 0))
        ttk.Button(row, text="Enrol a person on the machine…", command=lambda: self._enrol(d)).pack(side="left")
        ttk.Button(row, text="Machine settings…", command=lambda: self._zk_settings(d)).pack(side="left", padx=6)

    def _enrol(self, d):
        name = simpledialog.askstring("Enrol", "Name of the new person:", parent=self.root)
        if name:
            d.add_user(name)
            self.show(d)

    def _zk_settings(self, d):
        w = tk.Toplevel(self.root)
        w.title(f"{d.name} — settings")
        vals = {}
        rows = [("sn", "Serial number"), ("mode", "Mode (push / lan / both)"), ("lan_port", "Network port"),
                ("comm_key", "Comm Key (0 = none)"), ("box", "Box address (empty = the lab's)"),
                ("push_port", "Box port (empty = the lab's)"), ("traffic", "Punch by itself every (s, 0 = off)")]
        for i, (k, lab) in enumerate(rows):
            ttk.Label(w, text=lab).grid(row=i, column=0, sticky="w", padx=8, pady=3)
            v = tk.StringVar(value=str(d.cfg.get(k) if d.cfg.get(k) is not None else ""))
            ttk.Entry(w, textvariable=v, width=28).grid(row=i, column=1, padx=8, pady=3)
            vals[k] = v

        def ok():
            was = d.running
            d.stop()
            for k, v in vals.items():
                x = v.get().strip()
                d.cfg[k] = int(x) if k in ("lan_port", "comm_key", "traffic") and x.isdigit() else (x or None
                                                                                                    if k == "push_port"
                                                                                                    else x)
            if was:
                d.start()
            w.destroy()
            self.show(d)
        ttk.Button(w, text="Save", command=ok).grid(row=len(rows), column=1, sticky="e", padx=8, pady=8)

    def _act(self, d, key):
        if not d.running:
            if not messagebox.askyesno("Not running", f"{d.name} is stopped. Start it?"):
                return
            self.apply()
            d.start()
        try:
            d.act(key)
        except Exception as e:
            messagebox.showerror("Lab", str(e))

    # -------------------------------------------------------------- buttons
    def apply(self):
        for k, v in self.vars.items():
            x = v.get().strip()
            self.lab.settings[k] = int(x) if k in ("zk_port", "mqtt_port") and x.isdigit() else x
        self.lab._ip = None

    def open_file(self):
        """The file the box gives (Sense › Device Lab): its address, broker login and webhook token."""
        from tkinter import filedialog
        p = filedialog.askopenfilename(title="Lab file from the box", filetypes=[("Lab file", "*.json"), ("All", "*")])
        if not p:
            return
        self.lab.stop_all()
        new = Lab.load(p)
        self.lab.settings.update(new.settings)
        for d in new.devices:
            if not self.lab.get(d.name):
                d.lab = self.lab
                d.listeners.append(lambda _d: self.q.put({"refresh": True}))
                self.lab.devices.append(d)
        for k, v in self.vars.items():
            v.set(str(self.lab.settings.get(k) or ""))
        self.refresh()
        bus.log("lab", f"box file loaded: box {self.lab.settings.get('box')} — press Start all")

    def save(self):
        self.apply()
        p = self.lab.save(self.path)
        bus.log("lab", f"saved to {p}")

    def add_dialog(self):
        w = tk.Toplevel(self.root)
        w.title("Add a device")
        w.geometry("520x460")
        ttk.Label(w, text="What to simulate", style="H.TLabel").pack(anchor="w", padx=10, pady=(10, 4))
        tree = ttk.Treeview(w, show="tree", selectmode="browse")
        tree.pack(fill="both", expand=True, padx=10)
        for k, cls in KINDS.items():
            g = tree.insert("", "end", text=cls.label, open=True)
            for m, spec in cls.models.items():
                tree.insert(g, "end", iid=f"{k}|{m}", text=spec.get("label", m))
        name = tk.StringVar()
        row = ttk.Frame(w, padding=10)
        row.pack(fill="x")
        ttk.Label(row, text="Name").pack(side="left")
        ttk.Entry(row, textvariable=name, width=30).pack(side="left", padx=6)

        def add():
            s = tree.selection()
            if not s or "|" not in s[0]:
                return messagebox.showinfo("Add", "Choose a model.", parent=w)
            k, m = s[0].split("|", 1)
            d = self.lab.add(k, model=m, **({"name": name.get().strip()} if name.get().strip() else {}))
            d.listeners.append(lambda _d: self.q.put({"refresh": True}))
            self.refresh()
            self.tree.selection_set(d.name)
            w.destroy()
        ttk.Button(row, text="Add", style="Go.TButton", command=add).pack(side="right")

    def demo(self):
        self.lab.demo()
        for d in self.lab.devices:
            if not d.listeners:
                d.listeners.append(lambda _d: self.q.put({"refresh": True}))
        self.refresh()

    def start_all(self):
        self.apply()
        self.lab.start_all()
        self.set_traffic()
        self.refresh(keep=True)

    def stop_all(self):
        self.lab.stop_all()
        self.refresh(keep=True)

    def set_traffic(self):
        self.lab.traffic_stop.set()
        n = int(self.traffic.get() or 0)
        if n:
            self.lab.traffic(n)

    def _one(self, what):
        d = self.sel
        if not d:
            return
        self.apply()
        d.start() if what == "start" and not d.running else d.stop() if what == "stop" and d.running else None
        self.refresh(keep=True)

    def remove(self):
        d = self.sel
        if d and messagebox.askyesno("Remove", f"Remove {d.name}?"):
            self.lab.remove(d)
            self.sel = None
            for w in self.right.winfo_children():
                w.destroy()
            self.refresh()

    def probe(self):
        host = simpledialog.askstring("Probe a ZKTeco", "Address of the machine (IP[:port]):", parent=self.root)
        if not host:
            return
        h, _, port = host.partition(":")
        key = simpledialog.askinteger("Probe a ZKTeco", "Comm Key (0 if none):", parent=self.root, initialvalue=0)
        info = zkproto.probe(h, int(port or 4370), key or 0, timeout=4)
        if not info:
            return messagebox.showwarning("Probe", f"No ZKTeco answered at {host}.")
        if info.get("locked"):
            return messagebox.showwarning("Probe", "A machine answered, but the Comm Key is wrong.")
        messagebox.showinfo("Probe", "\n".join(f"{k}: {v}" for k, v in info.items()))

    def quit(self):
        try:
            self.apply()
            self.lab.save(self.path)
        except OSError:
            pass
        self.lab.stop_all()
        self.root.destroy()

    def run(self):
        bus.log("lab", "Set the box's address at the top, add devices (or press Demo), then Start all.")
        self.root.mainloop()
