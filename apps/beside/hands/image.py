"""Pictures: turned, cut, made smaller, brighter or into another format, and freed of the place they were taken at."""
import io

from . import Cant, clip, row

HOW = """What you can do with this picture:
{"op":"rotate","degrees":90}  to the right   {"op":"flip","how":"mirror"}
{"op":"resize","width":1200}  the height follows; it only gets smaller   {"op":"crop","left":10,"top":0,"right":10,"bottom":5}  percent to cut off at each side
{"op":"adjust","brightness":1.2,"contrast":1.1,"color":1.0,"sharp":1.0}  1 is as it is   {"op":"auto"}  evens out the light
{"op":"grey"}   {"op":"convert","to":"jpg"}  jpg, png or webp, as a new file   {"op":"private"}  takes out the place, the camera and all other hidden data
You cannot paint, add or take away things in the picture."""
FMT = {"jpg": "JPEG", "jpeg": "JPEG", "png": "PNG", "webp": "WEBP"}


class Picture:
    HOW = HOW
    unit = "picture"

    def __init__(self, data, name):
        from PIL import Image, ImageOps
        self.data, self.ext = data, name.rsplit(".", 1)[-1].lower() if "." in name else ""
        try:
            Image.MAX_IMAGE_PIXELS = 120_000_000
            im = Image.open(io.BytesIO(data))
            self.format, self.frames = im.format, getattr(im, "n_frames", 1)
            self.icc, self.size0 = im.info.get("icc_profile"), im.size
            ex = im.getexif()
            self.exif = {k: v for k, v in ex.items()}
            self.gps = bool(ex.get_ifd(0x8825))
            self.im = ImageOps.exif_transpose(im)
            self.im.load()
        except Exception:                                        # noqa: BLE001 - any broken picture
            raise Cant("This picture's format cannot be opened here.") from None
        if not self.gps:
            ex.pop(34853, None)
        self.keep, self.new_ext = ex, None

    def parts(self):
        return []

    def pieces(self):
        return []

    def look_at(self, ref):
        raise Cant("There is no text to look up in a picture.")

    def outline(self):
        w, h = self.im.size
        out = [f"A picture ({self.format}), {w} × {h} pixels"]
        for tag, what in ((271, "Camera"), (272, "Model"), (306, "Date"), (305, "Program")):
            if self.exif.get(tag):
                out.append(f"{what}: {clip(str(self.exif[tag]).strip(), 80)}")
        if self.gps:
            out.append("The place where it was taken is hidden in it.")
        return "\n".join(out)

    def run(self, op):
        if self.frames > 1:
            raise Cant("This picture moves; I would lose the movement.")
        fn = getattr(self, "do_" + str(op.get("op") or ""), None)
        if fn is None:
            raise Cant(f"“{clip(op.get('op'), 30)}” is not something I can do with a picture.")
        was = self.im.size
        try:
            say = fn(op)
        except (TypeError, ValueError) as e:
            if isinstance(e, Cant):
                raise
            raise Cant("A number is missing or not clear.") from None
        return {"say": say, "rows": [row("picture", f"{was[0]} × {was[1]}", f"{self.im.size[0]} × {self.im.size[1]}" if self.im.size != was else say)], "more": 0}

    def do_rotate(self, op):
        d = float(op.get("degrees") or 90)
        self.im = self.im.rotate(-d, expand=True, resample=3 if d % 90 else 0, fillcolor=None if d % 90 == 0 or "A" in self.im.getbands() else "white")
        return f"Turn by {d:g}°"

    def do_flip(self, op):
        from PIL import ImageOps
        self.im = ImageOps.flip(self.im) if op.get("how") in ("upside down", "vertical") else ImageOps.mirror(self.im)
        return "Mirror"

    def do_resize(self, op):
        from PIL import Image
        w, h = self.im.size
        k = min(float(op["width"]) / w if op.get("width") else 9, float(op["height"]) / h if op.get("height") else 9)
        if not 0 < k < 1:
            raise Cant("It is already that small. Making it larger would only make it blurred." if k >= 1 else "The size is not clear.")
        self.im = (self.im if self.im.mode != "P" else self.im.convert("RGBA")).resize((max(1, round(w * k)), max(1, round(h * k))), Image.LANCZOS)
        return "Make it {} × {}".format(*self.im.size)

    def do_crop(self, op):
        w, h = self.im.size
        a, b, c, d = (max(0.0, min(95.0, float(op.get(k) or 0))) / 100 for k in ("left", "top", "right", "bottom"))
        if a + c >= 1 or b + d >= 1 or a + b + c + d == 0:
            raise Cant("How much to cut off is not clear.")
        self.im = self.im.crop((round(w * a), round(h * b), round(w * (1 - c)), round(h * (1 - d))))
        return "Cut off the edges"

    def _rgb(self):
        if self.im.mode not in ("RGB", "RGBA", "L"):
            self.im = self.im.convert("RGBA" if "A" in self.im.getbands() or "transparency" in self.im.info else "RGB")

    def do_adjust(self, op):
        from PIL import ImageEnhance as E
        self._rgb()
        said = []
        for k, c in (("brightness", E.Brightness), ("contrast", E.Contrast), ("color", E.Color), ("sharp", E.Sharpness)):
            if op.get(k) is not None:
                v = max(0.0, min(3.0, float(op[k])))
                self.im = c(self.im).enhance(v)
                said.append(f"{k} {v:g}")
        if not said:
            raise Cant("What to adjust is not clear.")
        return "Adjust " + ", ".join(said)

    def do_auto(self, op):
        from PIL import ImageOps
        self._rgb()
        if self.im.mode == "RGBA":
            a = self.im.getchannel("A")
            self.im = ImageOps.autocontrast(self.im.convert("RGB"), cutoff=1)
            self.im.putalpha(a)
        else:
            self.im = ImageOps.autocontrast(self.im, cutoff=1)
        return "Even out the light"

    def do_grey(self, op):
        self.im = self.im.convert("LA" if "A" in self.im.getbands() else "L")
        return "Make it grey"

    def do_convert(self, op):
        e = str(op.get("to") or "").lower().lstrip(".")
        if e not in FMT:
            raise Cant("I can make jpg, png and webp.")
        self.new_ext = "jpg" if e == "jpeg" else e
        return f"Make it a {self.new_ext} picture"

    def do_private(self, op):
        self.keep = None
        return "Take out the hidden data (place, camera, date)"

    @property
    def makes_new(self):
        return bool(self.new_ext) or FMT.get(self.ext) is None

    def save(self):
        f = FMT.get(self.new_ext or self.ext) or "PNG"
        if FMT.get(self.ext) is None and not self.new_ext:
            self.new_ext = "png"
        im, kw = self.im, {}
        if f == "JPEG":
            if im.mode in ("RGBA", "LA", "P"):
                from PIL import Image
                im = im.convert("RGBA")
                bg = Image.new("RGB", im.size, "white")
                bg.paste(im, mask=im.getchannel("A"))
                im = bg
            elif im.mode not in ("RGB", "L", "CMYK"):
                im = im.convert("RGB")
        if f in ("JPEG", "WEBP"):
            kw["quality"] = 92
        if self.icc and im.mode not in ("L", "LA"):
            kw["icc_profile"] = self.icc
        if self.keep is not None and len(self.keep):
            self.keep.pop(274, None)                                 # already turned upright
            kw["exif"] = self.keep.tobytes()
        b = io.BytesIO()
        im.save(b, f, **kw)
        return b.getvalue()
