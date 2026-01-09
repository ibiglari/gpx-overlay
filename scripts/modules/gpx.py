from datetime import datetime
import math
import statistics
from modules.classes import TrackData
from typing import List, Optional, Tuple
import xml.etree.ElementTree as ET

# Smoothing windows (seconds). Larger = smoother but more lag.
# (Used as "display smoothing", and also as a reference window for self-tuned filtering.)
SPEED_WINDOW_S = 3.0
VSPEED_WINDOW_S = 3.0
MIN_WINDOW_DT_S = 0.8

EARTH_R_M = 6371000.0
# Gap handling derived from data cadence
GAP_BREAK_MIN_S = 10.0
GAP_BREAK_MULT = 12.0  # gap if dt > max(GAP_BREAK_MIN_S, GAP_BREAK_MULT*median_dt)

MOTION_METHOD = "kalman_rts"  # "kalman_rts" (recommended) or "theil_sen" (fallback)

# Isolated speed spike -> segment break (prevents smoothing from creating nonsense)
SPEED_SPIKE_SIGMAS = 3.0
SPEED_SPIKE_NEIGHBOR_RATIO = 0.6

# Kalman floors/caps (numerical stability + avoids degenerate estimates)
KALMAN_POS_NOISE_FLOOR_M = 0.25
KALMAN_ALT_NOISE_FLOOR_M = 0.25
KALMAN_PROC_NOISE_FLOOR_MPS2 = 0.05
KALMAN_PROC_NOISE_CEIL_MPS2 = 25.0

# Used only to estimate process noise robustly (median prefilter size). Not per-file tuning.
KALMAN_PREFILTER_WINDOW_S = 3.0

# Display shimmer killer (works with irregular sampling). 0 disables.
DISPLAY_EMA_TAU_S = 0.8

MAX_SLOPE_POINTS = 25  # cap points used in robust slope window (perf)


def _wrap_lon(lon: float) -> float:
    """Wrap a longitude into the [-180, 180) degree range."""
    return ((lon + 180.0) % 360.0) - 180.0


def _equirect_project_m(
    lat_deg: float,
    lon_deg_unwrapped: float,
    lat0_deg: float,
    lon0_deg_unwrapped: float
) -> Tuple[float, float]:
    """Project lat/lon (degrees) into local equirectangular metres around a reference point."""
    lat0r = math.radians(lat0_deg)
    x = EARTH_R_M * math.cos(lat0r) * math.radians(lon_deg_unwrapped - lon0_deg_unwrapped)
    y = EARTH_R_M * math.radians(lat_deg - lat0_deg)
    return x, y


def _equirect_unproject_deg(x_m: float, y_m: float, lat0_deg: float, lon0_deg_unwrapped: float) -> Tuple[float, float]:
    """Invert _equirect_project_m, returning (lat, lon) in degrees with wrapped longitude."""
    lat = lat0_deg + math.degrees(y_m / EARTH_R_M)
    lon = lon0_deg_unwrapped + math.degrees(x_m / (EARTH_R_M * math.cos(math.radians(lat0_deg)) + 1e-18))
    return lat, _wrap_lon(lon)


def _running_median(vals: List[float], k: int) -> List[float]:
    """Median filter in sample domain (k odd). Used only for robust process-noise estimation."""
    if not vals:
        return []
    k = int(k)
    if k <= 1:
        return [float(v) for v in vals]
    if k % 2 == 0:
        k += 1
    half = k // 2
    out: List[float] = []
    for i in range(len(vals)):
        begin = max(0, i - half)
        end = min(len(vals), i + half + 1)
        out.append(float(statistics.median(vals[begin:end])))
    return out


def _median(vals: List[float]) -> float:
    if not vals:
        return 0.0
    return float(statistics.median(vals))


def _mad_sigma(vals: List[float]) -> float:
    """Robust sigma estimate from MAD (scaled)."""
    if not vals:
        return 0.0
    med = float(statistics.median(vals))
    mad = float(statistics.median([abs(v - med) for v in vals]))
    return 1.4826 * mad


def _unwrap_longitudes(lon_deg: List[float]) -> List[float]:
    """Unwrap longitudes so successive deltas are within [-180, 180]."""
    if not lon_deg:
        return []
    out = [float(lon_deg[0])]
    for i in range(1, len(lon_deg)):
        v = float(lon_deg[i])
        prev = out[-1]
        # shift by multiples of 360 to minimize delta
        while (v - prev) > 180.0:
            v -= 360.0
        while (v - prev) < -180.0:
            v += 360.0
        out.append(v)
    return out


def _ema_time_based(times_s: List[float], series: List[float], tau_s: float) -> List[float]:
    """Time-based EMA: alpha depends on dt, so it works with irregular sampling."""
    if tau_s <= 1e-9 or len(series) < 2:
        return series[:]
    out = [float(series[0])]
    for i in range(1, len(series)):
        dt = times_s[i] - times_s[i - 1]
        if dt <= 0.0:
            out.append(out[-1])
            continue
        alpha = 1.0 - math.exp(-dt / tau_s)
        out.append(out[-1] + alpha * (series[i] - out[-1]))
    return out


def _collapse_duplicate_timestamps(
    times: List[datetime],
    lat: List[float],
    lon: List[float],
    ele: List[float],
) -> Tuple[List[datetime], List[float], List[float], List[float]]:
    """Merge points with identical timestamps using median lat/lon/ele. Keeps chronological ordering."""
    n = len(times)
    if n == 0:
        return [], [], [], []
    idx = sorted(range(n), key=lambda i: times[i])
    times_s = [times[i] for i in idx]
    lat_s = [lat[i] for i in idx]
    lon_s = [lon[i] for i in idx]
    ele_s = [ele[i] for i in idx]

    out_t: List[datetime] = []
    out_lat: List[float] = []
    out_lon: List[float] = []
    out_ele: List[float] = []

    i = 0
    while i < n:
        t = times_s[i]
        j = i + 1
        while j < n and times_s[j] == t:
            j += 1
        out_t.append(t)
        out_lat.append(_median(lat_s[i:j]))
        out_lon.append(_median(lon_s[i:j]))
        out_ele.append(_median(ele_s[i:j]))
        i = j

    return out_t, out_lat, out_lon, out_ele


def _estimate_measurement_sigma(
    times_s: List[float],
    meas: List[float],
    breaks: List[bool],
    gap_break_s: float,
    floor: float,
) -> float:
    """Estimate measurement noise from residual to local linear interpolation (robust)."""
    res: List[float] = []
    n = len(times_s)
    for i in range(1, n - 1):
        if breaks[i] or breaks[i + 1]:
            continue
        dt0 = times_s[i] - times_s[i - 1]
        dt1 = times_s[i + 1] - times_s[i]
        if dt0 <= 0.0 or dt1 <= 0.0:
            continue
        if dt0 > gap_break_s or dt1 > gap_break_s:
            continue
        f = dt0 / (dt0 + dt1)
        pred = meas[i - 1] + (meas[i + 1] - meas[i - 1]) * f
        res.append(meas[i] - pred)
    sig = _mad_sigma(res)
    if sig < floor:
        sig = floor
    return float(sig)


def _estimate_process_sigma_accel(
    times_s: List[float],
    pos: List[float],
    breaks: List[bool],
    gap_break_s: float,
    prefilter_k: int,
    floor: float,
    ceil: float,
) -> float:
    """Estimate process noise (accel sigma) from robust accel of median-prefiltered position."""
    n = len(times_s)
    if n < 4:
        return float(floor)

    p = _running_median(pos, prefilter_k)

    v: List[float] = []
    dtv: List[float] = []
    for i in range(1, n):
        if breaks[i]:
            continue
        dt = times_s[i] - times_s[i - 1]
        if dt <= 0.0 or dt > gap_break_s:
            continue
        v.append((p[i] - p[i - 1]) / dt)
        dtv.append(dt)

    if len(v) < 3:
        return float(floor)

    a: List[float] = []
    for i in range(1, len(v)):
        dt_avg = 0.5 * (dtv[i] + dtv[i - 1])
        if dt_avg <= 0.0:
            continue
        a.append((v[i] - v[i - 1]) / dt_avg)

    sig = _mad_sigma(a)
    if sig < floor:
        sig = floor
    if sig > ceil:
        sig = ceil
    return float(sig)


def _kalman_cv_1d_rts(
    times_s: List[float],
    meas: List[float],
    breaks: List[bool],
    sigma_pos: float,
    sigma_accel: float,
) -> Tuple[List[float], List[float]]:
    """
    1D constant-velocity Kalman filter with RTS smoothing.
    State: [pos, vel]
    Measurement: pos
    """
    n = len(times_s)
    if n == 0:
        return [], []
    if n == 1:
        return [float(meas[0])], [0.0]

    R = float(sigma_pos) * float(sigma_pos)
    q = float(sigma_accel) * float(sigma_accel)

    # Forward filter storage
    xf = [0.0] * n
    vf = [0.0] * n
    P00f = [0.0] * n
    P01f = [0.0] * n
    P11f = [0.0] * n

    # Predicted (for RTS)
    xp = [0.0] * n
    vp = [0.0] * n
    P00p = [0.0] * n
    P01p = [0.0] * n
    P11p = [0.0] * n

    def init_at(i: int) -> Tuple[float, float, float, float, float]:
        # Initialize with measurement, zero velocity; generous velocity variance from cadence
        dt_hint = 1.0
        if i + 1 < n:
            dt_hint = max(1e-3, times_s[i + 1] - times_s[i])
        elif i > 0:
            dt_hint = max(1e-3, times_s[i] - times_s[i - 1])
        x0 = float(meas[i])
        v0 = 0.0
        P00 = R
        vel_var = (10.0 * sigma_pos / dt_hint) ** 2
        P01 = 0.0
        P11 = max(vel_var, 1e-6)
        return x0, v0, P00, P01, P11

    x, v, P00, P01, P11 = init_at(0)

    for i in range(n):
        if i == 0 or breaks[i]:
            if i != 0:
                x, v, P00, P01, P11 = init_at(i)
            xf[i], vf[i] = x, v
            P00f[i], P01f[i], P11f[i] = P00, P01, P11
            xp[i], vp[i] = x, v
            P00p[i], P01p[i], P11p[i] = P00, P01, P11
            continue

        dt = times_s[i] - times_s[i - 1]
        if dt <= 0.0:
            xf[i], vf[i] = x, v
            P00f[i], P01f[i], P11f[i] = P00, P01, P11
            xp[i], vp[i] = x, v
            P00p[i], P01p[i], P11p[i] = P00, P01, P11
            continue

        # Predict
        x_pred = x + v * dt
        v_pred = v

        dt2 = dt * dt
        dt3 = dt2 * dt
        dt4 = dt2 * dt2

        Q00 = q * dt4 / 4.0
        Q01 = q * dt3 / 2.0
        Q11 = q * dt2

        P00_pred = P00 + 2.0 * dt * P01 + dt2 * P11 + Q00
        P01_pred = P01 + dt * P11 + Q01
        P11_pred = P11 + Q11

        xp[i], vp[i] = x_pred, v_pred
        P00p[i], P01p[i], P11p[i] = P00_pred, P01_pred, P11_pred

        # Update
        innov = float(meas[i]) - x_pred
        S = P00_pred + R
        if S <= 1e-12:
            K0 = 0.0
            K1 = 0.0
        else:
            K0 = P00_pred / S
            K1 = P01_pred / S

        x = x_pred + K0 * innov
        v = v_pred + K1 * innov

        P00 = (1.0 - K0) * P00_pred
        P01 = (1.0 - K0) * P01_pred
        P11 = P11_pred - K1 * P01_pred

        xf[i], vf[i] = x, v
        P00f[i], P01f[i], P11f[i] = P00, P01, P11

    # RTS backward smoothing
    xs = xf[:]
    vs = vf[:]

    for i in range(n - 2, -1, -1):
        if breaks[i + 1]:
            continue
        dt = times_s[i + 1] - times_s[i]
        if dt <= 0.0:
            continue

        a = P00p[i + 1]
        b = P01p[i + 1]
        c = P11p[i + 1]
        det = a * c - b * b
        if det <= 1e-18:
            continue
        inv00 = c / det
        inv01 = -b / det
        inv11 = a / det

        # M = P_f * F^T; F^T = [[1,0],[dt,1]]
        P00 = P00f[i]
        P01 = P01f[i]
        P11 = P11f[i]

        M00 = P00 + P01 * dt
        M01 = P01
        M10 = P01 + P11 * dt
        M11 = P11

        C00 = M00 * inv00 + M01 * inv01
        C01 = M00 * inv01 + M01 * inv11
        C10 = M10 * inv00 + M11 * inv01
        C11 = M10 * inv01 + M11 * inv11

        dx = xs[i + 1] - xp[i + 1]
        dv = vs[i + 1] - vp[i + 1]

        xs[i] = xf[i] + C00 * dx + C01 * dv
        vs[i] = vf[i] + C10 * dx + C11 * dv

    return xs, vs


def _parse_iso_time(ts: str) -> datetime:
    t = ts.strip()
    if t.endswith("Z"):
        t = t[:-1] + "+00:00"
    return datetime.fromisoformat(t)


def _haversine_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    R = 6371000.0
    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlambda = math.radians(lon2 - lon1)
    a = math.sin(dphi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlambda / 2) ** 2
    c = 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))
    return R * c


def _bearing_deg(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)
    dlambda = math.radians(lon2 - lon1)
    y = math.sin(dlambda) * math.cos(phi2)
    x = math.cos(phi1) * math.sin(phi2) - math.sin(phi1) * math.cos(phi2) * math.cos(dlambda)
    brng = math.degrees(math.atan2(y, x))
    return (brng + 360.0) % 360.0


def _thin_indices(j: int, k: int, max_points: int) -> List[int]:
    """Subsample indices in [j, k] so at most max_points are used for slope."""
    m = (k - j + 1)
    if m <= max_points:
        return list(range(j, k + 1))
    step = int(math.ceil(m / max_points))
    inds = list(range(j, k + 1, step))
    if inds[-1] != k:
        inds.append(k)
    return inds


def _theil_sen_slope(times_s: List[float], values: List[float], j: int, k: int) -> Optional[float]:
    """Robust Theil–Sen slope estimate over a limited window [j, k]."""
    if k <= j:
        return None
    inds = _thin_indices(j, k, MAX_SLOPE_POINTS)
    slopes: List[float] = []
    for a in range(len(inds) - 1):
        i = inds[a]
        ti = times_s[i]
        vi = values[i]
        for b in range(a + 1, len(inds)):
            r = inds[b]
            dt = times_s[r] - ti
            if dt <= 0.0:
                continue
            slopes.append((values[r] - vi) / dt)
    if not slopes:
        return None
    return float(statistics.median(slopes))


def _window_bounds_no_gap(times_s: List[float], i: int, half_window_s: float, gap_break_s: float) -> Tuple[int, int]:
    """Find a time window around index i bounded by gaps and half_window_s."""
    n = len(times_s)
    t0 = times_s[i]

    j = i
    while j > 0:
        if (t0 - times_s[j - 1]) > half_window_s:
            break
        if (times_s[j] - times_s[j - 1]) > gap_break_s:
            break
        j -= 1

    k = i
    while k + 1 < n:
        if (times_s[k + 1] - t0) > half_window_s:
            break
        if (times_s[k + 1] - times_s[k]) > gap_break_s:
            break
        k += 1

    return j, k


def _robust_local_slope(
    times_s: List[float],
    values: List[float],
    i: int,
    half_window_s: float,
    min_window_dt_s: float,
    gap_break_s: float,
) -> float:
    """Estimate a local derivative using adaptive windows and Theil–Sen if possible."""
    n = len(times_s)
    if n < 2:
        return 0.0

    j, k = _window_bounds_no_gap(times_s, i, half_window_s, gap_break_s)
    if k <= j:
        for r in range(i + 1, n):
            dt = times_s[r] - times_s[i]
            if dt > 0.0:
                return (values[r] - values[i]) / dt
        for prev_idx in range(i - 1, -1, -1):
            dt = times_s[i] - times_s[prev_idx]
            if dt > 0.0:
                return (values[i] - values[prev_idx]) / dt
        return 0.0

    dt_span = times_s[k] - times_s[j]
    if dt_span < min_window_dt_s:
        if i + 1 <= k and (times_s[i + 1] - times_s[i]) > 0.0:
            return (values[i + 1] - values[i]) / (times_s[i + 1] - times_s[i])
        if i - 1 >= j and (times_s[i] - times_s[i - 1]) > 0.0:
            return (values[i] - values[i - 1]) / (times_s[i] - times_s[i - 1])
        return 0.0

    s = _theil_sen_slope(times_s, values, j, k)
    if s is None:
        if i + 1 < n and (times_s[i + 1] - times_s[i]) > 0.0:
            return (values[i + 1] - values[i]) / (times_s[i + 1] - times_s[i])
        return 0.0

    return float(s)


def load_gpx_track(path: str) -> TrackData:
    """Load a GPX file and return smoothed, gap-aware TrackData for rendering.

    Handles duplicate timestamps, longitude unwrapping, robust motion estimation
    (Kalman RTS by default or Theil–Sen fallback), and computes speed,
    vertical speed, and heading time series in TrackData.
    """
    tree = ET.parse(path)
    root = tree.getroot()
    ns = {"gpx": "http://www.topografix.com/GPX/1/1"}

    tps = root.findall(".//gpx:trkpt", ns)

    lat: List[float] = []
    lon: List[float] = []
    ele: List[float] = []
    times: List[datetime] = []

    for tp in tps:
        if "lat" not in tp.attrib or "lon" not in tp.attrib:
            continue

        time_el = tp.find("gpx:time", ns)
        if time_el is None or not (time_el.text or "").strip():
            continue

        lt = float(tp.attrib["lat"])
        ln = float(tp.attrib["lon"])
        t = _parse_iso_time(time_el.text)

        ele_el = tp.find("gpx:ele", ns)
        e = float(ele_el.text) if (ele_el is not None and (ele_el.text or "").strip()) else 0.0

        lat.append(lt)
        lon.append(ln)
        ele.append(e)
        times.append(t)

    if len(times) < 2:
        raise RuntimeError("GPX does not contain enough trackpoints with timestamps")

    # 1) Collapse duplicate timestamps (critical for dt=0)
    times, lat, lon, ele = _collapse_duplicate_timestamps(times, lat, lon, ele)

    if len(times) < 2:
        raise RuntimeError("GPX collapsed to <2 unique timestamps")

    # 2) Build time axis (seconds from start)
    t0 = times[0]
    times_s = [(t - t0).total_seconds() for t in times]
    n = len(times_s)

    # 3) Unwrap longitude to avoid dateline jumps being treated as teleports
    lon_u = _unwrap_longitudes(lon)

    # 4) Sampling cadence + adaptive gap threshold
    dts_pos = [times_s[i] - times_s[i - 1] for i in range(1, n) if (times_s[i] - times_s[i - 1]) > 0.0]
    med_dt = _median(dts_pos) if dts_pos else 1.0
    gap_break_s = max(GAP_BREAK_MIN_S, GAP_BREAK_MULT * med_dt)

    # Segment breaks (start-of-segment flags)
    breaks = [False] * n
    breaks[0] = True

    # Break on large time gaps
    for i in range(1, n):
        if (times_s[i] - times_s[i - 1]) > gap_break_s:
            breaks[i] = True

    # Prepare projection for motion derivation
    lat0 = _median(lat)
    lon0_u = _median(lon_u)
    x_m = [0.0] * n
    y_m = [0.0] * n
    for i in range(n):
        x_m[i], y_m[i] = _equirect_project_m(lat[i], lon_u[i], lat0, lon0_u)

    # Break on isolated “teleport” speed spikes (single-sample anomalies)
    seg_speed: List[float] = []
    seg_valid: List[bool] = []
    for i in range(1, n):
        if breaks[i]:
            seg_speed.append(0.0)
            seg_valid.append(False)
            continue
        dt = times_s[i] - times_s[i - 1]
        if dt <= 0.0 or dt > gap_break_s:
            seg_speed.append(0.0)
            seg_valid.append(False)
            continue
        dx = x_m[i] - x_m[i - 1]
        dy = y_m[i] - y_m[i - 1]
        seg_speed.append(math.hypot(dx, dy) / dt)
        seg_valid.append(True)

    speed_vals = [seg_speed[i] for i in range(len(seg_speed)) if seg_valid[i]]
    if len(speed_vals) >= 20:
        med_sp = _median(speed_vals)
        sig_sp = _mad_sigma(speed_vals)
        if sig_sp <= 1e-9:
            # if essentially constant, don't do spike breaking
            thresh = float("inf")
        else:
            thresh = med_sp + SPEED_SPIKE_SIGMAS * sig_sp

        # spike if high and neighbors much lower (isolated)
        for i in range(1, n):
            if breaks[i]:
                continue
            si = seg_speed[i - 1] if (i - 1) < len(seg_speed) else 0.0
            if not (si > thresh):
                continue

            prev_ok = True
            next_ok = True

            if i - 2 >= 0 and seg_valid[i - 2]:
                prev_ok = seg_speed[i - 2] < (thresh * SPEED_SPIKE_NEIGHBOR_RATIO)
            if i < len(seg_speed) and seg_valid[i]:
                next_ok = seg_speed[i] < (thresh * SPEED_SPIKE_NEIGHBOR_RATIO)

            if prev_ok and next_ok:
                breaks[i] = True  # start a new segment here

    # If user chooses fallback, keep it available
    if MOTION_METHOD.strip().lower() == "theil_sen":
        # cumdist with adaptive gap (avoid accumulating across gaps)
        cumdist_m = [0.0] * n
        for i in range(1, n):
            dt = times_s[i] - times_s[i - 1]
            if dt <= 0.0 or dt > gap_break_s:
                cumdist_m[i] = cumdist_m[i - 1]
                continue
            cumdist_m[i] = cumdist_m[i - 1] + _haversine_m(lat[i - 1], lon[i - 1], lat[i], lon[i])

        # heading from adjacent points
        heading_deg = [0.0] * n
        for i in range(1, n):
            dt = times_s[i] - times_s[i - 1]
            if dt > 0.0 and dt <= gap_break_s:
                heading_deg[i - 1] = _bearing_deg(lat[i - 1], lon[i - 1], lat[i], lon[i])
            else:
                heading_deg[i - 1] = heading_deg[i - 2] if i >= 2 else 0.0
        heading_deg[-1] = heading_deg[-2] if n >= 2 else 0.0

        # windows relative to cadence
        speed_window_s = max(SPEED_WINDOW_S, 2.5 * med_dt)
        vs_window_s = max(VSPEED_WINDOW_S, 2.5 * med_dt)
        min_dt_span = max(MIN_WINDOW_DT_S, 1.8 * med_dt)

        speed_mps = [0.0] * n
        vspeed_mps = [0.0] * n
        for i in range(n):
            sp = _robust_local_slope(times_s, cumdist_m, i, 0.5 * speed_window_s, min_dt_span, gap_break_s)
            vz = _robust_local_slope(times_s, ele, i, 0.5 * vs_window_s, min_dt_span, gap_break_s)
            speed_mps[i] = max(0.0, sp)
            vspeed_mps[i] = vz

        if DISPLAY_EMA_TAU_S > 1e-9:
            tau = max(DISPLAY_EMA_TAU_S, 1.2 * med_dt)
            speed_mps = _ema_time_based(times_s, speed_mps, tau)
            vspeed_mps = _ema_time_based(times_s, vspeed_mps, tau)

        return TrackData(
            t0=t0,
            times_s=times_s,
            lat=lat,
            lon=lon,
            ele_m=ele,
            speed_mps=speed_mps,
            vspeed_mps=vspeed_mps,
            heading_deg=heading_deg,
        )

    # =========================
    # Kalman + RTS smoothing (recommended)
    # =========================

    # Pre-filter length for robust accel noise estimation
    pre_w_s = max(KALMAN_PREFILTER_WINDOW_S, 2.5 * med_dt)
    pre_k = max(3, int(round(pre_w_s / max(1e-9, med_dt))) * 2 + 1)
    pre_k = min(pre_k, 101)  # perf guard

    # Measurement noise (pos)
    sig_x = _estimate_measurement_sigma(times_s, x_m, breaks, gap_break_s, KALMAN_POS_NOISE_FLOOR_M)
    sig_y = _estimate_measurement_sigma(times_s, y_m, breaks, gap_break_s, KALMAN_POS_NOISE_FLOOR_M)
    sig_z = _estimate_measurement_sigma(times_s, ele, breaks, gap_break_s, KALMAN_ALT_NOISE_FLOOR_M)

    # Process noise (accel)
    sig_ax = _estimate_process_sigma_accel(
        times_s, x_m, breaks, gap_break_s, pre_k,
        KALMAN_PROC_NOISE_FLOOR_MPS2, KALMAN_PROC_NOISE_CEIL_MPS2
    )
    sig_ay = _estimate_process_sigma_accel(
        times_s, y_m, breaks, gap_break_s, pre_k,
        KALMAN_PROC_NOISE_FLOOR_MPS2, KALMAN_PROC_NOISE_CEIL_MPS2
    )
    # Use one accel sigma for horizontal (robust median)
    sig_a_xy = _median([sig_ax, sig_ay])

    sig_az = _estimate_process_sigma_accel(
        times_s, ele, breaks, gap_break_s, pre_k,
        KALMAN_PROC_NOISE_FLOOR_MPS2, KALMAN_PROC_NOISE_CEIL_MPS2
    )

    # Smooth
    x_s, vx_s = _kalman_cv_1d_rts(times_s, x_m, breaks, sig_x, sig_a_xy)
    y_s, vy_s = _kalman_cv_1d_rts(times_s, y_m, breaks, sig_y, sig_a_xy)
    z_s, vz_s = _kalman_cv_1d_rts(times_s, ele, breaks, sig_z, sig_az)

    # Convert smoothed XY back to lat/lon
    lat_s: List[float] = [0.0] * n
    lon_s: List[float] = [0.0] * n
    for i in range(n):
        la, lo = _equirect_unproject_deg(x_s[i], y_s[i], lat0, lon0_u)
        lat_s[i] = la
        lon_s[i] = lo

    # Derived speed and heading from smoothed velocities
    speed_mps = [0.0] * n
    heading_deg = [0.0] * n

    last_hdg = 0.0
    for i in range(n):
        vx = vx_s[i]
        vy = vy_s[i]
        sp = math.hypot(vx, vy)
        speed_mps[i] = max(0.0, sp)

        # Heading: atan2(East, North)
        if sp > 0.2:
            hdg = (math.degrees(math.atan2(vx, vy)) + 360.0) % 360.0
            last_hdg = hdg
        heading_deg[i] = last_hdg

    vspeed_mps = [float(v) for v in vz_s]

    # Optional shimmer killer for display (time-based, generic)
    if DISPLAY_EMA_TAU_S > 1e-9:
        tau = max(DISPLAY_EMA_TAU_S, 1.2 * med_dt)
        speed_mps = _ema_time_based(times_s, speed_mps, tau)
        vspeed_mps = _ema_time_based(times_s, vspeed_mps, tau)
        # heading left as-is (it’s already derived from smoothed velocity)

    return TrackData(
        t0=t0,
        times_s=times_s,
        lat=lat_s,
        lon=lon_s,
        ele_m=z_s,
        speed_mps=speed_mps,
        vspeed_mps=vspeed_mps,
        heading_deg=heading_deg,
    )
