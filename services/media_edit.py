"""Minimal media editing, as pure functions (the UI only collects strokes and clicks): draw on an image with a pen / highlighter in several sizes, erase strokes, rotate / flip / crop,
and for WAV voice notes: trim, info and a waveform for a pretty preview. Everything returns new bytes; the original attachment is never modified."""
from __future__ import annotations

import io
import math
import struct
import wave
from typing import Any, Dict, List, Optional, Sequence, Tuple

from PIL import Image, ImageDraw

PEN_SIZES = (2, 4, 8, 16, 28)
COLORS = ("#FF3B30", "#FF9500", "#FFD60A", "#34C759", "#0A84FF", "#AF52DE", "#FFFFFF", "#000000")
MAX_PIXELS = 40_000_000


class MediaError(ValueError):
    """The media cannot be edited (message is user-facing)."""


def _rgba(color: str, alpha: int = 255) -> Tuple[int, int, int, int]:
    c = color.lstrip("#")
    if len(c) != 6:
        raise MediaError("Invalid colour")
    return int(c[0:2], 16), int(c[2:4], 16), int(c[4:6], 16), alpha


def load(data: bytes) -> Image.Image:
    try:
        im = Image.open(io.BytesIO(data))
        if im.width * im.height > MAX_PIXELS:
            raise MediaError("The image is too large to edit")
        return im.convert("RGBA")
    except MediaError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise MediaError("This is not an image that can be edited") from exc


def to_png(im: Image.Image) -> bytes:
    out = io.BytesIO()
    im.save(out, "PNG")
    return out.getvalue()


def render_strokes(data: bytes, strokes: Sequence[Dict[str, Any]]) -> bytes:
    """Draw strokes ``{'pts': [(x, y), ...] (image pixels), 'color', 'width', 'alpha'}`` onto the image. A highlighter (alpha < 255) is composited per stroke so overlaps stay even."""
    base = load(data)
    for s in strokes:
        pts = [(float(x), float(y)) for x, y in s["pts"]]
        if not pts:
            continue
        w = max(1.0, float(s.get("width", 4)))
        layer = Image.new("RGBA", base.size, (0, 0, 0, 0))
        d = ImageDraw.Draw(layer)
        col = _rgba(s.get("color", "#FF3B30"), 255)
        if len(pts) == 1:
            x, y = pts[0]; d.ellipse((x - w / 2, y - w / 2, x + w / 2, y + w / 2), fill=col)
        else:
            d.line(pts, fill=col, width=int(round(w)), joint="curve")
            for x, y in (pts[0], pts[-1]):
                d.ellipse((x - w / 2, y - w / 2, x + w / 2, y + w / 2), fill=col)              # round caps
        a = int(s.get("alpha", 255))
        if a < 255:
            layer.putalpha(layer.getchannel("A").point(lambda v, a=a: v * a // 255))
        base = Image.alpha_composite(base, layer)
    return to_png(base)


def erase_near(strokes: List[Dict[str, Any]], x: float, y: float, radius: float) -> List[Dict[str, Any]]:
    """The eraser removes every stroke that passes within ``radius`` of the point (whole strokes - simple, predictable and undoable)."""
    keep = []
    for s in strokes:
        near = False
        pts = s["pts"]
        r = radius + float(s.get("width", 4)) / 2
        for i, (px, py) in enumerate(pts):
            if math.hypot(px - x, py - y) <= r:
                near = True; break
            if i and _seg_dist(pts[i - 1], (px, py), (x, y)) <= r:
                near = True; break
        if not near:
            keep.append(s)
    return keep


def _seg_dist(a: Tuple[float, float], b: Tuple[float, float], p: Tuple[float, float]) -> float:
    ax, ay = a; bx, by = b; px, py = p
    dx, dy = bx - ax, by - ay
    if dx == dy == 0:
        return math.hypot(px - ax, py - ay)
    t = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / (dx * dx + dy * dy)))
    return math.hypot(px - (ax + t * dx), py - (ay + t * dy))


def transform(data: bytes, rotate: int = 0, flip_h: bool = False, flip_v: bool = False, crop: Optional[Tuple[float, float, float, float]] = None, max_side: int = 0) -> bytes:
    """Rotate (multiples of 90), flip, crop (left, top, right, bottom as 0-1 fractions) and optionally shrink so the longest side is at most ``max_side``."""
    if rotate % 90:
        raise MediaError("Rotation must be a multiple of 90 degrees")
    im = load(data)
    if crop:
        l, t, r, b = crop
        if not (0 <= l < r <= 1 and 0 <= t < b <= 1):
            raise MediaError("Invalid crop area")
        im = im.crop((int(l * im.width), int(t * im.height), max(int(r * im.width), int(l * im.width) + 1), max(int(b * im.height), int(t * im.height) + 1)))
    if rotate % 360:
        im = im.rotate(-(rotate % 360), expand=True)
    if flip_h:
        im = im.transpose(Image.FLIP_LEFT_RIGHT)
    if flip_v:
        im = im.transpose(Image.FLIP_TOP_BOTTOM)
    if max_side and max(im.size) > max_side:
        im.thumbnail((max_side, max_side))
    return to_png(im)


# ---- WAV voice notes ---------------------------------------------------------------------------
def wav_info(data: bytes) -> Dict[str, Any]:
    try:
        with wave.open(io.BytesIO(data)) as w:
            return {"channels": w.getnchannels(), "rate": w.getframerate(), "width": w.getsampwidth(), "frames": w.getnframes(), "seconds": w.getnframes() / float(w.getframerate() or 1)}
    except (wave.Error, EOFError) as exc:
        raise MediaError("This is not a PCM WAV file") from exc


def trim_wav(data: bytes, start_s: float, end_s: float) -> bytes:
    """Keep only [start_s, end_s] of a PCM WAV."""
    info = wav_info(data)
    if not (0 <= start_s < end_s <= info["seconds"] + 1e-6):
        raise MediaError("Invalid trim range")
    with wave.open(io.BytesIO(data)) as w:
        a, b = int(start_s * info["rate"]), min(info["frames"], int(math.ceil(end_s * info["rate"])))
        w.setpos(a)
        frames = w.readframes(b - a)
        out = io.BytesIO()
        with wave.open(out, "wb") as o:
            o.setnchannels(info["channels"]); o.setsampwidth(info["width"]); o.setframerate(info["rate"]); o.writeframes(frames)
    return out.getvalue()


def waveform(data: bytes, bins: int = 80) -> List[float]:
    """Peak level (0-1) per bin, for drawing a waveform. Supports 8- and 16-bit PCM."""
    info = wav_info(data)
    with wave.open(io.BytesIO(data)) as w:
        raw = w.readframes(info["frames"])
    if info["width"] == 2:
        vals = [abs(v) / 32768.0 for v in struct.unpack("<" + "h" * (len(raw) // 2), raw[: len(raw) // 2 * 2])]
    elif info["width"] == 1:
        vals = [abs(b - 128) / 128.0 for b in raw]
    else:
        raise MediaError("Unsupported sample size")
    if not vals:
        return [0.0] * bins
    step = max(1, len(vals) // bins)
    return [round(max(vals[i * step:(i + 1) * step] or [0.0]), 3) for i in range(bins)]
