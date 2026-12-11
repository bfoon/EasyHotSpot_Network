"""Naming what moves: an AI object model when the box has one, the built-in people finder (OpenCV HOG) otherwise.
Both are optional — without OpenCV the analyser names things by their shape.

Models (in <data>/cctv/models/):
  * any YOLO v5 / v8 / v11 ONNX export with the 80 COCO classes (yolo*.onnx) — best
  * MobileNet-SSD (Caffe: deploy.prototxt + mobilenet_iter_73000.caffemodel) — small and quick, 20 classes
The classifier looks only at the moving area (with a margin), at most a few times a second per camera."""
import logging
import threading
from pathlib import Path

import numpy as np

log = logging.getLogger("ehs.cctv")
COCO = {0: "person", 1: "bicycle", 2: "car", 3: "motorcycle", 5: "bus", 7: "truck", 14: "bird", 15: "cat", 16: "dog",
        17: "horse", 18: "sheep", 19: "cow"}
VOC = {15: "person", 2: "bicycle", 7: "car", 14: "motorbike", 6: "bus", 3: "bird", 8: "cat", 12: "dog", 13: "horse",
       17: "sheep", 10: "cow"}
GROUP = {"person": "person", "bicycle": "vehicle", "car": "vehicle", "motorcycle": "vehicle", "motorbike": "vehicle",
         "bus": "vehicle", "truck": "vehicle", "bird": "animal", "cat": "animal", "dog": "animal", "horse": "animal",
         "sheep": "animal", "cow": "animal"}
MOBILENET_URLS = {
    "deploy.prototxt": "https://raw.githubusercontent.com/chuanqi305/MobileNet-SSD/master/deploy.prototxt",
    "mobilenet_iter_73000.caffemodel":
        "https://github.com/chuanqi305/MobileNet-SSD/raw/master/mobilenet_iter_73000.caffemodel",
}
_lock = threading.Lock()
_cache = {}


def models_dir():
    from django.conf import settings
    d = Path(settings.DATA_DIR) / "cctv" / "models"
    d.mkdir(parents=True, exist_ok=True)
    return d


def cv2_or_none():
    try:
        import cv2
        return cv2
    except Exception:
        return None


def available():
    cv2 = cv2_or_none()
    d = models_dir()
    yolo = sorted(d.glob("*.onnx"))
    ssd = (d / "deploy.prototxt").exists() and (d / "mobilenet_iter_73000.caffemodel").exists()
    return {"opencv": bool(cv2), "opencv_version": getattr(cv2, "__version__", "") if cv2 else "",
            "model": yolo[0].name if yolo else ("MobileNet-SSD" if ssd else ""), "hog": bool(cv2)}


def install_mobilenet():
    import requests
    d = models_dir()
    for name, url in MOBILENET_URLS.items():
        r = requests.get(url, timeout=120)
        r.raise_for_status()
        if name.endswith(".caffemodel") and len(r.content) < 1_000_000:
            raise RuntimeError("the model download was not complete")
        (d / name).write_bytes(r.content)
    _cache.clear()
    return available()


class Classifier:
    """callable(frame_rgb, box) → (kind, confidence, box) or None.  kind is person / vehicle / animal."""

    def __init__(self, mode="auto", min_conf=0.45):
        self.cv2 = cv2_or_none()
        self.min_conf = min_conf
        self.net, self.kind, self.hog = None, "", None
        if not self.cv2 or mode == "motion":
            return
        d = models_dir()
        if mode in ("auto", "dnn"):
            with _lock:
                key = "net"
                if key not in _cache:
                    _cache[key] = self._load(d)
                self.net, self.kind = _cache[key]
        if self.net is None and mode in ("auto", "hog", "dnn"):
            self.hog = self.cv2.HOGDescriptor()
            self.hog.setSVMDetector(self.cv2.HOGDescriptor_getDefaultPeopleDetector())

    def _load(self, d):
        cv2 = self.cv2
        try:
            yolo = sorted(d.glob("*.onnx"))
            if yolo:
                return cv2.dnn.readNetFromONNX(str(yolo[0])), "yolo"
            if (d / "deploy.prototxt").exists() and (d / "mobilenet_iter_73000.caffemodel").exists():
                return cv2.dnn.readNetFromCaffe(str(d / "deploy.prototxt"),
                                                str(d / "mobilenet_iter_73000.caffemodel")), "ssd"
        except Exception as e:                          # a broken model never stops the cameras
            log.warning("object model could not be loaded: %s", e)
        return None, ""

    @property
    def name(self):
        return {"yolo": "AI model (YOLO)", "ssd": "AI model (MobileNet-SSD)"}.get(self.kind) or \
            ("People finder (HOG)" if self.hog is not None else "Shape")

    def __call__(self, frame, box):
        if self.net is None and self.hog is None:
            return None
        with _lock:                          # one model, shared by every camera: OpenCV nets are not thread-safe
            return self._classify(frame, box)

    def _classify(self, frame, box):
        H, W = frame.shape[:2]
        x0, y0, x1, y1 = box
        mx, my = (x1 - x0) * 0.35 + 0.03, (y1 - y0) * 0.25 + 0.03
        cx0, cy0 = max(0, int((x0 - mx) * W)), max(0, int((y0 - my) * H))
        cx1, cy1 = min(W, int((x1 + mx) * W)), min(H, int((y1 + my) * H))
        crop = np.ascontiguousarray(frame[cy0:cy1, cx0:cx1, ::-1])          # BGR for OpenCV
        if crop.shape[0] < 16 or crop.shape[1] < 16:
            return None
        found = self._dnn(crop) if self.net is not None else self._hog(crop)
        if not found:
            return None
        kind, conf, (bx0, by0, bx1, by1) = max(found, key=lambda f: f[1])
        cw, ch = cx1 - cx0, cy1 - cy0
        return kind, float(conf), ((cx0 + bx0 * cw) / W, (cy0 + by0 * ch) / H, (cx0 + bx1 * cw) / W, (cy0 + by1 * ch) / H)

    def _dnn(self, crop):
        cv2 = self.cv2
        out = []
        if self.kind == "ssd":
            blob = cv2.dnn.blobFromImage(cv2.resize(crop, (300, 300)), 0.007843, (300, 300), 127.5)
            self.net.setInput(blob)
            det = self.net.forward()
            for i in range(det.shape[2]):
                conf, cid = float(det[0, 0, i, 2]), int(det[0, 0, i, 1])
                if conf >= self.min_conf and cid in VOC:
                    x0, y0, x1, y1 = (float(v) for v in det[0, 0, i, 3:7])
                    out.append((GROUP[VOC[cid]], conf, (max(0, x0), max(0, y0), min(1, x1), min(1, y1))))
            return out
        size = 320
        h, w = crop.shape[:2]
        scale = size / max(h, w)
        img = np.full((size, size, 3), 114, dtype=np.uint8)
        img[:int(h * scale), :int(w * scale)] = cv2.resize(crop, (int(w * scale), int(h * scale)))
        self.net.setInput(cv2.dnn.blobFromImage(img, 1 / 255.0, (size, size), swapRB=True))
        pred = self.net.forward()
        pred = pred[0] if pred.ndim == 3 else pred
        if pred.shape[0] < pred.shape[1]:                  # v8 / v11: 84 × N → N × 84
            pred = pred.T
        has_obj = pred.shape[1] == 85                      # v5: x, y, w, h, objectness, 80 classes
        for row in pred:
            scores = row[5:] if has_obj else row[4:]
            cid = int(np.argmax(scores))
            conf = float(scores[cid]) * (float(row[4]) if has_obj else 1.0)
            if conf < self.min_conf or cid not in COCO:
                continue
            cx, cy, bw, bh = (float(v) for v in row[:4])
            x0, y0 = (cx - bw / 2) / scale / w, (cy - bh / 2) / scale / h
            x1, y1 = (cx + bw / 2) / scale / w, (cy + bh / 2) / scale / h
            out.append((GROUP[COCO[cid]], conf, (max(0, x0), max(0, y0), min(1, x1), min(1, y1))))
        return out

    def _hog(self, crop):
        cv2 = self.cv2
        h, w = crop.shape[:2]
        scale = max(1.0, 160 / h)
        img = cv2.resize(crop, (int(w * scale), int(h * scale))) if scale > 1 else crop
        if img.shape[0] < 128 or img.shape[1] < 64:
            pad = np.zeros((max(128, img.shape[0]), max(64, img.shape[1]), 3), dtype=np.uint8)
            pad[:img.shape[0], :img.shape[1]] = img
            img = pad
        rects, weights = self.hog.detectMultiScale(img, winStride=(8, 8), padding=(8, 8), scale=1.06)
        out = []
        H, W = img.shape[:2]
        for (x, y, rw, rh), wt in zip(rects, np.ravel(weights) if len(rects) else []):
            conf = float(min(0.95, 0.35 + float(wt) * 0.25))
            if conf >= min(self.min_conf, 0.5):
                out.append(("person", conf, (x / W, y / H, (x + rw) / W, (y + rh) / H)))
        return out
