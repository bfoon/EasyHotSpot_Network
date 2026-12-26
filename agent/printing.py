"""
Print server — the root side.

ehs-printd (unprivileged, Django) asks the agent for the job list, the agent counts pages straight from
the CUPS spool (which only root can read), measures ink coverage so a "colour" job that is really
black-and-white is billed as black-and-white, and does the privileged CUPS operations: release, cancel,
move (follow-me printing), change options (force duplex / grayscale), add and remove printers.

Release is enforced twice: queues hold every job by default, and the `ehs` backend wrapper refuses to
send a job to the printer unless this agent wrote a release token for it.
"""
import os
import re
import shutil
import struct
import subprocess
import time
from pathlib import Path

from . import ipp

SPOOL = Path(os.environ.get("EHS_CUPS_SPOOL", "/var/spool/cups"))
RELEASE_DIR = Path(os.environ.get("EHS_PRINT_RELEASE", "/var/spool/ehs-print/release"))
UPLOAD_DIR = Path(os.environ.get("EHS_PRINT_UPLOADS", "/var/lib/easyhotspot/print-uploads"))
BACKEND_SRC = Path(__file__).resolve().parent.parent / "packaging" / "cups" / "ehs-backend"
BACKEND_DST = Path("/usr/lib/cups/backend/ehs")
QUEUE_RE = re.compile(r"^[A-Za-z0-9_.-]{1,60}$")
URI_RE = re.compile(r"^(ipp|ipps|http|https|socket|lpd|usb|dnssd|smb|ehs|hp|ippusbxd|implicitclass|serial|parallel|beh|driverless)"
                    r":[^\s'\"`;|&$<>\\]{1,400}$")
_page_cache = {}          # (job_id, size, mtime) → result


# ================================================================ page counting
def sniff(path):
    try:
        with open(path, "rb") as fh:
            head = fh.read(4096)
    except OSError:
        return "unknown"
    if head.startswith(b"\x1b%-12345X"):                     # PJL wrapper
        m = re.search(rb"ENTER\s+LANGUAGE\s*=\s*(\w+)", head, re.I)
        lang = (m.group(1).decode().lower() if m else "")
        return {"pdf": "pdf", "postscript": "ps", "pclxl": "pclxl", "pcl": "pcl"}.get(lang, "pcl")
    if head.startswith(b"%PDF"):
        return "pdf"
    if head.startswith(b"%!") or head.startswith(b"\x04%!"):
        return "ps"
    if head.startswith(b"RaS2"):
        return "pwg"
    if head.startswith(b"UNIRAST"):
        return "urf"
    if head[:3] == b"\xff\xd8\xff" or head[:8] == b"\x89PNG\r\n\x1a\n" or head[:4] in (b"GIF8", b"II*\x00", b"MM\x00*"):
        return "image"
    if head.startswith(b"\x1bE") or b"\x1b&l" in head[:200]:
        return "pcl"
    if head and sum(32 <= c < 127 or c in (9, 10, 13, 12) for c in head) / len(head) > 0.95:
        return "text"
    return "unknown"


def _pdf_pages(path):
    if shutil.which("pdfinfo"):
        try:
            out = subprocess.run(["pdfinfo", str(path)], capture_output=True, text=True, timeout=30).stdout
            m = re.search(r"^Pages:\s+(\d+)", out, re.M)
            if m:
                return int(m.group(1))
        except (subprocess.SubprocessError, OSError):
            pass
    data = Path(path).read_bytes()
    m = re.findall(rb"/Type\s*/Pages\b[^>]*?/Count\s+(\d+)", data)
    if m:
        return max(int(x) for x in m)
    return max(1, len(re.findall(rb"/Type\s*/Page\b(?!s)", data)))


def _ps_pages(path):
    pages, marks = None, 0
    with open(path, "rb") as fh:
        for line in fh:
            if line.startswith(b"%%Pages:"):
                v = line.split(b":", 1)[1].strip()
                if v.isdigit():
                    pages = int(v)
            elif line.startswith(b"%%Page:"):
                marks += 1
    return pages or marks or 1


def _urf_pages(path):
    with open(path, "rb") as fh:
        head = fh.read(12)
    return struct.unpack(">I", head[8:12])[0] if len(head) >= 12 else 1


def _pwg_pages(path, budget=20.0):
    """Walks the PWG raster (RFC-less but well documented by CUPS) page by page.  Returns (pages, colour)."""
    data = Path(path).read_bytes()
    if not data.startswith(b"RaS2"):
        return 1, False
    pos, pages, colour, t0 = 4, 0, False, time.monotonic()
    n = len(data)
    while pos + 1796 <= n:
        h = data[pos:pos + 1796]
        width, height = struct.unpack(">II", h[372:380])
        bpp = struct.unpack(">I", h[388:392])[0]
        ncolors = struct.unpack(">I", h[420:424])[0]
        pages += 1
        colour = colour or ncolors >= 3
        pos += 1796
        bytes_pp = max(1, bpp // 8)
        y = 0
        while y < height and pos < n:
            if time.monotonic() - t0 > budget:            # pathological file: estimate from size
                per_page = pos / max(pages, 1)
                return max(pages, int(n / max(per_page, 1))), colour
            y += data[pos] + 1
            pos += 1
            x = 0
            while x < width and pos < n:
                b = data[pos]
                pos += 1
                if b == 128:
                    x = width
                elif b < 128:
                    x += b + 1
                    pos += bytes_pp
                else:
                    cnt = 257 - b
                    x += cnt
                    pos += cnt * bytes_pp
    return max(pages, 1), colour


def _pcl_pages(path):
    data = Path(path).read_bytes()
    ff = data.count(b"\x0c")
    return max(1, ff)


def _text_pages(path):
    with open(path, "rb") as fh:
        lines = sum(1 for _ in fh)
    return max(1, -(-lines // 60))


def ink_coverage(path, kind, max_pages=300, timeout=90):
    """Per-page ink amounts (% of the page) via Ghostscript's ink_cov device: [(c, m, y, k), …] or None.
    (ink_cov measures how much ink, unlike inkcov which only says where any ink is — a grey box and a red
    box look the same to inkcov.)"""
    if kind not in ("pdf", "ps") or not shutil.which("gs"):
        return None
    try:
        out = subprocess.run(["gs", "-q", "-dSAFER", "-dBATCH", "-dNOPAUSE", "-dNOINTERPOLATE",
                              "-r36", f"-dLastPage={int(max_pages)}", "-sDEVICE=ink_cov", "-o", "-", str(path)],
                             capture_output=True, text=True, timeout=timeout).stdout
    except (subprocess.SubprocessError, OSError):
        return None
    pages = []
    for line in out.splitlines():
        parts = line.split()
        if len(parts) >= 4 and parts[-1] == "OK":
            try:
                pages.append(tuple(float(x) for x in parts[:4]))
            except ValueError:
                pass
    return pages or None


def is_colour_page(cmyk):
    """Grey made of RGB (as Word and browsers send it) still uses C, M and Y in near-equal amounts.
    A page is colour only when the three differ clearly, and by more than a speck."""
    c, m, y, _ = cmyk
    hi, lo = max(c, m, y), min(c, m, y)
    return (hi - lo) > 0.01 and (hi - lo) > 0.30 * hi          # ink_cov reports percent of the page


def count_document(path, analyse=True):
    """→ {"kind", "pages", "colour_pages", "coverage": [(c,m,y,k)…] | None, "bytes"}"""
    p = Path(path)
    st = p.stat()
    key = (str(p), st.st_size, int(st.st_mtime))
    if key in _page_cache:
        return _page_cache[key]
    kind = sniff(p)
    colour_pages, cov = None, None
    if kind == "pdf":
        pages = _pdf_pages(p)
    elif kind == "ps":
        pages = _ps_pages(p)
    elif kind == "urf":
        pages = _urf_pages(p)
    elif kind == "pwg":
        pages, col = _pwg_pages(p)
        colour_pages = pages if col else 0
    elif kind in ("pcl", "pclxl"):
        pages = _pcl_pages(p)
    elif kind == "text":
        pages, colour_pages = _text_pages(p), 0
    else:
        pages = 1
    if analyse and kind in ("pdf", "ps"):
        cov = ink_coverage(p, kind)
        if cov:
            colour_pages = sum(1 for c in cov if is_colour_page(c))
            pages = max(pages, len(cov)) if len(cov) < 300 else pages
    res = {"kind": kind, "pages": int(pages), "colour_pages": colour_pages, "bytes": st.st_size,
           "coverage": [round(min(100.0, max(x)), 2) for x in cov] if cov else None,
           "coverage_cmyk": [[round(v, 3) for v in c] for c in cov[:400]] if cov else None}
    if len(_page_cache) > 2000:
        _page_cache.clear()
    _page_cache[key] = res
    return res


def spool_files(job_id):
    return sorted(SPOOL.glob(f"d{int(job_id):05d}-*"))


# ================================================================ helpers
def _ensure_backend():
    """The ehs backend wrapper must be root-only (0700) so CUPS runs it as root and it can check tokens."""
    try:
        if BACKEND_SRC.exists() and (not BACKEND_DST.exists() or BACKEND_DST.read_bytes() != BACKEND_SRC.read_bytes()):
            BACKEND_DST.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(BACKEND_SRC, BACKEND_DST)
        if BACKEND_DST.exists():
            os.chmod(BACKEND_DST, 0o700)
            os.chown(BACKEND_DST, 0, 0)
    except OSError:
        pass
    RELEASE_DIR.mkdir(parents=True, exist_ok=True)
    os.chmod(RELEASE_DIR, 0o700)


def _safe_printers():
    try:
        return [{"name": p.get("printer-name")} for p in ipp.get_printers(["printer-name"])]
    except Exception:
        return []


def _q(name):
    if not QUEUE_RE.match(name or ""):
        raise ValueError(f"invalid queue name {name!r}")
    return name


def _uri(uri):
    if not URI_RE.match(uri or ""):
        raise ValueError("invalid device URI")
    return uri


def _job(job_id):
    jid = int(job_id)
    if jid <= 0:
        raise ValueError("invalid job id")
    return jid


def _run(argv, timeout=60):
    res = subprocess.run(argv, capture_output=True, text=True, timeout=timeout)
    if res.returncode != 0:
        raise RuntimeError((res.stderr or res.stdout).strip() or f"{argv[0]} failed")
    return res.stdout


def _simple(v):
    if isinstance(v, list):
        return [_simple(x) for x in v]
    if isinstance(v, tuple):
        return list(v)
    return v


def _job_dict(j):
    printer = (j.get("job-printer-uri") or "").rsplit("/", 1)[-1]
    return {
        "id": j.get("job-id"), "state": ipp.JOB_STATES.get(j.get("job-state"), str(j.get("job-state"))),
        "reasons": _simple(j.get("job-state-reasons")), "name": j.get("job-name") or "",
        "user": j.get("job-originating-user-name") or "", "host": j.get("job-originating-host-name") or "",
        "printer": printer, "created": j.get("time-at-creation"), "completed": j.get("time-at-completed"),
        "copies": j.get("copies") or 1, "sides": j.get("sides") or "", "color_mode": j.get("print-color-mode") or "",
        "media": j.get("media") or "", "number_up": j.get("number-up") or 1, "hold": j.get("job-hold-until") or "",
        "impressions": j.get("job-impressions"), "impressions_done": j.get("job-impressions-completed"),
        "sheets_done": j.get("job-media-sheets-completed"), "kbytes": j.get("job-k-octets"),
        "formats": _simple(j.get("document-format-supplied")), "docs": j.get("number-of-documents") or 1,
        "message": j.get("job-printer-state-message") or "",
    }


# ================================================================ agent commands
def cmd_print_status(self):
    up = Path(ipp.CUPS_SOCKET).exists()
    version = ""
    if up:
        try:
            ipp.get_printers(["printer-name"])
        except ipp.IPPError:
            pass                                  # answered (e.g. "no printers yet"): it is running
        except Exception:
            up = False
        try:
            out = subprocess.run(["dpkg-query", "-W", "-f=${Version}", "cups"], capture_output=True, text=True,
                                 timeout=5).stdout.strip()
            version = out.split("-")[0] if out else version
        except (OSError, subprocess.SubprocessError):
            pass
    return {"running": up, "version": version, "backend": BACKEND_DST.exists(),
            "gs": bool(shutil.which("gs")), "pdfinfo": bool(shutil.which("pdfinfo")),
            "lpadmin": bool(shutil.which("lpadmin"))}


PRINTER_ATTRS = ["printer-name", "printer-info", "printer-location", "printer-make-and-model", "printer-state",
                 "printer-state-reasons", "printer-state-message", "device-uri", "printer-is-accepting-jobs",
                 "printer-is-shared", "marker-names", "marker-levels", "marker-colors", "marker-types",
                 "marker-low-levels", "queued-job-count", "printer-uri-supported", "color-supported",
                 "sides-supported", "job-hold-until-default", "printer-type", "member-names",
                 "printer-up-time", "printer-state-change-time"]


def _duplex(p):
    sides = _simple(p.get("sides-supported")) or []
    sides = sides if isinstance(sides, list) else [sides]
    return any(str(x).startswith("two-sided") for x in sides)


def cmd_print_printers(self):
    out = []
    for p in ipp.get_printers(PRINTER_ATTRS):
        names = p.get("marker-names") or []
        names = names if isinstance(names, list) else [names]

        def lst(k, names=names):
            v = p.get(k)
            if v is None:
                return [None] * len(names)
            return v if isinstance(v, list) else [v]
        markers = [{"name": n, "level": lv, "color": c, "type": t}
                   for n, lv, c, t in zip(names, lst("marker-levels"), lst("marker-colors"), lst("marker-types"))]
        uri = p.get("device-uri") or ""
        out.append({
            "name": p.get("printer-name"), "info": p.get("printer-info") or "", "location": p.get("printer-location") or "",
            "model": p.get("printer-make-and-model") or "",
            "state": ipp.PRINTER_STATES.get(p.get("printer-state"), str(p.get("printer-state"))),
            "reasons": _simple(p.get("printer-state-reasons")), "message": p.get("printer-state-message") or "",
            "device_uri": uri, "real_uri": uri[4:] if uri.startswith("ehs:") else uri, "guarded": uri.startswith("ehs:"),
            "accepting": bool(p.get("printer-is-accepting-jobs")), "shared": bool(p.get("printer-is-shared")),
            "queued": p.get("queued-job-count") or 0, "color": bool(p.get("color-supported")),
            "duplex": _duplex(p),
            "hold_default": p.get("job-hold-until-default") or "", "markers": markers,
            "is_class": bool((p.get("printer-type") or 0) & 0x0001), "members": _simple(p.get("member-names")) or [],
        })
    return out


def cmd_print_discover(self, timeout=8):
    """Printers the box can see: USB, network (dnssd / snmp) — straight from the CUPS backends."""
    try:
        out = _run(["lpinfo", "-l", "-v", "--timeout", str(int(timeout)),
                    "--exclude-schemes", "ehs,beh,serial,parallel,lpd,smb,http,https,ipp,ipps,socket"],
                   timeout=int(timeout) + 30)
    except (RuntimeError, subprocess.SubprocessError) as exc:
        return {"devices": [], "error": str(exc)}
    devs, cur = [], None
    for line in out.splitlines():
        m = re.match(r"^Device: uri = (.+)$", line)
        if m:
            cur = {"uri": m.group(1).strip()}
            devs.append(cur)
            continue
        m = re.match(r"^\s+(class|info|make-and-model|device-id|location) = (.*)$", line)
        if m and cur is not None:
            cur[m.group(1).replace("-", "_")] = m.group(2).strip()
    devs = [d for d in devs if "://" in d["uri"] or d["uri"].startswith("usb:")]
    return {"devices": devs}


def cmd_print_probe(self, host, port=None):
    """Is this IP/hostname an IPP Everywhere / AirPrint printer?  Falls back to raw port 9100."""
    host = str(host).strip()
    host = re.sub(r"^[a-z]+://", "", host).split("/")[0]
    m = re.match(r"^([^:\[\]]+):(\d{1,5})$", host)
    if m:                                     # "192.168.1.50:8631"
        host, port = m.group(1), int(m.group(2))
    if not re.match(r"^[A-Za-z0-9.\-:\[\]]{1,120}$", host):
        raise ValueError("invalid host")
    tried = []
    for path in ("ipp/print", "ipp", "printers/default", ""):
        uri = f"ipp://{host}:{int(port or 631)}/{path}"
        tried.append(uri)
        try:
            a = ipp.printer_attributes(uri, ["printer-make-and-model", "printer-name", "color-supported",
                                             "sides-supported", "document-format-supported", "marker-names",
                                             "marker-levels", "printer-info", "printer-location", "printer-uuid"])
        except Exception:
            continue
        if a:
            fmts = _simple(a.get("document-format-supported")) or []
            fmts = fmts if isinstance(fmts, list) else [fmts]
            return {"ok": True, "uri": uri, "everywhere": any(f in fmts for f in ("image/pwg-raster", "image/urf", "application/pdf")),
                    "model": a.get("printer-make-and-model") or a.get("printer-info") or "",
                    "color": bool(a.get("color-supported")), "formats": fmts,
                    "duplex": "two-sided" in str(a.get("sides-supported"))}
    import socket
    for p in (9100,):
        try:
            with socket.create_connection((host, p), timeout=3):
                return {"ok": True, "uri": f"socket://{host}:{p}", "everywhere": False, "model": "",
                        "raw": True, "note": "Raw (JetDirect) printer — pick a driver."}
        except OSError:
            pass
    return {"ok": False, "tried": tried, "error": "No IPP or JetDirect printer answered at that address."}


def cmd_print_drivers(self, search="", limit=60):
    try:
        out = _run(["lpinfo", "-m"], timeout=90)
    except RuntimeError as exc:
        return {"drivers": [], "error": str(exc)}
    words = [w.lower() for w in str(search).split() if w]
    res = []
    for line in out.splitlines():
        ppd, _, desc = line.partition(" ")
        if all(w in line.lower() for w in words):
            res.append({"ppd": ppd, "name": desc})
            if len(res) >= int(limit):
                break
    return {"drivers": res}


def cmd_print_add(self, name, uri, model="everywhere", info="", location="", shared=True, guard=True,
                  hold=True, options=None):
    """Create or update a queue.  `model` = everywhere | raw | a PPD name from print_drivers."""
    _ensure_backend()
    name, uri = _q(name), _uri(uri)
    real = uri[4:] if uri.startswith("ehs:") else uri
    if model and not re.match(r"^[A-Za-z0-9_.:/+=,@%()\-]{1,300}$", model):
        raise ValueError("invalid model")
    existed = any(p["name"] == name for p in _safe_printers())
    argv = ["lpadmin", "-p", name, "-E", "-v", real]
    if model:
        argv += ["-m", model]
    if info:
        argv += ["-D", str(info)[:120]]
    if location:
        argv += ["-L", str(location)[:120]]
    try:
        _run(argv, timeout=120)
    except RuntimeError:
        if not existed:                 # lpadmin leaves a half-made raw queue behind when the driver step fails
            subprocess.run(["lpadmin", "-x", name], capture_output=True, timeout=30)
        raise
    argv = ["lpadmin", "-p", name, "-o", f"printer-is-shared={'true' if shared else 'false'}",
            "-o", f"job-hold-until-default={'indefinite' if hold else 'no-hold'}"]
    for k, v in (options or {}).items():
        if re.match(r"^[A-Za-z0-9_-]{1,60}$", str(k)) and re.match(r"^[A-Za-z0-9_.,:-]{0,120}$", str(v)):
            argv += ["-o", f"{k}={v}"]
    if guard and BACKEND_DST.exists():
        argv += ["-v", "ehs:" + real]
    _run(argv)
    _run(["cupsenable", name])
    _run(["cupsaccept", name])
    return {"name": name, "uri": ("ehs:" + real) if guard else real}


def cmd_print_class(self, name, members, info="", location="", shared=True):
    """A follow-me pool: jobs wait in the class and print on whichever member the user releases them at."""
    name = _q(name)
    members = [_q(m) for m in members]
    if not members:
        raise ValueError("a pool needs printers")
    try:
        cur = next((p for p in cmd_print_printers(self) if p["name"] == name), None)
    except Exception:
        cur = None
    for old in (cur or {}).get("members", []):
        if old not in members:
            _run(["lpadmin", "-p", old, "-r", name])
    for m in members:
        _run(["lpadmin", "-p", m, "-c", name])
    argv = ["lpadmin", "-p", name, "-o", f"printer-is-shared={'true' if shared else 'false'}",
            "-o", "job-hold-until-default=indefinite"]
    if info:
        argv += ["-D", str(info)[:120]]
    if location:
        argv += ["-L", str(location)[:120]]
    _run(argv)
    _run(["cupsenable", name])
    _run(["cupsaccept", name])
    return {"name": name, "members": members}


def cmd_print_modify(self, name, shared=None, accepting=None, enabled=None, info=None, location=None,
                     hold=None, guard=None):
    name = _q(name)
    argv = ["lpadmin", "-p", name]
    if shared is not None:
        argv += ["-o", f"printer-is-shared={'true' if shared else 'false'}"]
    if hold is not None:
        argv += ["-o", f"job-hold-until-default={'indefinite' if hold else 'no-hold'}"]
    if info is not None:
        argv += ["-D", str(info)[:120]]
    if location is not None:
        argv += ["-L", str(location)[:120]]
    if guard is not None:
        cur = next((p for p in cmd_print_printers(self) if p["name"] == name), None)
        if cur and not cur["is_class"]:
            if guard:
                _ensure_backend()
            argv += ["-v", ("ehs:" + cur["real_uri"]) if guard else cur["real_uri"]]
    if len(argv) > 3:
        _run(argv)
    if accepting is not None:
        _run(["cupsaccept" if accepting else "cupsreject", name])
    if enabled is not None:
        _run(["cupsenable" if enabled else "cupsdisable", name])
    return {"name": name}


def cmd_print_remove(self, name):
    _run(["lpadmin", "-x", _q(name)])
    return {"removed": name}


def cmd_print_jobs(self, which="not-completed", limit=500):
    if which not in ("not-completed", "completed", "all"):
        raise ValueError("which")
    return [_job_dict(j) for j in ipp.get_jobs(which=which, limit=int(limit))]


def cmd_print_inspect(self, job_id, analyse=True):
    """Count pages of every document in a job from the spool, with ink coverage when Ghostscript is there."""
    jid = _job(job_id)
    docs = []
    for f in spool_files(jid):
        try:
            docs.append(count_document(f, analyse=analyse))
        except OSError as exc:
            docs.append({"kind": "unknown", "pages": 1, "error": str(exc)})
    if not docs:
        return {"job_id": jid, "found": False, "pages": 0, "docs": []}
    pages = sum(d["pages"] for d in docs)
    known = [d for d in docs if d.get("colour_pages") is not None]
    colour = sum(d["colour_pages"] for d in known) if len(known) == len(docs) else None
    cov = [c for d in docs for c in (d.get("coverage") or [])]
    return {"job_id": jid, "found": True, "pages": pages, "colour_pages": colour, "docs": docs,
            "kinds": sorted({d["kind"] for d in docs}),
            "avg_coverage": round(sum(cov) / len(cov), 2) if cov else None,
            "bytes": sum(d.get("bytes", 0) for d in docs)}


def _set_options(jid, options):
    """Change job options while it is held (force duplex / grayscale, rename to show the PIN)."""
    attrs = []
    for k, v in (options or {}).items():
        if k == "sides" and v in ("one-sided", "two-sided-long-edge", "two-sided-short-edge"):
            attrs.append((ipp.KEYWORD, "sides", v))
        elif k == "print-color-mode" and v in ("monochrome", "color", "auto"):
            attrs.append((ipp.KEYWORD, "print-color-mode", v))
        elif k == "job-name":
            attrs.append((ipp.NAME, "job-name", str(v)[:200]))
        elif k == "copies":
            attrs.append((ipp.INTEGER, "copies", max(1, min(int(v), 999))))
    if attrs:
        ipp.job_op(ipp.SET_JOB_ATTRIBUTES, jid, job_attrs=attrs)


def cmd_print_release(self, job_id, options=None, move_to=None):
    _ensure_backend()
    jid = _job(job_id)
    if move_to:
        ipp.job_op(ipp.CUPS_MOVE_JOB, jid, job_attrs=[(ipp.URI, "job-printer-uri", ipp.printer_uri(_q(move_to)))])
    _set_options(jid, options)
    tok = RELEASE_DIR / str(jid)
    tok.write_text(str(int(time.time())))
    os.chmod(tok, 0o600)
    try:
        ipp.job_op(ipp.RELEASE_JOB, jid)
    except ipp.IPPError as exc:
        # already released / processing is fine; a job the backend re-held needs a restart of its hold
        if exc.status not in (0x040C, 0x0408):        # not-possible / not-found
            raise
        if exc.status == 0x0408:
            raise ValueError("job not found") from exc
    return {"released": jid}


def cmd_print_hold(self, job_id):
    jid = _job(job_id)
    (RELEASE_DIR / str(jid)).unlink(missing_ok=True)
    ipp.job_op(ipp.HOLD_JOB, jid)
    return {"held": jid}


def cmd_print_set(self, job_id, options):
    jid = _job(job_id)
    _set_options(jid, options)
    return {"job": jid}


def cmd_print_cancel(self, job_id, purge=False):
    jid = _job(job_id)
    extra = [(ipp.BOOLEAN, "purge-job", True)] if purge else None
    try:
        ipp.job_op(ipp.CANCEL_JOB, jid, extra=extra)
    except ipp.IPPError as exc:
        if exc.status not in (0x040C, 0x0408):
            raise
    (RELEASE_DIR / str(jid)).unlink(missing_ok=True)
    return {"canceled": jid}


def cmd_print_reprint(self, job_id):
    """Print a finished job again from the preserved spool file (no re-upload, no driver round trip)."""
    jid = _job(job_id)
    ipp.job_op(ipp.RESTART_JOB, jid)
    return {"restarted": jid}


def cmd_print_submit(self, path, queue, user="web", title="Upload", copies=1, sides="", color="", hold=True):
    """Queue an uploaded file (web / phone printing).  The file must be in the upload directory."""
    p = Path(path).resolve()
    if UPLOAD_DIR.resolve() not in p.parents or not p.is_file():
        raise ValueError("file is not in the upload area")
    argv = ["lp", "-d", _q(queue), "-U", re.sub(r"[^A-Za-z0-9_.@-]", "_", str(user))[:60] or "web",
            "-t", re.sub(r"[\x00-\x1f]", " ", str(title))[:120] or "Upload", "-n", str(max(1, min(int(copies), 999)))]
    if sides in ("one-sided", "two-sided-long-edge", "two-sided-short-edge"):
        argv += ["-o", f"sides={sides}"]
    if color in ("monochrome", "color"):
        argv += ["-o", f"print-color-mode={color}"]
    argv += ["-H", "indefinite" if hold else "immediate", str(p)]
    out = _run(argv)
    m = re.search(r"request id is \S+-(\d+)", out)
    if not m:
        raise RuntimeError(f"could not queue the file: {out.strip()}")
    return {"job_id": int(m.group(1))}


MARKET_USER = "ehs-market"          # jobs of "Print near you": the office print pipeline leaves them alone
RANGES_RE = re.compile(r"^\d{1,5}(-\d{1,5})?(,\d{1,5}(-\d{1,5})?){0,200}$")


def ranges_count(ranges, total):
    """How many pages "1-3,7" selects out of `total` (pages past the end don't count)."""
    seen = set()
    for part in str(ranges).split(","):
        a, _, b = part.partition("-")
        a, b = int(a), int(b or a)
        seen.update(range(max(1, min(a, b)), min(max(a, b), total) + 1))
    return len(seen)


def cmd_print_market_send(self, path, queue, title="Print", copies=1, color="monochrome", ranges="", max_pages=0):
    """Print near you: one customer file, straight to the hosted printer.  The uploaded file is deleted here —
    whatever happens; CUPS keeps its own copy only until the job is done (print_market_done purges it).
    `ranges` limits what prints to the pages that were ordered; `max_pages` refuses a file that would print more."""
    p = Path(path).resolve()
    if UPLOAD_DIR.resolve() not in p.parents or not p.is_file():
        raise ValueError("file is not in the upload area")        # before the try: a refused path is never deleted
    try:
        doc = count_document(p, analyse=False)
        if doc["kind"] not in ("pdf", "image", "text"):
            raise ValueError("This kind of file can't be printed — save it as PDF first.")
        if ranges and not RANGES_RE.match(str(ranges)):
            raise ValueError("invalid page selection")
        total = int(doc["pages"] or 1)
        will = ranges_count(ranges, total) if ranges and doc["kind"] == "pdf" else total
        if will < 1:
            raise ValueError("The file has fewer pages than the ones you chose.")
        if max_pages and will > int(max_pages):
            raise ValueError(f"This file would print {will} page(s) but {int(max_pages)} were ordered.")
        argv = ["lp", "-d", _q(queue), "-U", MARKET_USER,
                "-t", re.sub(r"[\x00-\x1f]", " ", str(title))[:120] or "Print", "-n", str(max(1, min(int(copies), 99))),
                "-o", "sides=one-sided", "-o", f"print-color-mode={'color' if color == 'color' else 'monochrome'}"]
        if ranges and doc["kind"] == "pdf":
            argv += ["-o", f"page-ranges={ranges}"]
        argv += ["-H", "indefinite", str(p)]
        out = _run(argv)
        m = re.search(r"request id is \S+-(\d+)", out)
        if not m:
            raise RuntimeError(f"could not queue the file: {out.strip()}")
        jid = int(m.group(1))
    finally:
        try:
            p.unlink()
        except OSError:
            pass
    cmd_print_release(self, jid)
    return {"job_id": jid, "pages": will, "kind": doc["kind"]}


def cmd_print_market_done(self, job_ids):
    """Where these jobs are; finished ones are purged from the print server (file and history)."""
    want = {int(j) for j in job_ids}
    out = {}
    for j in ipp.get_jobs(which="all", limit=2000):
        d = _job_dict(j)
        if int(d["id"]) in want:
            out[str(d["id"])] = {"state": d["state"], "message": d.get("message") or "",
                                 "printed": d.get("impressions_done") or 0}
    for jid in want:
        st = out.get(str(jid))
        if st is None:
            out[str(jid)] = {"state": "gone", "message": "", "printed": 0}
        elif st["state"] in ("completed", "canceled", "aborted"):
            try:
                cmd_print_cancel(self, jid, purge=True)
            except Exception:
                pass
    return out


def cmd_print_testpage(self, queue):
    q = _q(queue)
    src = "/usr/share/cups/data/testprint"
    if not Path(src).exists():
        raise ValueError("CUPS test page not installed")
    out = _run(["lp", "-d", q, "-t", "EasyHotSpot test page", "-H", "indefinite", src])
    m = re.search(r"request id is \S+-(\d+)", out)
    jid = int(m.group(1)) if m else 0
    if jid:
        cmd_print_release(self, jid)
    return {"job_id": jid}


def cmd_print_gc(self, days=7):
    """Forget release tokens of long-finished jobs."""
    cutoff, n = time.time() - int(days) * 86400, 0
    if RELEASE_DIR.exists():
        for f in RELEASE_DIR.iterdir():
            try:
                if f.stat().st_mtime < cutoff:
                    f.unlink()
                    n += 1
            except OSError:
                pass
    return {"removed": n}


COMMANDS = {k: v for k, v in dict(globals()).items() if k.startswith("cmd_print_")}
LOCK_FREE = set(k[4:] for k in COMMANDS)


# ================================================================ dry-run print server
class DryCups:
    """In-memory stand-in for CUPS when the agent runs with the recording runner (dev boxes, tests)."""

    def __init__(self):
        self.printers, self.jobs, self.next_id = {}, {}, 1

    def add_job(self, queue, user, host, title, pages=1, copies=1, colour=False, path=None):
        jid = self.next_id
        self.next_id += 1
        self.jobs[jid] = {"id": jid, "state": "held", "reasons": ["job-hold-until-specified"], "name": title,
                          "user": user, "host": host, "printer": queue, "created": int(time.time()),
                          "completed": None, "copies": copies, "sides": "one-sided",
                          "color_mode": "color" if colour else "monochrome", "media": "iso_a4_210x297mm",
                          "number_up": 1, "hold": "indefinite", "impressions": None, "impressions_done": 0,
                          "sheets_done": 0, "kbytes": 10, "formats": ["application/pdf"], "docs": 1, "message": "",
                          "_pages": pages, "_colour": pages if colour else 0, "_path": path}
        return jid

    def status(self):
        return {"running": True, "version": "dry-run", "backend": True, "gs": False, "pdfinfo": False, "lpadmin": True}

    def printers_(self):
        return list(self.printers.values())

    def discover(self, timeout=8):
        return {"devices": [{"uri": "ipp://192.0.2.50/ipp/print", "class": "network", "info": "Demo Laser (dry run)",
                             "make_and_model": "Demo Laser 4000"}]}

    def probe(self, host, port=None):
        return {"ok": True, "uri": f"ipp://{host}:631/ipp/print", "everywhere": True, "model": "Demo printer",
                "color": True, "duplex": True, "formats": ["application/pdf"]}

    def drivers(self, search="", limit=60):
        return {"drivers": [{"ppd": "everywhere", "name": "IPP Everywhere"}]}

    def add(self, name, uri, model="everywhere", info="", location="", shared=True, guard=True, hold=True, options=None):
        _q(name)
        real = uri[4:] if uri.startswith("ehs:") else uri
        self.printers[name] = {"name": name, "info": info, "location": location, "model": "Dry-run printer",
                               "state": "idle", "reasons": ["none"], "message": "", "device_uri": "ehs:" + real,
                               "real_uri": real, "guarded": guard, "accepting": True, "shared": shared, "queued": 0,
                               "color": True, "duplex": True, "hold_default": "indefinite",
                               "markers": [{"name": "Black toner", "level": 64, "color": "#000000", "type": "toner"}],
                               "is_class": False, "members": []}
        return {"name": name, "uri": "ehs:" + real}

    def class_(self, name, members, info="", location="", shared=True):
        self.add(name, "ipp://class", info=info, location=location, shared=shared)
        self.printers[name].update(is_class=True, members=list(members))
        return {"name": name, "members": members}

    def modify(self, name, **kw):
        p = self.printers.get(name)
        if p:
            for k in ("shared", "accepting", "info", "location"):
                if kw.get(k) is not None:
                    p[k] = kw[k]
        return {"name": name}

    def remove(self, name):
        self.printers.pop(name, None)
        return {"removed": name}

    def jobs_(self, which="not-completed", limit=500):
        done = ("completed", "canceled", "aborted")
        out = [{k: v for k, v in j.items() if not k.startswith("_")} for j in self.jobs.values()
               if which == "all" or (which == "completed") == (j["state"] in done)]
        return out[-int(limit):]

    def inspect(self, job_id, analyse=True):
        j = self.jobs.get(int(job_id))
        if not j:
            return {"job_id": job_id, "found": False, "pages": 0, "docs": []}
        if j.get("_path") and Path(j["_path"]).exists():
            d = count_document(j["_path"], analyse=analyse)
            return {"job_id": job_id, "found": True, "pages": d["pages"], "colour_pages": d.get("colour_pages"),
                    "docs": [d], "kinds": [d["kind"]], "avg_coverage": None, "bytes": d["bytes"]}
        return {"job_id": job_id, "found": True, "pages": j["_pages"], "colour_pages": j["_colour"],
                "docs": [{"kind": "pdf", "pages": j["_pages"]}], "kinds": ["pdf"], "avg_coverage": 4.8, "bytes": 1000}

    def release(self, job_id, options=None, move_to=None):
        j = self.jobs.get(int(job_id))
        if not j:
            raise ValueError("job not found")
        if move_to:
            j["printer"] = move_to
        self.set(job_id, options or {})
        j.update(state="completed", completed=int(time.time()), impressions_done=j["_pages"] * j["copies"])
        return {"released": job_id}

    def hold(self, job_id):
        self.jobs[int(job_id)]["state"] = "held"
        return {"held": job_id}

    def set(self, job_id, options):
        j = self.jobs[int(job_id)]
        if "sides" in options:
            j["sides"] = options["sides"]
        if "print-color-mode" in options:
            j["color_mode"] = options["print-color-mode"]
        if "job-name" in options:
            j["name"] = options["job-name"]
        return {"job": job_id}

    def cancel(self, job_id, purge=False):
        j = self.jobs.get(int(job_id))
        if j:
            j.update(state="canceled", completed=int(time.time()))
        return {"canceled": job_id}

    def reprint(self, job_id):
        return self.release(job_id)

    def submit(self, path, queue, user="web", title="Upload", copies=1, sides="", color="", hold=True):
        d = count_document(path, analyse=False)
        jid = self.add_job(queue, user, "localhost", title, pages=d["pages"], copies=int(copies),
                           colour=color == "color", path=path)
        return {"job_id": jid}

    def market_send(self, path, queue, title="Print", copies=1, color="monochrome", ranges="", max_pages=0):
        p = Path(path)
        try:
            d = count_document(p, analyse=False)
            total = int(d["pages"] or 1)
            will = ranges_count(ranges, total) if ranges and d["kind"] == "pdf" else total
            if will < 1:
                raise ValueError("The file has fewer pages than the ones you chose.")
            if max_pages and will > int(max_pages):
                raise ValueError(f"This file would print {will} page(s) but {int(max_pages)} were ordered.")
        finally:
            p.unlink(missing_ok=True)
        jid = self.add_job(queue, MARKET_USER, "localhost", title, pages=will, copies=int(copies), colour=color == "color")
        self.jobs[jid]["_ranges"] = ranges
        self.release(jid)
        return {"job_id": jid, "pages": will, "kind": d["kind"]}

    def market_done(self, job_ids):
        out = {}
        for jid in job_ids:
            j = self.jobs.pop(int(jid), None)
            out[str(jid)] = {"state": j["state"] if j else "gone", "message": "",
                             "printed": (j or {}).get("impressions_done", 0)}
        return out

    def testpage(self, queue):
        jid = self.add_job(queue, "root", "localhost", "EasyHotSpot test page")
        self.release(jid)
        return {"job_id": jid}

    def gc(self, days=7):
        return {"removed": 0}


def _wrap(name, fn):
    def run(self, **kw):
        from .core import RecordingRunner
        if isinstance(self.runner, RecordingRunner):
            if not hasattr(self, "_dry_cups"):
                self._dry_cups = DryCups()
            sub = name[len("cmd_print_"):]
            meth = {"printers": DryCups.printers_, "jobs": DryCups.jobs_, "class": DryCups.class_}.get(sub) \
                or getattr(DryCups, sub)
            return meth(self._dry_cups, **kw)
        return fn(self, **kw)
    run.__name__ = name
    return run


def attach(agent_cls):
    """Real CUPS, or DryCups when the agent runs with the recording runner."""
    for k, fn in COMMANDS.items():
        setattr(agent_cls, k, _wrap(k, fn))
