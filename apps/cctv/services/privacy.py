"""Privacy areas: blacked out in every picture the box hands out or keeps (snapshots, event pictures, exhibits) —
not only drawn over the live view in the browser."""
import io


def polygons(cam):
    return [z.points for z in cam.zones.all() if z.kind == "privacy" and z.enabled and len(z.points) >= 3]


def mask_image(img, polys):
    """Black out polygons (0…1 coordinates) on a PIL image, in place."""
    if not polys:
        return img
    from PIL import ImageDraw
    d = ImageDraw.Draw(img)
    W, H = img.size
    for p in polys:
        d.polygon([(x * W, y * H) for x, y in p], fill=(0, 0, 0))
    return img


def mask_jpeg(cam, data, quality=85):
    polys = polygons(cam)
    if not polys or not data:
        return data
    try:
        from PIL import Image
        img = Image.open(io.BytesIO(data)).convert("RGB")
        mask_image(img, polys)
        b = io.BytesIO()
        img.save(b, "JPEG", quality=quality)
        return b.getvalue()
    except Exception:
        return data


def redactions(cam):
    """The privacy areas as black boxes for an exhibit (ffmpeg draws rectangles: each area's bounding box)."""
    out = []
    for p in polygons(cam):
        xs, ys = [q[0] for q in p], [q[1] for q in p]
        out.append({"x": max(0, min(xs)), "y": max(0, min(ys)), "w": min(1, max(xs)) - max(0, min(xs)),
                    "h": min(1, max(ys)) - max(0, min(ys)), "style": "black", "from": 0, "privacy": True})
    return out
