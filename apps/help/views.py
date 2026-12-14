"""Help: the manual's pages, search, the Help panel's tips for the page you are on, and the PDF."""
from django.http import FileResponse, Http404, JsonResponse
from django.shortcuts import render
from django.template.loader import render_to_string
from django.urls import path
from django.views import View

from . import changes
from . import manual as man
from . import search

SUGGEST = ["Make a batch of vouchers", "Change a plan's price", "Add a second internet link", "Connect a MikroTik",
           "Customers don't see the login page", "Block an attacker", "Back up the box", "Forgot the password"]


def _ways():
    return render_to_string("help/_ways.html")


def _ways_link():
    return ('<a class="ehs-ways-link" href="/help/getting-started/#ways"><i class="bi bi-diagram-3"></i>'
            '<span><b>See the ways to use the box</b><small>The gateway, the MikroTik brain, watch only, '
            'TapTap on top</small></span></a>')


def _render_tip(s, m, ways="", badges=None):
    return {"s": s, "html": man.blocks_html(s.blocks, m, ways), "badge": (badges or {}).get(s.id)}


class HelpHome(View):
    def get(self, request):
        m = man.get()
        changes.check(m)
        q = request.GET.get("q", "").strip()[:200]
        badges = changes.badges()
        results = [{"r": r, "snip": r.snippet_html(), "badge": badges.get(r.section.id)} for r in search.search(q, 20)] if q else []
        chapters = [{"c": c, "tips": c.sections[:4], "more": max(0, len(c.sections) - 4),
                     "fresh": sum(1 for s in c.sections if s.id in badges)}
                    for c in m.chapters if c.slug != man.CHANGES_SLUG]
        news = changes.whats_new(m, 3)
        return render(request, "help/index.html", {
            "title": "Help & manual", "q": q, "results": results, "chapters": chapters, "news": news,
            "notes": m.chapter(man.CHANGES_SLUG), "tips": len(m.sections), "suggest": SUGGEST, "ways": _ways(),
            "fresh": [{"s": m.section(i), "badge": b} for i, b in badges.items() if m.section(i)][:8]})


class ChapterView(View):
    def get(self, request, slug):
        m = man.get()
        c = m.chapter(slug)
        if not c:
            raise Http404("No such chapter")
        changes.check(m)
        badges = changes.badges()
        ways = _ways()
        k = m.chapters.index(c)
        return render(request, "help/chapter.html", {
            "title": f"{c.title} · Manual", "c": c, "m": m, "intro": man.blocks_html(c.intro, m, ways),
            "tips": [_render_tip(s, m, ways, badges) for s in c.sections],
            "prev": m.chapters[k - 1] if k > 0 else None, "next": m.chapters[k + 1] if k + 1 < len(m.chapters) else None,
            "news": changes.whats_new(m) if c.slug == man.CHANGES_SLUG else None, "badges": badges,
            "is_news": c.slug == man.CHANGES_SLUG})


class SearchView(View):
    """JSON for search-as-you-type: /help/search/?q=…"""

    def get(self, request):
        q = request.GET.get("q", "").strip()[:200]
        res = search.search(q, int(request.GET.get("limit") or 8)) if q else []
        return JsonResponse({"q": q, "results": [dict(r.as_dict(), html=r.snippet_html()) for r in res]})


class PanelView(View):
    """The Help panel's content (an HTML fragment): tips for the page you are on, or search results."""

    def get(self, request):
        m = man.get()
        q = request.GET.get("q", "").strip()[:200]
        page = request.GET.get("path", "/")[:300]
        badges = changes.badges()
        link = _ways_link()
        if q:
            items = [dict(_render_tip(r.section, m, link, badges), snip=r.snippet_html()) for r in search.search(q, 8)]
        else:
            items = [_render_tip(s, m, link, badges) for s in search.for_page(page)]
        return render(request, "help/_panel.html", {"items": items, "q": q, "page": page, "count": len(m.sections),
                                                    "stamp": changes.latest_stamp()})


class NavView(View):
    """JSON for the sidebar's search: the words and tips for each menu page (cached by the browser per manual)."""

    def get(self, request):
        resp = JsonResponse({"v": man.get().fingerprint[:12], "pages": man.nav_index()})
        resp["Cache-Control"] = "private, max-age=86400"
        return resp


class PdfView(View):
    def get(self, request):
        from . import pdf
        p = pdf.path()
        resp = FileResponse(open(p, "rb"), as_attachment=request.GET.get("view") != "1", filename=pdf.filename(),
                            content_type="application/pdf")
        resp["Cache-Control"] = "private, max-age=0"
        return resp


def _support_view():
    from apps.taptap.support import SupportView
    return SupportView.as_view()


urlpatterns = [
    path("", HelpHome.as_view(), name="help"),
    path("support/", _support_view(), name="help-support"),       # Ask TapTap support (apps/taptap/support.py)
    path("search/", SearchView.as_view()),
    path("panel/", PanelView.as_view()),
    path("nav/", NavView.as_view()),
    path("manual.pdf", PdfView.as_view(), name="help-pdf"),
    path("<slug:slug>/", ChapterView.as_view(), name="help-chapter"),
]
