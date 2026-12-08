"""
Live pages: the server half of static/js/ehs-live.js.

A page marks the parts that change with ``data-live="key"``. While it is open, the browser asks for the
same URL again every few seconds with the header ``X-EHS-Live: key,key``. The view runs exactly as for a
normal visit (same permissions, filters, pagination), then ``LiveMiddleware`` cuts the answer down to
just those regions, so a refresh costs a few kilobytes instead of the whole page and the browser morphs
the differences in place.

Nothing else needs to change in a view. Templates can test ``request.ehs_live`` to skip work that only
matters on a real visit (base.html uses it so a background refresh never swallows a flash message), and a
message a view adds during a refresh is dropped, since nobody sees that render.
"""
import re
from html.parser import HTMLParser

VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "track", "wbr"}
MAX_KEYS = 40
# a region whose root only parses inside a parent (a <tbody> on its own is dropped by the HTML parser)
CONTEXT = {"tbody": ("<table>", "</table>"), "thead": ("<table>", "</table>"), "tfoot": ("<table>", "</table>"),
           "tr": ("<table><tbody>", "</tbody></table>"), "td": ("<table><tbody><tr>", "</tr></tbody></table>"),
           "th": ("<table><tbody><tr>", "</tr></tbody></table>"), "li": ("<ul>", "</ul>"),
           "option": ("<select>", "</select>"), "optgroup": ("<select>", "</select>")}


class _RegionFinder(HTMLParser):
    """Finds where each wanted ``data-live`` element starts and ends in the raw HTML.

    Only the tag name of a region's root is counted while it is open, so unclosed <p>/<li> elsewhere do
    not matter; <script>/<style> bodies are opaque to the parser, so markup inside them is ignored."""

    def __init__(self, html, keys):
        super().__init__(convert_charrefs=False)
        self.html, self.keys = html, set(keys)
        self.open, self.spans = [], {}
        self._lines = [0] + [m.end() for m in re.finditer("\n", html)]

    def _pos(self):
        line, col = self.getpos()
        return self._lines[line - 1] + col

    def handle_starttag(self, tag, attrs):
        if tag in VOID:
            return
        for o in self.open:
            if o[1] == tag:
                o[2] += 1
        key = dict(attrs).get("data-live")
        if key in self.keys and key not in self.spans and all(o[0] != key for o in self.open):
            self.open.append([key, tag, 1, self._pos()])

    def handle_endtag(self, tag):
        for o in list(self.open):
            if o[1] != tag:
                continue
            o[2] -= 1
            if o[2] == 0:
                start = self._pos()
                end = self.html.find(">", start)
                self.spans[o[0]] = (o[3], (end + 1) if end != -1 else len(self.html), o[1])
                self.open.remove(o)


def _find(html, keys):
    keys = [k for k in keys if k][:MAX_KEYS]
    if not keys or "data-live" not in html:
        return []
    finder = _RegionFinder(html, keys)
    try:
        finder.feed(html)
        finder.close()
    except Exception:  # a page the parser chokes on is sent whole; the browser copes
        return []
    return [(k, html[a:b], tag) for k, (a, b, tag) in sorted(finder.spans.items(), key=lambda kv: kv[1][0])]


def extract_regions(html, keys):
    """The outer HTML of each region whose key is in ``keys``, in page order ({} when none is found)."""
    return {k: part for k, part, _ in _find(html, keys)}


def region_document(html, keys):
    """A small HTML document holding just the wanted regions, each where the HTML parser will keep it
    (table parts inside a table, list items inside a list). Returns (document, keys found)."""
    found = _find(html, keys)
    if not found:
        return None, []
    body = "\n".join(CONTEXT.get(tag, ("", ""))[0] + part + CONTEXT.get(tag, ("", ""))[1] for _, part, tag in found)
    return "<!doctype html><html><body>" + body + "</body></html>", [k for k, _, _ in found]


def wanted_keys(request):
    raw = request.headers.get("X-EHS-Live", "")
    return [k.strip() for k in raw.split(",") if k.strip()][:MAX_KEYS]


class LiveMiddleware:
    """Answer a live refresh with only the regions it asked for, and never let it be cached."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        keys = wanted_keys(request) if request.method == "GET" else []
        request.ehs_live = bool(keys)
        response = self.get_response(request)
        if not keys:
            return response
        # Nobody reads a background render, so a flash message it added ("Welcome! Run the setup wizard…") would
        # only pile up for the next real page. Messages waiting from an earlier form post stay: base.html does not
        # show (and so does not use up) messages on a live refresh.
        queued = getattr(getattr(request, "_messages", None), "_queued_messages", None)
        if isinstance(queued, list):
            queued.clear()
        response["Cache-Control"] = "no-store"
        response["Vary"] = ", ".join(filter(None, [response.get("Vary"), "X-EHS-Live"]))
        if (response.status_code != 200 or getattr(response, "streaming", False)
                or not response.get("Content-Type", "").startswith("text/html")):
            return response
        html = response.content.decode(response.charset or "utf-8", errors="replace")
        doc, found = region_document(html, keys)
        if not doc:
            return response
        response.content = doc.encode(response.charset or "utf-8")
        response["X-EHS-Live-Regions"] = ",".join(found)
        if response.has_header("Content-Length"):
            response["Content-Length"] = str(len(response.content))
        return response
