"""
Virtual IPP Everywhere printers — for testing the EasyHotSpot print server without paper.

    python -m ehs_sim printers --count 3 --port 8631

Each printer answers like a real driverless printer (AirPrint / IPP Everywhere / Mopria): capabilities,
supplies that slowly run out, jobs that "print" at a configurable speed.  Received documents are kept
(or discarded with --discard) and every job is logged, so tests can check exactly what reached the printer.
Stdlib only, IPv4 only (works where ippeveprinter cannot: no Avahi, no IPv6).
"""
import json
import os
import socketserver
import struct
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

INTEGER, BOOLEAN, ENUM, RESOLUTION, RANGE = 0x21, 0x22, 0x23, 0x32, 0x33
TEXT, NAME, KEYWORD, URI, CHARSET, LANG, MIME = 0x41, 0x42, 0x44, 0x45, 0x47, 0x48, 0x49
BEGCOL, ENDCOL, MEMBER, NOVALUE = 0x34, 0x37, 0x4A, 0x13


def _enc(tag, name, values):
    out = b""
    for i, v in enumerate(values if isinstance(values, list) else [values]):
        nm = name.encode() if i == 0 else b""
        if tag in (INTEGER, ENUM):
            val = struct.pack(">i", int(v))
        elif tag == BOOLEAN:
            val = b"\x01" if v else b"\x00"
        elif tag == RESOLUTION:
            val = struct.pack(">iib", v[0], v[1], 3)
        elif tag == RANGE:
            val = struct.pack(">ii", v[0], v[1])
        elif tag == BEGCOL:
            out += struct.pack(">BH", BEGCOL, len(nm)) + nm + b"\x00\x00"
            for mname, (mtag, mval) in v.items():
                out += struct.pack(">BH", MEMBER, 0) + struct.pack(">H", len(mname)) + mname.encode()
                out += _enc(mtag, "", mval)
            out += struct.pack(">BHH", ENDCOL, 0, 0)
            continue
        else:
            val = str(v).encode()
        out += struct.pack(">BH", tag, len(nm)) + nm + struct.pack(">H", len(val)) + val
    return out


def _parse(data):
    """→ (op, request_id, {name: value}, offset_of_document)"""
    op, rid = struct.unpack(">HI", data[2:8])
    pos, attrs, last = 8, {}, None
    while pos < len(data):
        tag = data[pos]
        pos += 1
        if tag == 0x03:
            break
        if tag <= 0x0F:
            continue
        nl = struct.unpack(">H", data[pos:pos + 2])[0]
        name = data[pos + 2:pos + 2 + nl].decode()
        pos += 2 + nl
        vl = struct.unpack(">H", data[pos:pos + 2])[0]
        raw = data[pos + 2:pos + 2 + vl]
        pos += 2 + vl
        if tag in (INTEGER, ENUM) and len(raw) == 4:
            v = struct.unpack(">i", raw)[0]
        elif tag == BOOLEAN:
            v = raw == b"\x01"
        else:
            v = raw.decode("utf-8", "replace")
        if nl:
            last = name
            attrs[name] = v
        elif last:
            attrs[last] = (attrs[last] if isinstance(attrs[last], list) else [attrs[last]]) + [v]
    return op, rid, attrs, pos


A4, LETTER = (21000, 29700), (21590, 27940)


class Printer:
    def __init__(self, name, port, colour=True, duplex=True, ppm=30, spool=None, discard=False, model=None):
        self.name, self.port, self.colour, self.duplex, self.ppm = name, port, colour, duplex, ppm
        self.model = model or f"EasyHotSpot Virtual {'Colour ' if colour else ''}Laser"
        self.spool, self.discard = spool, discard
        self.jobs, self.next_id, self.lock = {}, 1, threading.Lock()
        self.toner = {"black": 81, "cyan": 63, "magenta": 58, "yellow": 70} if colour else {"black": 77}
        self.pages_printed = 0
        self.state = 3
        self.log = []

    # -------------------------------------------------------------- attributes
    def attributes(self, host):
        uri = f"ipp://{host}:{self.port}/ipp/print"
        fmts = ["application/pdf", "image/pwg-raster", "image/urf", "image/jpeg", "application/octet-stream"]
        media = ["iso_a4_210x297mm", "na_letter_8.5x11in", "iso_a5_148x210mm"]
        cols = [{"media-size": (BEGCOL, [{"x-dimension": (INTEGER, w), "y-dimension": (INTEGER, h)}]),
                 "media-top-margin": (INTEGER, 423), "media-bottom-margin": (INTEGER, 423),
                 "media-left-margin": (INTEGER, 423), "media-right-margin": (INTEGER, 423),
                 "media-source": (KEYWORD, "main"), "media-type": (KEYWORD, "stationery")}
                for (w, h) in (A4, LETTER, (14800, 21000))]
        a = []
        add = lambda t, n, v: a.append(_enc(t, n, v))     # noqa: E731
        add(URI, "printer-uri-supported", uri)
        add(KEYWORD, "uri-security-supported", "none")
        add(KEYWORD, "uri-authentication-supported", "none")
        add(NAME, "printer-name", self.name)
        add(TEXT, "printer-info", self.name)
        add(TEXT, "printer-location", "EasyHotSpot Lab")
        add(TEXT, "printer-make-and-model", self.model)
        add(ENUM, "printer-state", self.state)
        add(KEYWORD, "printer-state-reasons", "none" if min(self.toner.values()) > 10 else "toner-low-report")
        add(BOOLEAN, "printer-is-accepting-jobs", True)
        add(KEYWORD, "ipp-versions-supported", ["1.1", "2.0"])
        add(ENUM, "operations-supported", [0x0002, 0x0004, 0x0005, 0x0006, 0x0008, 0x0009, 0x000A, 0x000B])
        add(CHARSET, "charset-configured", "utf-8")
        add(CHARSET, "charset-supported", "utf-8")
        add(LANG, "natural-language-configured", "en")
        add(LANG, "generated-natural-language-supported", "en")
        add(MIME, "document-format-default", "application/octet-stream")
        add(MIME, "document-format-supported", fmts)
        add(KEYWORD, "compression-supported", "none")
        add(BOOLEAN, "color-supported", self.colour)
        add(KEYWORD, "print-color-mode-default", "color" if self.colour else "monochrome")
        add(KEYWORD, "print-color-mode-supported", ["auto", "monochrome", "color"] if self.colour else ["monochrome"])
        add(KEYWORD, "sides-default", "one-sided")
        add(KEYWORD, "sides-supported", ["one-sided", "two-sided-long-edge", "two-sided-short-edge"] if self.duplex else ["one-sided"])
        add(KEYWORD, "media-default", media[0])
        add(KEYWORD, "media-supported", media)
        add(KEYWORD, "media-ready", media[0])
        add(BEGCOL, "media-col-default", cols[0])
        add(BEGCOL, "media-col-database", cols)
        add(BEGCOL, "media-col-ready", cols[0])
        add(KEYWORD, "media-source-supported", "main")
        add(KEYWORD, "media-type-supported", "stationery")
        add(INTEGER, "media-top-margin-supported", 423)
        add(INTEGER, "media-bottom-margin-supported", 423)
        add(INTEGER, "media-left-margin-supported", 423)
        add(INTEGER, "media-right-margin-supported", 423)
        add(KEYWORD, "media-col-supported", ["media-size", "media-margins", "media-source", "media-type"])
        add(ENUM, "print-quality-default", 4)
        add(ENUM, "print-quality-supported", [3, 4, 5])
        add(RESOLUTION, "printer-resolution-default", (300, 300))
        add(RESOLUTION, "printer-resolution-supported", [(300, 300), (600, 600)])
        add(RESOLUTION, "pwg-raster-document-resolution-supported", [(300, 300), (600, 600)])
        add(KEYWORD, "pwg-raster-document-type-supported", ["black_1", "sgray_8"] + (["srgb_8"] if self.colour else []))
        add(KEYWORD, "pwg-raster-document-sheet-back", "normal")
        add(KEYWORD, "urf-supported", ["V1.4", "CP1", "W8", "RS300-600", "DM1", "IS1", "MT1"] + (["SRGB24"] if self.colour else []))
        add(RANGE, "copies-supported", (1, 999))
        add(INTEGER, "copies-default", 1)
        add(KEYWORD, "job-creation-attributes-supported", ["copies", "media", "media-col", "sides", "print-color-mode",
                                                            "print-quality", "printer-resolution"])
        add(KEYWORD, "pdl-override-supported", "attempted")
        add(INTEGER, "queued-job-count", sum(1 for j in self.jobs.values() if j["state"] in (3, 5)))
        add(INTEGER, "printer-up-time", int(time.time()))
        add(TEXT, "printer-uuid", f"urn:uuid:00000000-0000-4000-8000-{self.port:012d}")
        names = [f"{c.title()} toner" for c in self.toner]
        colours = {"black": "#000000", "cyan": "#00FFFF", "magenta": "#FF00FF", "yellow": "#FFFF00"}
        add(NAME, "marker-names", names)
        add(NAME, "marker-colors", [colours[c] for c in self.toner])
        add(KEYWORD, "marker-types", ["toner"] * len(names))
        add(INTEGER, "marker-levels", list(self.toner.values()))
        add(INTEGER, "marker-low-levels", [10] * len(names))
        add(INTEGER, "marker-high-levels", [100] * len(names))
        return b"".join(a)

    # -------------------------------------------------------------- jobs
    def take_job(self, attrs, doc):
        with self.lock:
            jid = self.next_id
            self.next_id += 1
            job = {"id": jid, "state": 5, "name": attrs.get("job-name", "untitled"),
                   "user": attrs.get("requesting-user-name", ""), "format": attrs.get("document-format", ""),
                   "bytes": len(doc), "copies": attrs.get("copies", 1), "sides": attrs.get("sides", "one-sided"),
                   "color": attrs.get("print-color-mode", ""), "received": time.time()}
            self.jobs[jid] = job
        if self.spool and not self.discard:
            os.makedirs(self.spool, exist_ok=True)
            with open(os.path.join(self.spool, f"{self.name}-{jid}.bin"), "wb") as fh:
                fh.write(doc)
        pages = max(1, doc.count(b"/Type /Page") - doc.count(b"/Type /Pages")) if doc.startswith(b"%PDF") else 1
        if doc.startswith(b"RaS2"):
            pages = max(1, doc.count(b"PwgRaster"))
        if doc.startswith(b"UNIRAST") and len(doc) >= 12:
            pages = struct.unpack(">I", doc[8:12])[0]
        job["pages"] = pages

        def finish():
            time.sleep(min(10.0, pages * 60.0 / max(self.ppm, 1)))
            with self.lock:
                job["state"] = 9
                self.pages_printed += pages
                for c in self.toner:
                    self.toner[c] = max(0, self.toner[c] - (1 if self.pages_printed % 25 == 0 else 0))
            self.log.append({k: v for k, v in job.items()})
            if self.spool:
                with open(os.path.join(self.spool, "jobs.jsonl"), "a") as fh:
                    fh.write(json.dumps({"printer": self.name, **job}) + "\n")
        threading.Thread(target=finish, daemon=True).start()
        return job


def make_handler(printer):
    class H(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *a):
            pass

        def do_POST(self):
            n = int(self.headers.get("Content-Length") or 0)
            if n:
                data = self.rfile.read(n)
            else:                                   # chunked (CUPS streams documents)
                data = b""
                while True:
                    size = int(self.rfile.readline().strip() or b"0", 16)
                    if size == 0:
                        self.rfile.readline()
                        break
                    data += self.rfile.read(size)
                    self.rfile.readline()
            op, rid, attrs, pos = _parse(data)
            host = (self.headers.get("Host") or "127.0.0.1").split(":")[0]
            status, groups = 0x0000, b""
            if op == 0x000B:                                   # Get-Printer-Attributes
                groups = b"\x04" + printer.attributes(host)
            elif op in (0x0004,):                              # Validate-Job
                pass
            elif op == 0x0002:                                 # Print-Job
                job = printer.take_job(attrs, data[pos:])
                groups = b"\x02" + _enc(INTEGER, "job-id", job["id"]) + _enc(ENUM, "job-state", job["state"]) \
                    + _enc(URI, "job-uri", f"ipp://{host}:{printer.port}/ipp/print/{job['id']}") \
                    + _enc(KEYWORD, "job-state-reasons", "job-printing")
            elif op == 0x0005:                                 # Create-Job
                with printer.lock:
                    jid = printer.next_id
                    printer.next_id += 1
                    printer.jobs[jid] = {"id": jid, "state": 3, "pending": attrs}
                groups = b"\x02" + _enc(INTEGER, "job-id", jid) + _enc(ENUM, "job-state", 3) \
                    + _enc(URI, "job-uri", f"ipp://{host}:{printer.port}/ipp/print/{jid}")
            elif op == 0x0006:                                 # Send-Document
                pend = printer.jobs.pop(int(attrs.get("job-id", 0)), None)
                merged = {**(pend or {}).get("pending", {}), **attrs}
                job = printer.take_job(merged, data[pos:])
                groups = b"\x02" + _enc(INTEGER, "job-id", job["id"]) + _enc(ENUM, "job-state", job["state"])
            elif op in (0x0009, 0x000A):                       # Get-Job-Attributes / Get-Jobs
                ids = [int(attrs["job-id"])] if op == 0x0009 and "job-id" in attrs else list(printer.jobs)[-50:]
                for jid in ids:
                    j = printer.jobs.get(jid)
                    if j:
                        groups += b"\x02" + _enc(INTEGER, "job-id", jid) + _enc(ENUM, "job-state", j["state"]) \
                            + _enc(KEYWORD, "job-state-reasons", "job-completed-successfully" if j["state"] == 9 else "none") \
                            + _enc(INTEGER, "job-impressions-completed", j.get("pages", 0) if j["state"] == 9 else 0)
                if op == 0x0009 and not groups:
                    status = 0x0406
            elif op == 0x0008:                                 # Cancel-Job
                j = printer.jobs.get(int(attrs.get("job-id", 0)))
                if j:
                    j["state"] = 7
            else:
                status = 0x0501
            body = struct.pack(">BBHI", 2, 0, status, rid) + b"\x01" + _enc(CHARSET, "attributes-charset", "utf-8") \
                + _enc(LANG, "attributes-natural-language", "en") + groups + b"\x03"
            self.send_response(200)
            self.send_header("Content-Type", "application/ipp")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            body = json.dumps({"name": printer.name, "pages_printed": printer.pages_printed, "toner": printer.toner,
                               "jobs": printer.log[-100:]}, indent=1).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
    return H


def serve(count=1, port=8631, bind="0.0.0.0", spool=None, discard=False, mono_every=2, ppm=30):
    servers = []
    for i in range(count):
        colour = (i % mono_every) != 0 if mono_every else True
        p = Printer(f"Virtual-{'Colour' if colour else 'Mono'}-{i + 1}", port + i, colour=colour, spool=spool,
                    discard=discard, ppm=ppm)
        srv = ThreadingHTTPServer((bind, port + i), make_handler(p))
        srv.daemon_threads = True
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        servers.append((p, srv))
        print(f"  {p.name:22s} ipp://{bind if bind != '0.0.0.0' else 'THIS-PC'}:{port + i}/ipp/print"
              f"   (status: http://…:{port + i}/)", flush=True)
    return servers


def main(argv=None):
    import argparse
    ap = argparse.ArgumentParser(prog="ehs-sim printers", description=__doc__.split("\n\n")[0])
    ap.add_argument("--count", type=int, default=2)
    ap.add_argument("--port", type=int, default=8631)
    ap.add_argument("--bind", default="0.0.0.0")
    ap.add_argument("--spool", default=None, help="keep received documents here")
    ap.add_argument("--discard", action="store_true")
    ap.add_argument("--ppm", type=int, default=30, help="pages per minute")
    a = ap.parse_args(argv)
    print("EasyHotSpot virtual printers (Ctrl-C to stop):")
    serve(a.count, a.port, a.bind, a.spool, a.discard, ppm=a.ppm)
    try:
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        return 0


if __name__ == "__main__":
    sys.exit(main())


# ------------------------------------------------------------------ print storm (load test the print server)
def tiny_pdf(pages=1, colour_every=0, title="EasyHotSpot Lab"):
    """A valid multi-page PDF without any library: page n is coloured when colour_every divides n."""
    objs = ["<< /Type /Catalog /Pages 2 0 R >>", None, "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    kids = []
    for n in range(1, pages + 1):
        rgb = "0.85 0.1 0.1 rg" if colour_every and n % colour_every == 0 else "0 0 0 rg"
        text = f"BT /F1 24 Tf 72 720 Td ({title} - page {n}) Tj ET {rgb} 72 500 200 120 re f"
        objs.append(f"<< /Length {len(text)} >>\nstream\n{text}\nendstream")
        objs.append(f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Contents {len(objs)} 0 R "
                    f"/Resources << /Font << /F1 3 0 R >> >> >>")
        kids.append(f"{len(objs)} 0 R")
    objs[1] = f"<< /Type /Pages /Kids [{' '.join(kids)}] /Count {pages} >>"
    out, offs = b"%PDF-1.4\n", []
    for i, o in enumerate(objs, 1):
        offs.append(len(out))
        out += f"{i} 0 obj\n{o}\nendobj\n".encode()
    xref = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode()
    out += "".join(f"{x:010d} 00000 n \n" for x in offs).encode()
    out += f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return out


def print_job(box, queue, user, doc, title, copies=1, sides="one-sided", colour=True, port=631, timeout=20):
    import http.client
    body = struct.pack(">BBHI", 2, 0, 0x0002, 1) + b"\x01" + _enc(CHARSET, "attributes-charset", "utf-8") \
        + _enc(LANG, "attributes-natural-language", "en") \
        + _enc(URI, "printer-uri", f"ipp://{box}:{port}/printers/{queue}") \
        + _enc(NAME, "requesting-user-name", user) + _enc(NAME, "job-name", title) \
        + _enc(MIME, "document-format", "application/pdf") \
        + b"\x02" + _enc(INTEGER, "copies", copies) + _enc(KEYWORD, "sides", sides) \
        + _enc(KEYWORD, "print-color-mode", "color" if colour else "monochrome") + b"\x03" + doc
    c = http.client.HTTPConnection(box, port, timeout=timeout)
    c.request("POST", f"/printers/{queue}", body=body, headers={"Content-Type": "application/ipp"})
    r = c.getresponse()
    data = r.read()
    c.close()
    return r.status, struct.unpack(">H", data[2:4])[0] if len(data) >= 4 else None


def storm(argv=None):
    """ehs-sim printstorm --box 10.0.0.1 --queue finance --users 40 --jobs 300: many people printing at once."""
    import argparse
    import random
    from concurrent.futures import ThreadPoolExecutor
    ap = argparse.ArgumentParser(prog="ehs-sim printstorm")
    ap.add_argument("--box", required=True, help="EasyHotSpot address")
    ap.add_argument("--queue", action="append", required=True, help="queue name (repeat for several)")
    ap.add_argument("--users", type=int, default=20)
    ap.add_argument("--jobs", type=int, default=100)
    ap.add_argument("--parallel", type=int, default=8)
    ap.add_argument("--max-pages", type=int, default=12)
    a = ap.parse_args(argv)
    names = ["awa", "musa", "fatou", "lamin", "isatou", "ebrima", "mariama", "ousman", "binta", "modou", "kaddy",
             "sainabou", "alieu", "haddy", "pa", "yusupha", "ndey", "omar", "jainaba", "momodou"]
    users = [f"{random.choice(names)}{i}" for i in range(a.users)]
    docs = ["Budget", "Minutes", "Invoice", "Report", "Contract", "Timesheet", "Memo", "Payslip", "Photo", "Slides"]
    stats = {"ok": 0, "fail": 0, "pages": 0}

    def one(i):
        pages = random.choice([1, 1, 1, 2, 2, 3, 4, 6, random.randint(1, a.max_pages)])
        doc = tiny_pdf(pages, colour_every=random.choice([0, 0, 0, 2, 3]), title=random.choice(docs))
        try:
            st, ipp_st = print_job(a.box, random.choice(a.queue), random.choice(users), doc,
                                   f"{random.choice(docs)} {i}.pdf", copies=random.choice([1, 1, 1, 2]),
                                   sides=random.choice(["one-sided", "two-sided-long-edge"]))
            ok = st == 200 and ipp_st is not None and ipp_st < 0x0400
        except OSError:
            ok = False
        stats["ok" if ok else "fail"] += 1
        stats["pages"] += pages if ok else 0
    t0 = time.time()
    with ThreadPoolExecutor(a.parallel) as ex:
        list(ex.map(one, range(a.jobs)))
    dt = time.time() - t0
    print(f"  sent {stats['ok']} jobs ({stats['pages']} pages) from {a.users} people in {dt:.2f} s "
          f"— {stats['ok'] / max(dt, 0.01):.1f} jobs/s, {stats['fail']} failed")
    return 0 if not stats["fail"] else 1
