"""
Minimal IPP/2.0 client (RFC 8010/8011) — stdlib only.

Talks to the local CUPS over its unix socket (as root, using the CUPS local certificate for the
operations only @SYSTEM may do) and to network printers directly (supplies, capabilities).
"""
import http.client
import socket
import struct
from pathlib import Path

# operations
GET_PRINTER_ATTRIBUTES = 0x000B
GET_JOBS = 0x000A
GET_JOB_ATTRIBUTES = 0x0009
CANCEL_JOB = 0x0008
HOLD_JOB = 0x000C
RELEASE_JOB = 0x000D
RESTART_JOB = 0x000E
SET_JOB_ATTRIBUTES = 0x0014
CUPS_GET_PRINTERS = 0x4002
CUPS_MOVE_JOB = 0x400D

# delimiter tags
OPERATION, JOB, END, PRINTER, UNSUPPORTED = 0x01, 0x02, 0x03, 0x04, 0x05
# value tags
INTEGER, BOOLEAN, ENUM = 0x21, 0x22, 0x23
OCTET, DATETIME, RESOLUTION, RANGE = 0x30, 0x31, 0x32, 0x33
BEGCOL, TEXTLANG, NAMELANG, ENDCOL = 0x34, 0x35, 0x36, 0x37
TEXT, NAME, KEYWORD, URI, URISCHEME, CHARSET, LANG, MIME, MEMBER = 0x41, 0x42, 0x44, 0x45, 0x46, 0x47, 0x48, 0x49, 0x4A
NOVALUE = 0x13

JOB_STATES = {3: "pending", 4: "held", 5: "processing", 6: "stopped", 7: "canceled", 8: "aborted", 9: "completed"}
PRINTER_STATES = {3: "idle", 4: "printing", 5: "stopped"}
CUPS_SOCKET = "/run/cups/cups.sock"
CUPS_CERT = "/run/cups/certs/0"


class IPPError(RuntimeError):
    def __init__(self, status, message=""):
        self.status = status
        super().__init__(f"IPP status 0x{status:04x} {message}".strip())


# ------------------------------------------------------------------ encode
def _attr(tag, name, values):
    out = b""
    if not isinstance(values, (list, tuple)):
        values = [values]
    for i, v in enumerate(values):
        nm = name.encode() if i == 0 else b""
        if tag in (INTEGER, ENUM):
            val = struct.pack(">i", int(v))
        elif tag == BOOLEAN:
            val = b"\x01" if v else b"\x00"
        elif tag == NOVALUE:
            val = b""
        else:
            val = str(v).encode()
        out += struct.pack(">BH", tag, len(nm)) + nm + struct.pack(">H", len(val)) + val
    return out


def encode(op, attrs, job_attrs=None, request_id=1, user="root"):
    """attrs: list of (tag, name, value|[values]) in the operation group (charset/lang/user are added)."""
    body = struct.pack(">BBHI", 2, 0, op, request_id) + bytes([OPERATION])
    body += _attr(CHARSET, "attributes-charset", "utf-8")
    body += _attr(LANG, "attributes-natural-language", "en")
    for tag, name, value in attrs:
        body += _attr(tag, name, value)
    if user:
        body += _attr(NAME, "requesting-user-name", user)
    if job_attrs:
        body += bytes([JOB])
        for tag, name, value in job_attrs:
            body += _attr(tag, name, value)
    return body + bytes([END])


# ------------------------------------------------------------------ decode
def _value(tag, raw):
    if tag in (INTEGER, ENUM):
        return struct.unpack(">i", raw)[0] if len(raw) == 4 else None
    if tag == BOOLEAN:
        return raw[:1] == b"\x01"
    if tag == RANGE and len(raw) == 8:
        return struct.unpack(">ii", raw)
    if tag == RESOLUTION and len(raw) == 9:
        x, y, u = struct.unpack(">iib", raw)
        return (x, y, u)
    if tag == DATETIME:
        return raw.hex()
    if tag in (TEXTLANG, NAMELANG):
        try:
            ln = struct.unpack(">H", raw[:2])[0]
            tl = struct.unpack(">H", raw[2 + ln:4 + ln])[0]
            return raw[4 + ln:4 + ln + tl].decode("utf-8", "replace")
        except struct.error:
            return raw.decode("utf-8", "replace")
    if tag < 0x20:
        return None
    return raw.decode("utf-8", "replace")


def decode(data):
    """→ (status, [ {"group": tag, "attrs": {name: value | [values]}} ])"""
    if len(data) < 8:
        raise IPPError(0x0500, "short IPP response")
    _, _, status, _ = struct.unpack(">BBHI", data[:8])
    pos, groups, cur, last = 8, [], None, None

    def store(target, name, value, additional):
        if additional and name in target:
            if not isinstance(target[name], list):
                target[name] = [target[name]]
            target[name].append(value)
        else:
            target[name] = value

    stack = []           # open collections: [ [dict, member_name, attr_name, additional] ]
    while pos < len(data):
        tag = data[pos]
        pos += 1
        if tag <= 0x0F:
            if tag == END:
                break
            cur = {"group": tag, "attrs": {}}
            groups.append(cur)
            continue
        nlen = struct.unpack(">H", data[pos:pos + 2])[0]
        name = data[pos + 2:pos + 2 + nlen].decode("utf-8", "replace")
        pos += 2 + nlen
        vlen = struct.unpack(">H", data[pos:pos + 2])[0]
        raw = data[pos + 2:pos + 2 + vlen]
        pos += 2 + vlen
        if stack:
            col = stack[-1]
            if tag == ENDCOL:
                done, _, aname, additional = stack.pop()
                if stack:
                    store(stack[-1][0], aname, done, additional)
                elif cur is not None:
                    store(cur["attrs"], aname, done, additional)
                continue
            if tag == MEMBER:
                col[1] = raw.decode("utf-8", "replace")
                continue
            if tag == BEGCOL:
                stack.append([{}, None, col[1], col[1] in col[0]])
                continue
            if col[1]:
                store(col[0], col[1], _value(tag, raw), col[1] in col[0])
            continue
        if cur is None:
            continue
        additional = nlen == 0
        if not additional:
            last = name
        if tag == BEGCOL:
            stack.append([{}, None, last, additional])
            continue
        store(cur["attrs"], last, _value(tag, raw), additional)
    return status, groups


# ------------------------------------------------------------------ transport
class _UnixHTTP(http.client.HTTPConnection):
    def __init__(self, path, timeout=10):
        super().__init__("localhost", timeout=timeout)
        self._path = path

    def connect(self):
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.settimeout(self.timeout)
        s.connect(self._path)
        self.sock = s


def _post(conn, resource, body, headers):
    conn.request("POST", resource, body=body, headers=headers)
    r = conn.getresponse()
    return r.status, r.read(), r.getheader("WWW-Authenticate", "")


def call(op, attrs, resource="/", job_attrs=None, uri=None, socket_path=CUPS_SOCKET, timeout=10, user="root"):
    """One IPP request.  uri=None → local CUPS (unix socket); else http(s)://host:port/path of a printer."""
    body = encode(op, attrs, job_attrs, user=user)
    headers = {"Content-Type": "application/ipp"}
    if uri:
        scheme, rest = uri.split("://", 1)
        hostport, _, path = rest.partition("/")
        host, _, port = hostport.rpartition(":") if hostport.count(":") == 1 else (hostport, "", "")
        port = int(port or 631)
        if scheme in ("ipps", "https"):
            import ssl
            ctx = ssl.create_default_context()
            ctx.check_hostname, ctx.verify_mode = False, ssl.CERT_NONE   # printers ship self-signed certs
            conn = http.client.HTTPSConnection(host, port, timeout=timeout, context=ctx)
        else:
            conn = http.client.HTTPConnection(host, port, timeout=timeout)
        resource = "/" + path
    else:
        conn = _UnixHTTP(socket_path, timeout)
    try:
        status, data, auth = _post(conn, resource, body, headers)
        if status == 401 and not uri:
            cert = Path(CUPS_CERT)
            if cert.exists():          # root may use the CUPS local certificate for @SYSTEM operations
                conn.close()
                conn = _UnixHTTP(socket_path, timeout)
                headers["Authorization"] = "Local " + cert.read_text().strip()
                status, data, auth = _post(conn, resource, body, headers)
        if status != 200:
            raise IPPError(0x0500, f"HTTP {status}")
    finally:
        conn.close()
    st, groups = decode(data)
    if st >= 0x0400:
        msg = ""
        for g in groups:
            if g["group"] == OPERATION:
                msg = g["attrs"].get("status-message", "")
        raise IPPError(st, msg)
    return st, groups


def objects(groups, kind):
    return [g["attrs"] for g in groups if g["group"] == kind]


# ------------------------------------------------------------------ helpers
def job_uri(job_id):
    return f"ipp://localhost/jobs/{int(job_id)}"


def printer_uri(name):
    return f"ipp://localhost/printers/{name}"


def get_printers(attrs=None, **kw):
    req = [(KEYWORD, "requested-attributes", attrs or ["all"])]
    _, groups = call(CUPS_GET_PRINTERS, req, **kw)
    return objects(groups, PRINTER)


JOB_ATTRS = ["job-id", "job-state", "job-state-reasons", "job-name", "job-originating-user-name",
             "job-originating-host-name", "job-printer-uri", "time-at-creation", "time-at-completed",
             "copies", "sides", "print-color-mode", "media", "number-up", "job-hold-until",
             "job-impressions", "job-impressions-completed", "job-media-sheets-completed", "job-k-octets",
             "document-format-supplied", "job-printer-state-message", "number-of-documents",
             "job-account-id", "job-accounting-user-id", "job-billing"]


def get_jobs(which="not-completed", limit=500, printer=None, **kw):
    req = [(URI, "printer-uri", printer_uri(printer) if printer else "ipp://localhost/"),
           (KEYWORD, "which-jobs", which), (BOOLEAN, "my-jobs", False),
           (INTEGER, "limit", limit), (KEYWORD, "requested-attributes", JOB_ATTRS)]
    _, groups = call(GET_JOBS, req, **kw)
    return objects(groups, JOB)


def job_op(op, job_id, job_attrs=None, extra=None, **kw):
    req = [(URI, "job-uri", job_uri(job_id))] + list(extra or [])
    return call(op, req, resource="/jobs", job_attrs=job_attrs, **kw)


def printer_attributes(uri, attrs=None, timeout=6):
    """Ask a network printer directly (capabilities, supplies)."""
    req = [(URI, "printer-uri", uri), (KEYWORD, "requested-attributes", attrs or ["all", "media-col-database"][:1])]
    _, groups = call(GET_PRINTER_ATTRIBUTES, req, uri=uri.replace("ipps://", "https://").replace("ipp://", "http://"),
                     timeout=timeout, user="ehs")
    found = objects(groups, PRINTER)
    return found[0] if found else {}
