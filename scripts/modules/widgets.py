from datetime import datetime
from typing import Dict, Optional, Tuple

from modules.classes import TrackData
from modules.utils import _cardinal_16, _fmt_duration, _interp, _interp_angle_deg


def _norm_widget_type(wtype: str, unit: str) -> Tuple[str, str]:
    """Normalize a widget type/unit pair to canonical internal names.

    Handles aliases like "kts"/"gs"/"vsi" and fills in default units when
    omitted, returning (normalized_type, normalized_unit).
    """
    wt = (wtype or "").strip().lower().replace("-", "_")
    ul = (unit or "").strip().lower()

    if wt in ("kts", "kt", "knots", "knot", "kn"):
        wt = "speed"
        if not ul:
            ul = "kts"
    if wt in ("fpm", "ftmin", "ft_per_min", "ft_min"):
        wt = "vspeed"
        if not ul:
            ul = "fpm"
    if wt in ("groundspeed", "ground_speed", "gs", "spd"):
        wt = "speed"
    if wt in ("verticalspeed", "vertical_speed", "vsi", "vs"):
        wt = "vspeed"

    return wt, ul


def _widget_numeric(wtype: str, unit: str, t_s: float, tr: TrackData) -> Tuple[Optional[float], str]:
    """Return the numeric value for a widget at time t_s plus display unit.

    Pulls the underlying quantity from TrackData (speed, altitude, vspeed,
    heading), converts it into the requested display units, and returns
    (value_in_display_units, normalized_unit_string).
    """
    wt = (wtype or "").strip().lower().replace("-", "_")
    ul = (unit or "").strip().lower()

    # type aliases (same as your existing code)
    if wt in ("kts", "kt", "knots", "knot", "kn"):
        wt = "speed"
        if not ul:
            ul = "kts"
    if wt in ("fpm", "ftmin", "ft_per_min", "ft_min"):
        wt = "vspeed"
        if not ul:
            ul = "fpm"
    if wt in ("groundspeed", "ground_speed", "gs", "spd"):
        wt = "speed"
    if wt in ("verticalspeed", "vertical_speed", "vsi", "vs"):
        wt = "vspeed"

    if wt == "speed":
        sp_mps = _interp(tr.times_s, tr.speed_mps, t_s)
        if ul in ("mph", "mp/h"):
            return sp_mps * 2.2369362920544, "mph"
        if ul in ("kmh", "km/h", "kph"):
            return sp_mps * 3.6, "km/h"
        if ul in ("kts", "kt", "knots", "knot", "kn"):
            return sp_mps * 1.9438444924406, "kts"
        return sp_mps, (ul or "m/s")

    if wt == "elevation":
        alt_m = _interp(tr.times_s, tr.ele_m, t_s)
        if ul in ("ft", "feet"):
            return alt_m * 3.2808398950131, "ft"
        return alt_m, (ul or "m")

    if wt == "vspeed":
        vs_mps = _interp(tr.times_s, tr.vspeed_mps, t_s)
        if ul in ("fpm", "ft/min", "ft/minute", "feet/min", "feet/minute"):
            vs_fpm = vs_mps * 196.8503937007874
            vs_fpm = 50.0 * round(vs_fpm / 50.0)  # snap to 50 fpm
            return vs_fpm, "fpm"
        return vs_mps, (ul or "m/s")

    if wt == "heading":
        # numeric degrees (0..360)
        hdg = _interp_angle_deg(tr.times_s, tr.heading_deg, t_s)
        return hdg, (ul or "deg")

    return None, ul


def _gauge_conf_key(gauge: Dict[str, str]) -> Tuple[Tuple[str, str], ...]:
    """Build a stable hashable key for a gauge configuration dict."""
    # stable cache key
    return tuple(sorted((str(k), str(v)) for k, v in (gauge or {}).items()))


def _widget_value(
    wtype: str,
    unit: str,
    fmt: Optional[str],
    t_abs: datetime,
    t_s: float,
    tr: TrackData
) -> str:
    """Format a widget's value as a display string at a given time.

    Uses TrackData and time information to compute numeric values, then applies
    type-specific formatting for speed, altitude, vertical speed, heading,
    clock/date, or elapsed duration.
    """
    wt, ul = _norm_widget_type(wtype, unit)

    # type aliases
    if wt in ("kts", "kt", "knots", "knot", "kn"):
        wt = "speed"
        if not ul:
            ul = "kts"
    if wt in ("fpm", "ftmin", "ft_per_min", "ft_min"):
        wt = "vspeed"
        if not ul:
            ul = "fpm"
    if wt in ("groundspeed", "ground_speed", "gs", "spd"):
        wt = "speed"
    if wt in ("verticalspeed", "vertical_speed", "vsi", "vs"):
        wt = "vspeed"

    if wt in ("speed", "elevation", "vspeed"):
        v, ul2 = _widget_numeric(wtype, unit, t_s, tr)
        if v is None:
            return ""

        if wt == "speed":
            # same formatting behavior as before
            if ul2 in ("mph", "km/h", "kts"):
                return f"{v:0.0f}"
            return f"{v:0.1f}"

        if wt == "elevation":
            # same formatting behavior as before
            if ul2 == "ft":
                return f"{v:0.0f}"
            return f"{v:0.0f}"

        # wt == "vspeed"
        # if it's fpm, it is already snapped to 50 fpm above; format as integer
        if ul2 == "fpm":
            return f"{v:0.0f}"
        return f"{v:0.1f}"

    if wt == "heading":
        hdg_deg, _ul2 = _widget_numeric(wtype, unit, t_s, tr)
        if hdg_deg is None:
            return ""
        deg_i = int(round(hdg_deg)) % 360
        return f"{_cardinal_16(deg_i)} ({deg_i:03d})"

    if wt == "time":
        return t_abs.strftime(fmt or "%H:%M:%S")

    if wt == "date":
        return t_abs.strftime(fmt or "%Y-%m-%d")

    if wt == "duration":
        return _fmt_duration(t_s)

    return ""
