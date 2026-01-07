import math
from typing import Dict, Tuple, Tuple
from PIL import Image, ImageDraw, ImageFont

from modules.graphics import _composite_rgba_onto_frame
from modules.utils import _polar_cw12, _wrap_f

_DI_CARD_CACHE_SIMPLE: Dict[int, Image.Image] = {}
_DI_OVERLAY_CACHE_SIMPLE: Dict[int, Image.Image] = {}

def _draw_pa28_airplane_outline(d: ImageDraw.ImageDraw, cx: float, cy: float, s: float,
                               color=(235, 235, 235, 255), width: int = 4) -> None:
    """Draw a simple PA-28-like fixed airplane outline centered at (cx, cy)."""
    # simple fixed aircraft symbol (Piper-ish outline)
    pts = [
        (0.00, -1.00), (0.10, -0.70), (0.22, -0.38), (0.75, -0.10),
        (0.62,  0.02), (0.22, -0.08), (0.12,  0.20), (0.12,  0.62),
        (0.24,  0.80), (0.10,  0.80), (0.00,  0.66), (-0.10, 0.80),
        (-0.24, 0.80), (-0.12, 0.62), (-0.12, 0.20), (-0.22, -0.08),
        (-0.62, 0.02), (-0.75, -0.10), (-0.22, -0.38), (-0.10, -0.70),
        (0.00, -1.00),
    ]
    xy = [(cx + px * s, cy + py * s) for (px, py) in pts]
    d.line(xy, fill=color, width=width, joint="curve")


def _render_di_card_pa28(size_px: int, fc) -> Image.Image:
    """Render and cache a PA-28 style heading/compass card (rotating part)."""
    cached = _DI_CARD_CACHE_SIMPLE.get(size_px)
    if cached is not None:
        return cached

    SS = 2
    W = H = size_px * SS
    cx = cy = W * 0.5

    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)

    def _paste_rotated_text(base_img: Image.Image,
                        center_xy: Tuple[float, float],
                        txt: str,
                        font: ImageFont.ImageFont,
                        fill: Tuple[int, int, int, int],
                        ang_cw12_deg: float) -> None:
        # Render text into its own RGBA tile
        dtmp = ImageDraw.Draw(base_img)
        bb = dtmp.textbbox((0, 0), txt, font=font)
        tw, th = bb[2] - bb[0], bb[3] - bb[1]

        pad = max(2, int(max(tw, th) * 0.25))
        tile = Image.new("RGBA", (tw + 2 * pad, th + 2 * pad), (0, 0, 0, 0))
        dt = ImageDraw.Draw(tile)
        dt.text((pad - bb[0], pad - bb[1]), txt, font=font, fill=fill)

        # PIL rotate is CCW; we want CW by ang_cw12_deg => rotate(-ang)
        rot = tile.rotate(-ang_cw12_deg, resample=Image.BICUBIC, expand=True)

        cx, cy = center_xy
        px = int(round(cx - rot.size[0] * 0.5))
        py = int(round(cy - rot.size[1] * 0.5))

        # paste clips safely even if edges go out of bounds
        base_img.paste(rot, (px, py), rot)

    r_face  = int(W * 0.44)
    r_ticks = int(W * 0.40)
    r_nums  = int(W * 0.29)

    d.ellipse([cx - r_face, cy - r_face, cx + r_face, cy + r_face], fill=(15, 15, 15, 255))

    # PA-28-like: 5° minor, 10° major, labels every 30° (N/E/S/W + 3/6/9/12...33)
    tick_outer = r_ticks
    tick_minor = int(r_ticks - W * 0.030)
    tick_major = int(r_ticks - W * 0.060)

    font_num  = fc.get(max(12, int(W * 0.090)), bold=True)
    font_card = fc.get(max(12, int(W * 0.095)), bold=True)

    for deg in range(0, 360, 5):
        a = float(deg)  # cw-from-12
        is_major = (deg % 10) == 0
        is_label = (deg % 30) == 0

        r_in = tick_major if is_major else tick_minor
        p_out = _polar_cw12(cx, cy, tick_outer, a)
        p_in  = _polar_cw12(cx, cy, r_in, a)

        w_tick = max(SS * 2, int(W * (0.007 if is_major else 0.005)))
        d.line([p_in, p_out], fill=(240, 240, 240, 255), width=w_tick)

        if is_label:
            if deg == 0:
                txt, fnt = "N", font_card
            elif deg == 90:
                txt, fnt = "E", font_card
            elif deg == 180:
                txt, fnt = "S", font_card
            elif deg == 270:
                txt, fnt = "W", font_card
            else:
                txt, fnt = str((deg // 10) % 36), font_num  # 3..33 style

            bb = d.textbbox((0, 0), txt, font=fnt)
            tw, th = (bb[2] - bb[0]), (bb[3] - bb[1])
            tx, ty = _polar_cw12(cx, cy, r_nums, a)
            _paste_rotated_text(
                img,                          # <-- NOTE: paste onto the IMAGE, not the draw ctx
                (tx, ty),
                txt,
                fnt,
                (255, 255, 255, 255),
                a,                            # a is cw-from-12 degrees
            )


    card = img.resize((size_px, size_px), resample=Image.LANCZOS)
    _DI_CARD_CACHE_SIMPLE[size_px] = card
    return card

def _render_di_overlay_pa28(size_px: int, fc) -> Image.Image:
    """Render and cache the fixed overlay (bezel, lubber line, airplane symbol)."""
    cached = _DI_OVERLAY_CACHE_SIMPLE.get(size_px)
    if cached is not None:
        return cached

    SS = 2
    W = H = size_px * SS
    cx = cy = W * 0.5

    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)

    r_outer = int(W * 0.49)
    r_bezel = int(W * 0.47)
    r_cut   = int(W * 0.44)

    # bezel ring
    d.ellipse([cx - r_outer, cy - r_outer, cx + r_outer, cy + r_outer], fill=(25, 25, 25, 255))
    d.ellipse([cx - r_bezel, cy - r_bezel, cx + r_bezel, cy + r_bezel],
              outline=(120, 120, 120, 255), width=max(2, SS * 2))

    # punch out inside (transparent so the rotating card is visible)
    d.ellipse([cx - r_cut, cy - r_cut, cx + r_cut, cy + r_cut], fill=(0, 0, 0, 0))

    # lubber triangle + short line (white, common on Piper panels)
    top_y = cy - int(W * 0.40)
    tri_h = int(W * 0.045)
    tri_w = int(W * 0.050)
    lub_w = max(SS * 3, int(W * 0.010))
    d.polygon([(cx, top_y - tri_h), (cx - tri_w, top_y), (cx + tri_w, top_y)], fill=(245, 245, 245, 255))
    d.line([(cx, top_y), (cx, top_y + int(W * 0.07))], fill=(245, 245, 245, 255), width=lub_w)

    # fixed airplane symbol
    sym_scale = W * 0.18
    sym_w = max(SS * 3, int(W * 0.008))
    _draw_pa28_airplane_outline(d, cx, cy + int(W * 0.02), sym_scale, color=(235, 235, 235, 255), width=sym_w)

    # hub ring
    r_hub = int(W * 0.055)
    d.ellipse([cx - r_hub, cy - r_hub, cx + r_hub, cy + r_hub],
              fill=(18, 18, 18, 255), outline=(210, 210, 210, 255), width=max(2, int(W * 0.01)))

    overlay = img.resize((size_px, size_px), resample=Image.LANCZOS)
    _DI_OVERLAY_CACHE_SIMPLE[size_px] = overlay
    return overlay

def render_gauge_heading(
    frame: Image.Image,
    rect: Tuple[int, int, int, int],
    value: float,
    unit: str,
    gauge: Dict[str, str],
    s: float,
    fc,
) -> None:
    """Draw a PA-28 style heading indicator with rotating compass card."""
    x, y, w, h = rect
    size = max(64, min(w, h))

    card = _render_di_card_pa28(size, fc)
    overlay = _render_di_overlay_pa28(size, fc)

    u = (unit or "").strip().lower()
    hdg = float(value)
    if u in ("rad", "radian", "radians"):
        hdg = hdg * (180.0 / math.pi)

    # wrap to 0..360
    hdg = _wrap_f(hdg, 0.0, 360.0)

    # Rotate compass card CCW by cw-from-12 angle to bring current heading to the lubber line (top)
    rotated = card.rotate(hdg, resample=Image.BICUBIC, expand=False)

    composed = rotated.copy()
    composed.alpha_composite(overlay)

    ox = x + (w - size) // 2
    oy = y + (h - size) // 2
    _composite_rgba_onto_frame(frame, composed, (ox, oy))
