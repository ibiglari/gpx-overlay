import argparse
import bisect
import math
import os
import re
import subprocess
import sys
from typing import Dict, List, Tuple


_COMPASS_16 = ("N", "NNE", "NE", "ENE", "E", "ESE", "SE", "SSE", "S", "SSW", "SW", "WSW", "W", "WNW", "NW", "NNW")


def _parse_color_rgba(hex_rgba: str) -> Tuple[int, int, int, int]:
    """Parse a #RRGGBB or #RRGGBBAA string into an RGBA tuple.

    Returns opaque black (0, 0, 0, 255) for empty or invalid input.
    """
    s = (hex_rgba or "").strip()
    if not s:
        return (0, 0, 0, 255)
    if s.startswith("#"):
        s = s[1:]
    if len(s) == 6:
        return (int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16), 255)
    if len(s) == 8:
        return (int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16), int(s[6:8], 16))
    return (0, 0, 0, 255)


def _interp(xs: List[float], ys: List[float], x: float) -> float:
    """Linearly interpolate y(x) given sorted sample points (xs, ys)."""
    n = len(xs)
    if n == 0:
        return 0.0
    if x <= xs[0]:
        return ys[0]
    if x >= xs[-1]:
        return ys[-1]
    i = bisect.bisect_left(xs, x)
    x0 = xs[i - 1]
    x1 = xs[i]
    y0 = ys[i - 1]
    y1 = ys[i]
    if x1 == x0:
        return y1
    f = (x - x0) / (x1 - x0)
    return y0 + (y1 - y0) * f


def _interp_angle_deg(xs: List[float], degs: List[float], x: float) -> float:
    """Interpolate angles in degrees while handling wrap-around at 360°.

    Uses vector interpolation on the unit circle to avoid discontinuities.
    """
    n = len(xs)
    if n == 0:
        return 0.0
    if x <= xs[0]:
        return degs[0]
    if x >= xs[-1]:
        return degs[-1]
    i = bisect.bisect_left(xs, x)
    x0 = xs[i - 1]
    x1 = xs[i]
    a0 = math.radians(degs[i - 1])
    a1 = math.radians(degs[i])
    v0 = (math.cos(a0), math.sin(a0))
    v1 = (math.cos(a1), math.sin(a1))
    if x1 == x0:
        vx, vy = v1
    else:
        f = (x - x0) / (x1 - x0)
        vx = v0[0] * (1 - f) + v1[0] * f
        vy = v0[1] * (1 - f) + v1[1] * f
    if vx == 0.0 and vy == 0.0:
        return degs[i]
    ang = math.degrees(math.atan2(vy, vx))
    return (ang + 360.0) % 360.0


def _parse_float_g(g: Dict[str, str], keys: List[str], default: float) -> float:
    """Look up the first present key in a gauge dict and parse as float."""
    for k in keys:
        v = (g.get(k) or "").strip()
        if v:
            try:
                return float(v)
            except Exception:
                pass
    return float(default)


def _polar_cw12(cx: float, cy: float, r: float, ang_deg_cw12: float) -> Tuple[float, float]:
    """Convert a CW-from-12° polar angle to Cartesian coordinates.

    0° is at 12 o'clock and angles increase clockwise, matching aviation dials.
    """
    # ang_deg_cw12: 0 at 12 o'clock, positive clockwise
    a = math.radians(ang_deg_cw12)
    return (cx + r * math.sin(a), cy - r * math.cos(a))


def _wrap_f(v: float, lo: float, hi: float) -> float:
    span = hi - lo
    if span <= 0.0:
        return lo
    return ((v - lo) % span) + lo


def _fmt_duration(seconds: float) -> str:
    """Format a duration in seconds as HH:MM:SS."""
    s = max(0, int(round(seconds)))
    h = s // 3600
    s %= 3600
    m = s // 60
    s %= 60
    return f"{h:02d}:{m:02d}:{s:02d}"


def _cardinal_16(deg: float) -> str:
    """Convert a heading in degrees to a 16-point compass string."""
    d = float(deg) % 360.0
    idx = int((d + 11.25) // 22.5) % 16
    return _COMPASS_16[idx]


def _ensure_dir(p: str) -> None:
    """Create a directory (and parents) if it does not already exist."""
    os.makedirs(p, exist_ok=True)


def _clamp(v: float, lo: float, hi: float) -> float:
    """Clamp a float value into the inclusive range [lo, hi]."""
    return lo if v < lo else hi if v > hi else v


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    """Parse CLI arguments for the GPX overlay renderer."""
    parser = argparse.ArgumentParser(
        prog=os.path.basename(sys.argv[0]),
        description="Render a video with gauge overlays from a GPX file + XML layout.",
    )

    parser.add_argument(
        "-l", "--layout",
        required=True,
        help="Path to layout XML file (e.g., layout.xml)",
    )
    parser.add_argument(
        "-g", "--gpx",
        required=True,
        help="Path to input GPX file (e.g., track.gpx)",
    )
    parser.add_argument(
        "-o", "--output",
        required=True,
        help="Path to output video file (e.g., output.mov or output.mp4)",
    )

    parser.add_argument(
        "-m", "--max-frames",
        type=int,
        default=None,
        help="Maximum number of frames to render (default: full length)",
    )

    return parser.parse_args(argv)


def ffmpeg_has_encoder(name: str) -> bool:
    """Return True if ffmpeg reports that a given video encoder is available."""
    r = subprocess.run(
        ["ffmpeg", "-hide_banner", "-encoders"],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        check=False,
    )
    # matches lines like: " V..... prores_videotoolbox ..."
    return re.search(rf"^\s*V\.\S*\s+{re.escape(name)}\b", r.stdout, re.MULTILINE) is not None
