import math
from typing import Dict, Tuple
from PIL import Image, ImageDraw

from modules.classes import FontCache
from modules.utils import _parse_float_g, _polar_cw12
from modules.widgets import _gauge_conf_key

_ASI_DIAL_CACHE: Dict[Tuple[int, Tuple[Tuple[str, str], ...]], Image.Image] = {}


def _clamp_f(v: float, lo: float, hi: float) -> float:
    """Clamp a float into [lo, hi] for gauge math."""
    return lo if v < lo else hi if v > hi else v


def _asi_ang_for(v: float, vmin: float, vmax: float, start_ang: float, sweep: float) -> float:
    """Map a value within [vmin, vmax] to a clockwise-from-12° needle angle."""
    if vmax <= vmin:
        return start_ang
    f = (v - vmin) / (vmax - vmin)
    f = _clamp_f(f, 0.0, 1.0)
    return start_ang + f * sweep


def _render_asi_dial(size_px: int, gauge: Dict[str, str], fc: FontCache) -> Image.Image:
    """
    Returns an RGBA dial (ticks/labels/arcs/bezel) WITHOUT needle.
    Cached by (size, gauge config).
    """
    size_px = int(size_px)
    key = (size_px, _gauge_conf_key(gauge))
    cached = _ASI_DIAL_CACHE.get(key)
    if cached is not None:
        return cached

    # supersample for nicer ticks
    SS = 2
    W = H = size_px * SS
    cx = cy = W * 0.5

    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)

    vmin = _parse_float_g(gauge, ["min", "vmin"], 0.0)
    vmax = _parse_float_g(gauge, ["max", "vmax"], 200.0)
    if vmax <= vmin:
        vmax = vmin + 1.0

    # IMPORTANT: 0 kts at 12 o'clock by default:
    start_ang = _parse_float_g(gauge, ["start-angle", "start_angle", "zero-angle", "zero_angle"], 0.0)  # cw12
    sweep = _parse_float_g(gauge, ["sweep-deg", "sweep_deg", "sweep"], 300.0)  # cw12 sweep

    major = _parse_float_g(gauge, ["major-step", "major_step"], 10.0)
    minor = _parse_float_g(gauge, ["minor-step", "minor_step"], 5.0)
    label_step = _parse_float_g(gauge, ["label-step", "label_step"], 20.0)

    # C172-ish defaults (override in XML if you want)
    vso = _parse_float_g(gauge, ["vso"], 40.0)
    vfe = _parse_float_g(gauge, ["vfe"], 85.0)
    vs1 = _parse_float_g(gauge, ["vs1", "vs"], 50.0)
    vno = _parse_float_g(gauge, ["vno"], 129.0)
    vne = _parse_float_g(gauge, ["vne"], 163.0)

    # geometry
    r_outer = int(W * 0.49)
    r_bezel = int(W * 0.47)
    r_face = int(W * 0.44)
    r_ticks = int(W * 0.41)
    r_nums = int(W * 0.30)

    # bezel + face
    d.ellipse([cx - r_outer, cy - r_outer, cx + r_outer, cy + r_outer], fill=(25, 25, 25, 255))
    d.ellipse(
        [cx - r_bezel, cy - r_bezel, cx + r_bezel, cy + r_bezel],
        outline=(120, 120, 120, 255),
        width=max(2, SS * 2),
    )
    d.ellipse([cx - r_face,  cy - r_face,  cx + r_face,  cy + r_face],  fill=(10, 10, 10, 255))

    # arcs are drawn as thick polylines for consistent look
    ring_w = max(SS * 10, int(W * 0.018))
    arc_r = r_ticks + ring_w // 2 + SS * 2

    def draw_arc(v0: float, v1: float, color: Tuple[int, int, int, int]) -> None:
        if v1 <= v0:
            return
        steps = max(12, int(abs(v1 - v0) / 2.0))
        pts = []
        for i in range(steps + 1):
            vv = v0 + (v1 - v0) * (i / steps)
            a = _asi_ang_for(vv, vmin, vmax, start_ang, sweep)
            pts.append(_polar_cw12(cx, cy, arc_r, a))
        d.line(pts, fill=color, width=ring_w, joint="curve")

    # white (flaps), green (normal), yellow (caution), redline
    draw_arc(vso, vfe, (230, 230, 230, 255))
    draw_arc(vs1, vno, (55, 220, 80, 255))
    draw_arc(vno, vne, (235, 210, 40, 255))

    # redline tick at vne
    vne_c = _clamp_f(vne, vmin, vmax)
    a_rl = _asi_ang_for(vne_c, vmin, vmax, start_ang, sweep)
    p0 = _polar_cw12(cx, cy, arc_r - ring_w * 0.6, a_rl)
    p1 = _polar_cw12(cx, cy, arc_r + ring_w * 0.6, a_rl)
    d.line([p0, p1], fill=(230, 45, 45, 255), width=max(SS * 3, int(ring_w * 0.45)))

    # ticks + labels
    tick_outer = r_ticks
    tick_minor = int(r_ticks - W * 0.035)
    tick_major = int(r_ticks - W * 0.060)

    font_num = fc.get(max(12, int(W * 0.09)), bold=True)

    step = max(1.0, min(minor, major))
    start_v = math.floor(vmin / step) * step
    end_v = math.ceil(vmax / step) * step

    v = start_v
    while v <= end_v + 1e-9:
        vv = _clamp_f(v, vmin, vmax)
        a = _asi_ang_for(vv, vmin, vmax, start_ang, sweep)

        is_major = (major > 0.0) and abs((vv / major) - round(vv / major)) < 1e-6
        is_label = (label_step > 0.0) and abs((vv / label_step) - round(vv / label_step)) < 1e-6

        r_in = tick_major if is_major else tick_minor
        p_out = _polar_cw12(cx, cy, tick_outer, a)
        p_in = _polar_cw12(cx, cy, r_in, a)

        d.line([p_in, p_out], fill=(240, 240, 240, 255), width=max(SS * 2, int(W * 0.006)))

        if is_label:
            txt = str(int(round(vv)))
            bb = d.textbbox((0, 0), txt, font=font_num)
            tw, th = (bb[2] - bb[0]), (bb[3] - bb[1])
            tx, ty = _polar_cw12(cx, cy, r_nums, a)
            d.text((tx - tw / 2 - bb[0], ty - th / 2 - bb[1]), txt, font=font_num, fill=(255, 255, 255, 255))

        v += step

    # units label
    units = (gauge.get("units") or "KTS").strip().upper()
    font_units = fc.get(max(12, int(W * 0.08)), bold=False)
    ub = d.textbbox((0, 0), units, font=font_units)
    uw, uh = (ub[2] - ub[0]), (ub[3] - ub[1])
    d.text(
        (cx - uw / 2 - ub[0], cy + int(W * 0.19) - uh / 2 - ub[1]),
        units,
        font=font_units,
        fill=(240, 240, 240, 255),
    )

    # downsample to final size
    dial = img.resize((size_px, size_px), resample=Image.LANCZOS)
    _ASI_DIAL_CACHE[key] = dial
    return dial


def render_gauge_speed(
    frame: Image.Image,
    rect: Tuple[int, int, int, int],
    value: float,
    unit: str,
    gauge: Dict[str, str],
    s: float,
    fc: FontCache,
) -> None:
    """
    Draw ASI into rect. Needle only is dynamic; dial is cached.
    """
    x, y, w, h = rect
    size = max(64, min(w, h))
    dial = _render_asi_dial(size, gauge, fc)

    # Create overlay for needle (transparent)
    overlay = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(overlay)

    vmin = _parse_float_g(gauge, ["min", "vmin"], 0.0)
    vmax = _parse_float_g(gauge, ["max", "vmax"], 200.0)
    if vmax <= vmin:
        vmax = vmin + 1.0

    start_ang = _parse_float_g(gauge, ["start-angle", "start_angle", "zero-angle", "zero_angle"], 0.0)  # 0=12 o'clock
    sweep = _parse_float_g(gauge, ["sweep-deg", "sweep_deg", "sweep"], 300.0)

    # Convert input to knots if needed (common cases)
    u = (unit or "").strip().lower()
    sp_kts = float(value)
    if u in ("mph", "mp/h"):
        sp_kts = sp_kts * 0.868976
    elif u in ("km/h", "kmh", "kph"):
        sp_kts = sp_kts * 0.539957

    sp_kts = _clamp_f(sp_kts, vmin, vmax)

    cx = cy = size * 0.5
    r_ticks = size * 0.41
    r_hub = size * 0.055

    a = _asi_ang_for(sp_kts, vmin, vmax, start_ang, sweep)

    tip = _polar_cw12(cx, cy, r_ticks - size * 0.06, a)
    left = _polar_cw12(cx, cy, r_hub * 0.55, a - 90.0)
    right = _polar_cw12(cx, cy, r_hub * 0.55, a + 90.0)
    base = _polar_cw12(cx, cy, r_hub * 0.15, a + 180.0)

    d.polygon([left, tip, right, base], fill=(235, 50, 50, 255))
    d.ellipse(
        [cx - r_hub, cy - r_hub, cx + r_hub, cy + r_hub],
        fill=(20, 20, 20, 255),
        outline=(220, 220, 220, 255),
        width=max(2, int(size * 0.01)),
    )

    # Composite dial + needle into frame (centered in rect)
    composed = dial.copy()
    composed.alpha_composite(overlay)

    ox = x + (w - size) // 2
    oy = y + (h - size) // 2
    frame.alpha_composite(composed, (ox, oy))
