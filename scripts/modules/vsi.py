from typing import Dict
import math
from typing import Tuple
from PIL import Image, ImageDraw

from modules.classes import FontCache
from modules.graphics import _composite_rgba_onto_frame
from modules.utils import _parse_color_rgba

_VSI_DIAL_CACHE_PA28: Dict[Tuple[int, Tuple[Tuple[str, str], ...]], Image.Image] = {}

def _vsi_conf_key(gauge: Dict[str, str]) -> Tuple[Tuple[str, str], ...]:
    """Build a stable cache key from a VSI gauge configuration dict."""
    return tuple(sorted((str(k), str(v)) for k, v in (gauge or {}).items()))

def _vsi_parse_float(g: Dict[str, str], key: str, default: float) -> float:
    """Parse a float value from a gauge dict, falling back to a default."""
    try:
        v = (g.get(key) or "").strip()
        return float(v) if v else float(default)
    except Exception:
        return float(default)

def _vsi_parse_int(g: Dict[str, str], key: str, default: int) -> int:
    """Parse an int value from a gauge dict, falling back to a default."""
    try:
        v = (g.get(key) or "").strip()
        return int(float(v)) if v else int(default)
    except Exception:
        return int(default)

def _vsi_parse_color(g: Dict[str, str], key: str, default_hex: str) -> Tuple[int, int, int, int]:
    """Parse a color from a gauge dict or use a default hex color."""
    return _parse_color_rgba((g.get(key) or "").strip() or default_hex)

def _vsi_clamp(v: float, lo: float, hi: float) -> float:
    """Clamp a float value into [lo, hi] for VSI calculations."""
    return lo if v < lo else hi if v > hi else v

def _vsi_polar(cx: float, cy: float, r: float, ang_deg_std: float) -> Tuple[float, float]:
    """Convert a standard-angle (0°=3 o'clock) to Cartesian coordinates."""
    a = math.radians(ang_deg_std)
    return (cx + r * math.cos(a), cy + r * math.sin(a))

def _render_vsi_dial_pa28(size_px: int, gauge: Dict[str, str], fc: FontCache) -> Image.Image:
    """Render and cache a PA-28 style VSI dial (no needle)."""
    size_px = int(size_px)
    key = (size_px, _vsi_conf_key(gauge))
    cached = _VSI_DIAL_CACHE_PA28.get(key)
    if cached is not None:
        return cached

    # Supersample for crisp ticks
    SS = 2
    W = H = size_px * SS
    cx = cy = W * 0.5

    # ---- Defaults chosen to look like a typical Piper/Cessna VSI face ----
    max_fpm    = _vsi_parse_float(gauge, "max-fpm", 2000.0)
    tick_step  = _vsi_parse_float(gauge, "tick-step", 100.0)
    major_step = _vsi_parse_float(gauge, "major-step", 500.0)
    label_step = _vsi_parse_float(gauge, "label-step", 500.0)

    # Styling (override via <gauge> if you want)
    bezel_color        = _vsi_parse_color(gauge, "bezel-color", "#191919ff")
    bezel_outline      = _vsi_parse_color(gauge, "bezel-outline-color", "#7a7a7aff")
    face_color         = _vsi_parse_color(gauge, "face-color", "#0b0b0bff")
    tick_color         = _vsi_parse_color(gauge, "tick-color", "#f0f0f0ff")
    tick_dim_color     = _vsi_parse_color(gauge, "tick-dim-color", "#ffffffb0")
    text_color         = _vsi_parse_color(gauge, "text-color", "#ffffffff")
    text_dim_color     = _vsi_parse_color(gauge, "text-dim-color", "#ffffffb0")

    pad = _vsi_parse_int(gauge, "pad", max(10, int(round(18 * SS))))

    if max_fpm <= 0:
        max_fpm = 2000.0
    tick_step = max(10.0, tick_step)
    major_step = max(tick_step, major_step)
    label_step = max(major_step, label_step)

    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)

    # ---- Radii ----
    r_outer = int(W * 0.49)
    r_bezel = int(W * 0.47)
    r_face  = int(W * 0.44)

    # bezel + face
    d.ellipse([cx - r_outer, cy - r_outer, cx + r_outer, cy + r_outer], fill=bezel_color)
    d.ellipse([cx - r_bezel, cy - r_bezel, cx + r_bezel, cy + r_bezel],
              outline=bezel_outline, width=max(2, SS * 2))
    d.ellipse([cx - r_face,  cy - r_face,  cx + r_face,  cy + r_face], fill=face_color)

    # ---- Fonts ----
    font_num = fc.get(max(12, int(W * 0.085)), bold=True)   # tick numbers 5/10/15/20
    font_ud  = fc.get(max(10, int(W * 0.055)), bold=True)   # UP/DN

    # ---- Angle mapping (your required geometry) ----
    # 0 fpm at 180° (9 o'clock).
    # +max goes 180 -> 360 ending at 3 o'clock.
    # -max goes 180 ->   0 ending at 3 o'clock.
    def ang_for(fpm: float) -> float:
        fpm = _vsi_clamp(fpm, -max_fpm, max_fpm)
        if fpm >= 0.0:
            return 180.0 + (fpm / max_fpm) * 180.0
        return 180.0 - (abs(fpm) / max_fpm) * 180.0

    # tick geometry (scaled for SS)
    r_tick_out   = int(W * 0.40)
    r_tick_major = int(W * 0.40 - W * 0.060)
    r_tick_minor = int(W * 0.40 - W * 0.040)
    r_tick_micro = int(W * 0.40 - W * 0.028)

    r_txt        = int(W * 0.28)
    r_zero_txt   = int(W * 0.29)

    # widths
    w_major = max(SS * 3, int(W * 0.010))
    w_minor = max(SS * 2, int(W * 0.007))
    w_micro = max(SS * 1, int(W * 0.005))

    def is_multiple(v: float, step: float) -> bool:
        if step <= 0:
            return False
        q = v / step
        return abs(q - round(q)) < 1e-6

    steps = int(round(max_fpm / tick_step))
    for sign in (1.0, -1.0):
        for i in range(0, steps + 1):
            vv = i * tick_step
            if vv == 0 and sign < 0:
                continue  # draw zero once

            a = ang_for(sign * vv)

            if is_multiple(vv, major_step):
                rin = r_tick_major
                col = tick_color
                ww  = w_major
            elif is_multiple(vv, 200.0):
                rin = r_tick_minor
                col = tick_dim_color
                ww  = w_minor
            else:
                rin = r_tick_micro
                col = tick_dim_color
                ww  = w_micro

            p0 = _vsi_polar(cx, cy, rin, a)
            p1 = _vsi_polar(cx, cy, r_tick_out, a)
            d.line([p0, p1], fill=col, width=ww)

            # labels at 500s: 500->"5", 1000->"10", 1500->"15", 2000->"20"
            if vv != 0 and is_multiple(vv, label_step):
                lbl = str(int(round(vv / 100.0)))
                tx, ty = _vsi_polar(cx, cy, r_txt, a)
                bb = d.textbbox((0, 0), lbl, font=font_num)
                tw, th = bb[2] - bb[0], bb[3] - bb[1]
                d.text((tx - tw / 2 - bb[0], ty - th / 2 - bb[1]), lbl, font=font_num, fill=text_color)

    # "0" at 9 o'clock
    tx, ty = _vsi_polar(cx, cy, r_zero_txt, 180.0)
    bb = d.textbbox((0, 0), "0", font=font_num)
    tw, th = bb[2] - bb[0], bb[3] - bb[1]
    d.text((tx - tw / 2 - bb[0], ty - th / 2 - bb[1]), "0", font=font_num, fill=text_color)

    # UP / DN moved closer to center by ~1.5 line heights
    au, du = font_ud.getmetrics()
    lh_ud = au + du

    r_ud_base = int(W * 0.16)
    r_ud = max(int(W * 0.10), r_ud_base - int(round(1.5 * lh_ud)))

    for txt, ang in (("UP", 270.0), ("DN", 90.0)):
        tx, ty = _vsi_polar(cx, cy, r_ud, ang)
        bb = d.textbbox((0, 0), txt, font=font_ud)
        tw, th = bb[2] - bb[0], bb[3] - bb[1]
        d.text((tx - tw / 2 - bb[0], ty - th / 2 - bb[1]), txt, font=font_ud, fill=text_dim_color)

    # Optional small legend (common on many VSIs). You can disable by <gauge><legend>false</legend></gauge>
    legend_on = (gauge.get("legend") or "true").strip().lower() != "false"
    if legend_on:
        font_leg = fc.get(max(10, int(W * 0.045)), bold=True)
        line1 = "100 FEET"
        line2 = "PER MIN"

        al, dl = font_leg.getmetrics()
        lh = al + dl

        # old center was: cy + int(W*0.19)
        # move the whole 2-line block up by ~1 line height
        # move legend down by one line-height (so it clears "DN")
        y_center = cy + int(W * 0.19)

        # line centers (stacked)
        y1 = y_center - lh * 0.5
        y2 = y1 + lh

        for txt, yy in ((line1, y1), (line2, y2)):
            bb = d.textbbox((0, 0), txt, font=font_leg)
            tw, th = bb[2] - bb[0], bb[3] - bb[1]
            d.text((cx - tw / 2 - bb[0], yy - th / 2 - bb[1]),
                txt, font=font_leg, fill=(220, 220, 220, 255))


    dial = img.resize((size_px, size_px), resample=Image.LANCZOS)
    _VSI_DIAL_CACHE_PA28[key] = dial
    return dial

def render_gauge_vspeed(
    frame: Image.Image,
    rect: Tuple[int, int, int, int],
    vs_value: float,
    vs_unit: str,
    gauge: Dict[str, str],
    s: float,
    fc: FontCache,
) -> None:
    """Draw a PA-28 style VSI into the given rectangle.

    0 fpm is at 9 o'clock, with symmetric +max/-max at 3 o'clock and tick
    labels in hundreds of feet per minute.
    """

    if vs_value is None:
        return

    x, y, w, h = rect
    size = max(64, min(w, h))

    # Convert input to fpm
    v = float(vs_value)
    u = (vs_unit or "").strip().lower()
    if u in ("m/s", "mps"):
        v *= 196.8503937007874

    max_fpm = _vsi_parse_float(gauge, "max-fpm", 2000.0)
    if max_fpm <= 0:
        max_fpm = 2000.0
    v = _vsi_clamp(v, -max_fpm, max_fpm)

    dial = _render_vsi_dial_pa28(size, gauge, fc)

    # Dynamic needle overlay
    overlay = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(overlay)

    needle_color = _vsi_parse_color(gauge, "needle-color", "#f5f5f5ff")
    hub_color    = _vsi_parse_color(gauge, "hub-color", "#141414ff")
    hub_outline  = _vsi_parse_color(gauge, "hub-outline-color", "#d8d8d8ff")

    cx = cy = size * 0.5
    r_tick_out = size * 0.40
    r_hub = size * 0.055

    def ang_for(fpm: float) -> float:
        fpm = _vsi_clamp(fpm, -max_fpm, max_fpm)
        if fpm >= 0.0:
            return 180.0 + (fpm / max_fpm) * 180.0
        return 180.0 - (abs(fpm) / max_fpm) * 180.0

    def polar(r: float, ang_deg_std: float) -> Tuple[float, float]:
        a = math.radians(ang_deg_std)
        return (cx + r * math.cos(a), cy + r * math.sin(a))

    a = ang_for(v)

    # Needle as a slim triangle (Piper-ish)
    tip  = polar(r_tick_out - size * 0.04, a)
    left = polar(r_hub * 0.55, a - 90.0)
    right= polar(r_hub * 0.55, a + 90.0)
    back = polar(r_hub * 0.18, a + 180.0)

    d.polygon([left, tip, right, back], fill=needle_color)

    # Hub
    d.ellipse([cx - r_hub, cy - r_hub, cx + r_hub, cy + r_hub],
              fill=hub_color, outline=hub_outline, width=max(2, int(size * 0.01)))

    composed = dial.copy()
    composed.alpha_composite(overlay)

    ox = x + (w - size) // 2
    oy = y + (h - size) // 2
    _composite_rgba_onto_frame(frame, composed, (ox, oy))
