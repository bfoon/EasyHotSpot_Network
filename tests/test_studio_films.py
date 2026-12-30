"""Films made in the Studio: what is kept of a design's movement, its clips from Files, the MP4 the box makes, Easy's script."""
import io
import json
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from django.conf import settings
from django.test import Client, override_settings

from apps.files.models import File
from apps.office import films
from apps.office.store import OfficeError

from . import test_file_tools as tools

STATIC = Path(settings.BASE_DIR) / "static" / "studio"


def jpeg(c, size=(64, 48)):
    from PIL import Image
    b = io.BytesIO()
    Image.new("RGB", size, c).save(b, "JPEG", quality=90)
    return b.getvalue()


CHROME = tools.CHROME


class FilmBase(tools.ToolBase):
    new, save, PIC = tools.DesignTests.new, tools.DesignTests.save, tools.DesignTests.PIC

    def setUp(self):
        super().setUp()
        self.tmp = tempfile.mkdtemp(dir=settings.DATA_DIR)
        self.addCleanup(shutil.rmtree, self.tmp, True)
        o = override_settings(DATA_DIR=Path(self.tmp))
        o.enable()
        self.addCleanup(o.disable)
        roomy = mock.patch.object(films, "_free", return_value=50 * 1024 ** 3)
        roomy.start()
        self.addCleanup(roomy.stop)

    def content(self, fid, u=None):
        return self.as_(u or self.awa).get(f"/files/office/api/{fid}/").json()["content"]

    def say(self, u, path, data=None, status=200):
        r = self.as_(u).post("/files/office/studio/film/" + path, json.dumps(data or {}), content_type="application/json")
        self.assertEqual(r.status_code, status, r.content[:300])
        return r.json() if status == 200 else r

    def send(self, u, path, raw):
        return self.as_(u).post("/files/office/studio/film/" + path, raw, content_type="application/octet-stream")


class CleanTests(FilmBase):
    def test_movement_scenes_sound_and_captions_are_kept_and_checked(self):
        fid, bad = self.new(), '"><script>'
        els = [{"id": "a", "t": "text", "text": "Hi", "an": {"k": "rise", "d": .4, "s": 1.2, "u": "word", "o": "mix", "e": "back", "g": .1, "gp": 1, "x": bad}, "ou": {"k": "fade", "s": .5, "d": 3},
                "lo": {"k": "float", "v": 99, "a": 1}, "mv": [{"t": 2, "x": 10, "y": "x", "s": 99, "r": 5, "o": 7}, {"t": 0}, bad]},
               {"id": "b", "t": "art", "a": bad, "c": ["#ff0000", bad, "#00ff00"], "mask": "arch", "v": 1.5, "x": 0, "y": 0, "w": 50, "h": 50},
               {"id": "c", "t": "image", "m": "p1", "kb": "in", "w": 10, "h": 10}, {"id": "d", "t": "image", "m": "p1", "kb": bad, "w": 10, "h": 10}]
        c = {"w": 500, "h": 500, "media": {"p1": self.PIC}, "pages": [{"id": "p", "sec": 2.5, "els": els, "tr": {"k": "weave", "s": 99}, "bm": {"k": "confetti", "n": 1e9, "v": 1, "top": 1, "c": ["#ffffff", bad]}}],
             "film": {"style": "bold", "fx": 1, "x": bad, "au": [{"id": "m", "k": "music", "m": "market", "vol": 70, "at": 1}, {"k": "file", "f": bad}, {"k": "exec"}, {"k": "music"}],
                      "cap": {"on": 1, "k": "pop", "p": bad, "c": bad, "z": 1.2, "i": [{"t": 0, "s": 2, "x": "Hello"}, bad]}}}
        r = self.save(fid, c, 1)
        self.assertEqual(r.status_code, 200, r.content)
        d = self.content(fid)
        self.assertNotIn("script", json.dumps(d))
        a, art, pic, still = d["pages"][0]["els"]
        self.assertEqual(a["an"], {"d": 0.4, "k": "rise", "s": 1.2, "u": "word", "o": "mix", "e": "back", "g": 0.1, "gp": 1})
        self.assertEqual((a["ou"], a["lo"]["v"]), ({"k": "fade", "d": 3, "s": 0.5}, 10))
        self.assertEqual([(p["t"], p["s"], p["o"]) for p in a["mv"]], [(0, 1, 1), (2, 20, 1)])
        self.assertEqual((art["c"], art["mask"], art["v"], pic["kb"], "kb" in still), (["#ff0000", "#111111", "#00ff00"], "arch", 1.5, "in", False))
        self.assertEqual((d["pages"][0]["sec"], d["pages"][0]["tr"], d["pages"][0]["bm"]), (2.5, {"k": "weave", "s": 3}, {"k": "confetti", "v": 1, "n": 200, "top": 1, "c": ["#ffffff"]}))
        self.assertEqual(d["film"]["au"], [{"id": "m", "k": "music", "vol": 70, "m": "market", "at": 1}])
        self.assertEqual((d["film"]["cap"]["i"], d["film"]["cap"]["p"], d["film"]["cap"]["c"]), ([{"t": 0, "s": 2, "x": "Hello"}], "auto", "#ffd23f"))
        peek = self.get(self.awa, f"files/{fid}/peek")
        self.assertTrue(any("motion.js" in t for t in peek["tools"]))

    def test_a_design_from_before_stays_as_it_was(self):
        fid = self.new()
        self.save(fid, {"w": 100, "h": 100, "pages": [{"id": "p", "els": [{"id": "a", "t": "text", "text": "Hi", "an": {"k": "pop", "d": 1}}]}]}, 1)
        d = self.content(fid)
        self.assertNotIn("film", d)
        self.assertEqual(d["pages"][0]["els"][0]["an"], {"k": "pop", "d": 1})


class ClipTests(FilmBase):
    def film_with(self, clip, u=None, fid=None, rev=1):
        fid = fid or self.new()
        el = {"id": "v", "t": "video", "f": str(clip), "m": "p1", "x": 0, "y": 0, "w": 10, "h": 10, "from": 1, "until": 3, "vol": 80}
        return fid, self.save(fid, {"w": 100, "h": 100, "media": {"p1": self.PIC}, "pages": [{"id": "p", "els": [el]}]}, rev, u)

    def test_whoever_opens_the_design_can_play_it_and_nobody_can_smuggle_a_file_in(self):
        own = self.upload(self.awa, self.root(self.awa), "sea.mp4", b"\x00\x00\x00\x18ftypmp42" + b"x" * 500)
        self.assertEqual(File.objects.get(pk=own.pk).kind, "video")
        fid, r = self.film_with(own.pk)
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(self.content(fid)["pages"][0]["els"][0]["f"], str(own.pk))
        url = f"/files/office/studio/clip/{fid}/{own.pk}/"
        r = self.as_(self.awa).get(url, HTTP_RANGE="bytes=0-9")
        self.assertEqual((r.status_code, r["Content-Type"], len(b"".join(r.streaming_content))), (206, "video/mp4", 10))
        self.assertEqual(self.as_(self.lamin).get(url).status_code, 404)                 # the design is not his
        # Lamin's own design cannot play Awa's private film
        secret = self.upload(self.awa, self.root(self.awa), "private.mp4", b"\x00\x00\x00\x18ftypmp42" + b"y" * 90)
        his = self.as_(self.lamin).post("/files/office/api/new/", json.dumps({"kind": "design", "w": 100, "h": 100}), content_type="application/json").json()["file"]["id"]
        _f, r = self.film_with(secret.pk, self.lamin, his)
        self.assertEqual(r.status_code, 400)
        self.assertIn("not shared with you", r.json()["error"])
        self.assertEqual(self.as_(self.lamin).get(f"/files/office/studio/clip/{his}/{secret.pk}/").status_code, 404)
        # a text file is not a clip
        t = self.upload(self.awa, self.root(self.awa), "a.txt", b"hello")
        self.assertEqual(self.film_with(t.pk)[1].status_code, 400)

    def test_a_link_plays_the_clips_of_its_design_and_nothing_else(self):
        a = self.upload(self.awa, self.root(self.awa), "a.mp4", b"\x00\x00\x00\x18ftypmp42" + b"x" * 50)
        b = self.upload(self.awa, self.root(self.awa), "b.mp4", b"\x00\x00\x00\x18ftypmp42" + b"z" * 50)
        fid, _r = self.film_with(a.pk)
        x = self.link(file=fid, mode="edit")
        c = Client(HTTP_USER_AGENT=CHROME)
        c.get(x["url"])
        self.assertEqual(c.get(f"{x['url']}/{fid}/clip/{a.pk}").status_code, 200)
        self.assertEqual(c.get(f"{x['url']}/{fid}/clip/{b.pk}").status_code, 404)
        self.assertEqual(c.get(f"{x['url']}/{b.pk}/clip/{b.pk}").status_code, 404)
        d = self.content(fid)
        d["pages"][0]["els"][0]["f"] = str(b.pk)                                         # a visitor puts another file in
        r = c.post(f"{x['url']}/{fid}/save", json.dumps({"rev": 2, "content": d}), content_type="application/json")
        self.assertEqual(r.status_code, 400)
        self.assertIn("account", r.json()["error"])


class MakeTests(FilmBase):
    def begin(self, **o):
        self.fid = self.new()
        return self.say(self.awa, "start/", {"design": self.fid, "kind": "mp4", "w": 64, "h": 48, "fps": 10, "frames": 12, "name": "My film", **o})["job"]

    def batch(self, j, at, n, c="red", u=None):
        return self.send(u or self.awa, f"{j}/frames/?at={at}&n={n}", jpeg(c) * n)

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "ffmpeg is not installed (every box has it)")
    def test_pictures_and_sound_become_an_mp4_next_to_the_design(self):
        import struct
        j = self.begin(keep=True)
        self.assertEqual(self.batch(j, 0, 6).json()["got"], 6)
        self.assertEqual(self.batch(j, 0, 6).json()["got"], 6)                           # sent twice: counted once
        self.say(self.awa, f"{j}/make/", status=400)                                     # half of it is missing
        self.assertEqual(self.batch(j, 6, 6, "blue").json()["got"], 12)
        n = 48000 * 12 // 10
        wav = b"RIFF" + struct.pack("<I", 36 + n * 2) + b"WAVEfmt " + struct.pack("<IHHIIHH", 16, 1, 1, 48000, 96000, 2, 16) + b"data" + struct.pack("<I", n * 2) + b"\x10\x20" * n
        self.assertEqual(self.send(self.awa, f"{j}/sound/", b"MZ" + wav).status_code, 400)
        self.assertEqual(self.send(self.awa, f"{j}/sound/", wav[:5000]).status_code, 200)
        self.assertEqual(self.send(self.awa, f"{j}/sound/?at=9999", wav[9999:]).status_code, 400)    # a hole
        self.assertEqual(self.send(self.awa, f"{j}/sound/?at=5000", wav[5000:]).status_code, 200)
        self.say(self.awa, f"{j}/make/")
        s = self.as_(self.awa).get(f"/files/office/studio/film/{j}/").json()
        self.assertEqual(s["state"], "ready", s)
        f = File.objects.get(pk=s["file"]["id"])
        self.assertEqual((f.name, f.kind, str(f.folder_id)), ("My film.mp4", "video", str(File.objects.get(pk=self.fid).folder_id)))
        p = Path(self.tmp) / "x.mp4"
        p.write_bytes(self.bytes_of(f))
        out = json.loads(subprocess.run(["ffprobe", "-v", "error", "-show_streams", "-count_frames", "-of", "json", str(p)], capture_output=True, text=True).stdout)["streams"]
        self.assertEqual([(x["codec_name"], x.get("pix_fmt"), x.get("nb_read_frames") if x["codec_type"] == "video" else None) for x in out], [("h264", "yuv420p", "12"), ("aac", None, None)])
        r = self.as_(self.awa).get(f"/files/office/studio/film/{j}/film/")
        self.assertIn("My film.mp4", r["Content-Disposition"])
        self.assertFalse((Path(self.tmp) / "studio-films" / j / "frames.bin").exists())
        # nobody else sees the job
        for path in (f"{j}/", f"{j}/film/"):
            self.assertEqual(self.as_(self.lamin).get("/files/office/studio/film/" + path).status_code, 404)

    def test_what_does_not_belong_is_refused(self):
        j = self.begin()
        self.assertEqual(self.send(self.awa, f"{j}/frames/?at=0&n=2", b"<html>").status_code, 400)
        self.assertEqual(self.batch(j, 0, 13).status_code, 400)                          # more than were announced
        self.assertEqual(self.batch(j, 0, 6, u=self.lamin).status_code, 404)
        self.assertEqual(self.as_(self.awa).get("/files/office/studio/film/..%2f..%2fetc/").status_code, 404)
        for o in ({"w": 9999}, {"w": 63}, {"frames": 10 ** 9}, {"fps": "x"}, {"h": 1e999}):
            self.say(self.awa, "start/", {"design": self.fid, "w": 64, "h": 48, "fps": 10, "frames": 12, **o}, 400)
        self.say(self.lamin, "start/", {"design": self.fid, "w": 64, "h": 48, "fps": 10, "frames": 12}, 400)
        k = self.begin()                                                                 # a new film: the one that was given up goes
        self.assertEqual([d.name for d in (Path(self.tmp) / "studio-films").iterdir()], [k])
        self.say(self.awa, f"{k}/")                                                      # stop
        self.assertFalse((Path(self.tmp) / "studio-films" / k).exists())

    def test_a_full_disk_and_a_box_without_ffmpeg_say_so(self):
        self.fid = self.new()
        o = {"design": self.fid, "w": 64, "h": 48, "fps": 10, "frames": 12}
        with mock.patch.object(films, "_free", return_value=10 ** 6):
            self.assertIn("too full", self.say(self.awa, "start/", o, 400).json()["error"])
        with mock.patch.object(films, "ffmpeg", return_value=""):
            self.assertIn("ffmpeg", self.say(self.awa, "start/", o, 400).json()["error"])

    def test_a_failure_is_told_and_the_pictures_go(self):
        j = self.begin()
        self.batch(j, 0, 12)
        with mock.patch.object(films.subprocess, "run", return_value=mock.Mock(returncode=1, stderr="oops\nno space")):
            self.say(self.awa, f"{j}/make/")
        s = self.as_(self.awa).get(f"/files/office/studio/film/{j}/").json()
        self.assertEqual(s["state"], "failed")
        self.assertIn("no space", s["error"])
        self.assertFalse((Path(self.tmp) / "studio-films" / j / "frames.bin").exists())


class ScriptTests(FilmBase):
    ANSWER = """<think>hm {"scenes": 1}</think>Here: {"name": "Bakery", "style": "playful", "music": "rm -rf", "say": "Come on Saturday", "scenes": [
      {"r": "cutout", "a": "cake", "sec": 3, "t": "Fresh bread", "k": "Saturday"}, {"r": "ticks", "a": "nope", "sec": 99, "t": "You get", "i": ["Bread", "Cake", {"x": 1}]},
      {"r": "sealed", "t": "Offer"}, {"r": "steps", "t": "How", "i": ["Come", ["Eat", "slowly", "x"]]}, {"r": "report", "t": "Sales", "chart": ["bar", ["a", "b"], [1, "x"]]}, {"r": "exec"}, "x"]}"""

    def test_only_what_is_known_is_taken_from_the_model(self):
        d = films.scenes(self.ANSWER)
        self.assertEqual((d["name"], d["style"], d["music"], len(d["scenes"])), ("Bakery", "playful", "bright", 5))
        a, b, c, s, r = d["scenes"]
        self.assertEqual((a["r"], a["a"], a["c"]["k"]), ("cutout", "cake", "Saturday"))
        self.assertEqual((b["a"], b["sec"], b["c"]["i"]), ("spark", 12.0, ["Bread", "Cake"]))
        self.assertEqual(c["r"], "panel")                                                # a seal without a number
        self.assertEqual(s["c"]["i"], [["Come", ""], ["Eat", "slowly"]])
        self.assertEqual(r["c"]["chart"], ["bar", ["a", "b"], [1, 0]])
        for junk in ("", "no", '{"scenes": []}', '{"scenes": [{"r": "panel"}]}', "{" * 50):
            with self.assertRaises(OfficeError):
                films.scenes(junk)

    def test_easy_writes_it_or_says_why_not(self):
        with mock.patch.object(films, "script", return_value={"name": "x", "scenes": []}) as m:
            j = self.say(self.awa, "idea/", {"text": "We open a bakery", "secs": 500})["job"]
            m.assert_called_with("We open a bakery", 60)
        u = f"/files/office/studio/film/idea/?job={j}"
        self.assertEqual(self.as_(self.awa).get(u).json()["state"], "ready")
        self.assertNotEqual(self.as_(self.lamin).get(u).status_code, 200)
        from django.core.cache import cache
        cache.clear()
        j = self.say(self.awa, "idea/", {"text": "We open a bakery"})["job"]             # no AI set up in the tests
        s = self.as_(self.awa).get(f"/files/office/studio/film/idea/?job={j}").json()
        self.assertEqual(s["state"], "failed")
        self.assertTrue(s["error"])
        cache.clear()
        self.say(self.awa, "idea/", {"text": "x"}, 400)

    def test_the_names_the_server_offers_exist_in_the_browser(self):
        rec, art, snd, mot = ((STATIC / n).read_text("utf-8") for n in ("recipes.js", "art.js", "sound.js", "motion.js"))
        for r in films.RECIPES:
            self.assertIn(f"  R.{r} = (g) =>", rec)
        for a in films.ARTS:
            self.assertRegex(art, rf"(?m)^    {a}: \[")
        for m in films.MUSIC:
            self.assertRegex(snd, rf"(?m)^    {m}: {{ n:")
        for s in films.STYLES:
            self.assertRegex(mot, rf"(?m)^    {s}: {{ n:")


class GalleryTests(FilmBase):
    def test_two_hundred_templates_with_their_own_names(self):
        t = (STATIC / "gallery.js").read_text("utf-8")
        keys, names = re.findall(r'(?m)^    \["([nf]-[a-z0-9]+)", "([^"]+)"', t), None
        names = [n for _k, n in keys]
        self.assertGreaterEqual(len(keys), 200)
        self.assertEqual(len({k for k, _n in keys}), len(keys))
        self.assertEqual(len(set(names)), len(names))
        self.assertGreaterEqual(sum(k.startswith("f-") for k, _n in keys), 30)

    def test_pages_load_everything_and_every_font_is_there(self):
        home = self.as_(self.awa).get("/files/office/studio/")
        page = self.as_(self.awa).get(f"/files/office/design/{self.new()}/")
        for n in ("render", "art", "templates", "recipes", "gallery", "sound", "motion"):
            self.assertContains(home, f"studio/{n}.js")
            self.assertContains(page, f"studio/{n}.js")
        self.assertContains(page, "studio/film.js")
        faces = json.loads((STATIC / "fonts.json").read_text("utf-8"))
        css, lic = (STATIC / "fonts.css").read_text("utf-8"), (STATIC / "fonts" / "LICENSES.txt").read_text("utf-8")
        for f in faces["faces"]:
            self.assertTrue((STATIC / "fonts" / f["s"]).exists(), f["s"])
            self.assertIn(f["s"], css)
        for f in faces["families"]:
            self.assertIn(f"==== {f['n']} ====", lic)
