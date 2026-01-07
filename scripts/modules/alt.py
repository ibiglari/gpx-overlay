from typing import Dict, Tuple
from PIL import Image, ImageDraw

from modules.asi import _asi_ang_for
from modules.graphics import _composite_rgba_onto_frame
from modules.utils import _polar_cw12, _wrap_f

_ALTIM_DIAL_CACHE_SIMPLE: Dict[int, Image.Image] = {}

def _render_altim_dial_pa28(size_px: int, fc) -> Image.Image:
    """Render and cache a PA-28 style altimeter dial (no needles).

    The dial encodes hundreds-of-feet outer scale ticks/labels and is
    supersampled for crisp rendering before downsampling to size_px.
    """
    cached = _ALTIM_DIAL_CACHE_SIMPLE.get(size_px)
    if cached is not None:
        return cached

    SS = 2
    W = H = size_px * SS
    cx = cy = W * 0.5

    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)

    r_outer = int(W * 0.49)
    r_bezel = int(W * 0.47)
    r_face  = int(W * 0.44)
    r_ticks = int(W * 0.40)
    r_nums  = int(W * 0.30)

    d.ellipse([cx - r_outer, cy - r_outer, cx + r_outer, cy + r_outer], fill=(25, 25, 25, 255))
    d.ellipse([cx - r_bezel, cy - r_bezel, cx + r_bezel, cy + r_bezel],
              outline=(120, 120, 120, 255), width=max(2, SS * 2))
    d.ellipse([cx - r_face,  cy - r_face,  cx + r_face,  cy + r_face],  fill=(10, 10, 10, 255))

    # Outer scale: 0..1000 ft per revolution; digits are "hundreds" 0..9
    vmin, vmax = 0.0, 1000.0
    minor, major = 20.0, 100.0  # 20-ft ticks, 100-ft emphasized ticks
    start_ang, sweep = 0.0, 360.0  # 0 at 12 o'clock

    tick_outer = r_ticks
    tick_minor = int(r_ticks - W * 0.030)
    tick_major = int(r_ticks - W * 0.060)

    font_num = fc.get(max(12, int(W * 0.105)), bold=True)
    font_top = fc.get(max(10, int(W * 0.060)), bold=True)

    v = 0.0
    while v <= 1000.0 + 1e-9:
        a = _asi_ang_for(v, vmin, vmax, start_ang, sweep)
        is_major = abs((v / major) - round(v / major)) < 1e-6

        r_in = tick_major if is_major else tick_minor
        p_out = _polar_cw12(cx, cy, tick_outer, a)
        p_in  = _polar_cw12(cx, cy, r_in, a)

        w_tick = max(SS * 2, int(W * (0.007 if is_major else 0.005)))
        d.line([p_in, p_out], fill=(240, 240, 240, 255), width=w_tick)

        if is_major:
            digit = int(round(v / 100.0)) % 10
            txt = str(digit)
            bb = d.textbbox((0, 0), txt, font=font_num)
            tw, th = (bb[2] - bb[0]), (bb[3] - bb[1])
            tx, ty = _polar_cw12(cx, cy, r_nums, a)
            d.text((tx - tw / 2 - bb[0], ty - th / 2 - bb[1]),
                   txt, font=font_num, fill=(255, 255, 255, 255))

        v += minor

    # "100 FEET" moved to bottom and slightly smaller
    font_100 = fc.get(max(10, int(W * 0.050)), bold=True)

    label = "100 FEET"
    bb = d.textbbox((0, 0), label, font=font_100)
    tw, th = (bb[2] - bb[0]), (bb[3] - bb[1])

    y_pos = cy + int(W * 0.20)  # moved higher (was 0.26)
    d.text((cx - tw / 2 - bb[0], y_pos - th / 2 - bb[1]),
        label, font=font_100, fill=(230, 230, 230, 255))

    dial = img.resize((size_px, size_px), resample=Image.LANCZOS)
    _ALTIM_DIAL_CACHE_SIMPLE[size_px] = dial
    return dial

def render_gauge_altimeter(
    frame: Image.Image,
    rect: Tuple[int, int, int, int],
    value: float,
    unit: str,
    gauge: Dict[str, str],
    s: float,
    fc,
) -> None:
    """Draw a 3-pointer PA-28 style altimeter into the given rectangle."""
    x, y, w, h = rect
    size = max(64, min(w, h))
    dial = _render_altim_dial_pa28(size, fc)

    # Convert to feet if needed
    u = (unit or "").strip().lower()
    alt_ft = float(value)
    if u in ("m", "meter", "metre", "meters", "metres"):
        alt_ft *= 3.28084

    overlay = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(overlay)
    cx = cy = size * 0.5

    start_ang, sweep = 0.0, 360.0
    r_ticks = size * 0.40
    r_hub = size * 0.055

    def needle(angle_cw12: float, r_tip: float, r_back: float, half_w: float, color) -> None:
        tip  = _polar_cw12(cx, cy, r_tip, angle_cw12)
        left = _polar_cw12(cx, cy, half_w, angle_cw12 - 90.0)
        right= _polar_cw12(cx, cy, half_w, angle_cw12 + 90.0)
        back = _polar_cw12(cx, cy, r_back, angle_cw12 + 180.0)
        d.polygon([left, tip, right, back], fill=color)

    # 3-pointer behavior:
    # - long (hundreds): 1 rev / 1,000 ft
    # - medium (thousands): 1 rev / 10,000 ft
    # - short (ten-thousands): 1 rev / 100,000 ft
    a_hund = start_ang + (_wrap_f(alt_ft, 0.0, 1000.0) / 1000.0) * sweep
    a_thou = start_ang + (_wrap_f(alt_ft, 0.0, 10000.0) / 10000.0) * sweep
    a_ttk  = start_ang + (_wrap_f(alt_ft, 0.0, 100000.0) / 100000.0) * sweep

    needle(a_ttk,  r_ticks * 0.55, r_hub * 0.30, r_hub * 0.16, (220, 220, 220, 255))
    needle(a_thou, r_ticks * 0.75, r_hub * 0.22, r_hub * 0.18, (230, 230, 230, 255))
    needle(a_hund, r_ticks * 0.92, r_hub * 0.18, r_hub * 0.20, (245, 245, 245, 255))

    d.ellipse([cx - r_hub, cy - r_hub, cx + r_hub, cy + r_hub],
              fill=(20, 20, 20, 255), outline=(220, 220, 220, 255),
              width=max(2, int(size * 0.01)))

    composed = dial.copy()
    composed.alpha_composite(overlay)

    ox = x + (w - size) // 2
    oy = y + (h - size) // 2
    _composite_rgba_onto_frame(frame, composed, (ox, oy))
