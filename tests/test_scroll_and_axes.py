"""Long lists scroll in their own frame (static/js/ehs-scroll.js) and chart axes never overlap (EHS.axis in ehs.js).

The behaviour itself is checked in a browser; these tests keep the wiring from coming apart:
* every page loads the frame script after ehs-live.js, whose morph must see through a frame and keep its controls,
* the charts measure their labels (EHS.axis) instead of spacing them by a fixed number of pixels."""
from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase

ROOT = Path(settings.BASE_DIR)


def read(p):
    return (ROOT / p).read_text()


class ScrollFrameWiringTests(SimpleTestCase):
    def test_every_page_loads_the_frame_script_after_live(self):
        base = read("templates/base.html")
        self.assertIn("js/ehs-scroll.js", base)
        self.assertLess(base.index("js/ehs-live.js"), base.index("js/ehs-scroll.js"))

    def test_live_updates_see_through_a_frame(self):
        live = read("static/js/ehs-live.js")
        self.assertIn("ehs-sc-.*", live)                          # frame classes survive a refresh
        self.assertIn("const inner = (n) =>", live)               # the wrapper stands in for what it wraps
        self.assertIn("!isUI(n)", live)                           # its controls are never removed by a refresh
        self.assertIn("morphNode(inner(m), nn, ctx)", live)
        self.assertIn("el.__keepAttrs", live)                     # tabindex set by JS is kept

    def test_frame_script_marks_what_it_adds(self):
        js = read("static/js/ehs-scroll.js")
        for needle in ('setAttribute("data-ehs-wrap"', 'setAttribute("data-ehs-ui"', "w.__ehsWrap = unit",
                       "data-noscroll", "data-scroll-rows", "scrollsAlready"):
            self.assertIn(needle, js)
        css = read("static/css/ehs.css")
        self.assertIn(".ehs-sc:not(.ehs-sc-all) > .ehs-sc-box", css)
        self.assertIn("position: sticky", css)
        self.assertIn("@media print", css)


class AxisTests(SimpleTestCase):
    def test_charts_measure_their_labels(self):
        js = read("static/js/ehs.js")
        self.assertIn("EHS.axis", js)
        self.assertIn("measureText", js)
        self.assertNotIn("Math.floor((W - P.l) / 70)", js)        # the old fixed spacing that let labels collide
        an = read("static/js/ehs-analytics.js")
        self.assertEqual(an.count("EHS.axis.time("), 2)
        self.assertNotIn("Math.floor((W - P.l) / 90)", an)

    def test_cctv_timeline_measures_its_labels(self):
        js = read("static/cctv/cctv-playback.js")
        self.assertIn("measureText(clock(", js)
        self.assertNotIn(">= 90) || 86400e3", js)
