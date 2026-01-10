import bisect
from concurrent.futures import ThreadPoolExecutor
import datetime
import io
import math
import os
import threading
import time
from PIL import Image, ImageDraw
from typing import List, Optional, OrderedDict, Tuple

import urllib
import urllib.request
from modules.classes import FontCache, TrackData
from modules.utils import _clamp, _ensure_dir

# --- OpenStreetMap tiles ---
TILE_URL_TEMPLATE = "https://tile.openstreetmap.org/{z}/{x}/{y}.png"
OSM_USER_AGENT = "GPXOverlayVideo/1.0 (+https://chart.aero; contact: contact@aeroluminate.com.au)"
OSM_ATTRIBUTION_TEXT = "© OpenStreetMap contributors"

TILE_CACHE_DIR = "tile_cache"
TILE_CACHE_MIN_TTL_DAYS = 7
TILE_TIMEOUT_S = 15
TILE_MAX_WORKERS = 4  # keep modest

TILE_SIZE = 256
MAX_ZOOM = 19
MERCATOR_LAT_LIMIT = 85.05112878


def _cache_path(z: int, x: int, y: int) -> str:
    """Return the on-disk cache path for a given tile coordinate."""
    return os.path.join(TILE_CACHE_DIR, str(z), str(x), f"{y}.png")


def _tile_is_fresh(path: str, min_ttl_days: int) -> bool:
    """Return True if a cached tile file is younger than the TTL in days."""
    try:
        st = os.stat(path)
        age_s = time.time() - st.st_mtime
        return age_s < (min_ttl_days * 86400)
    except Exception:
        return False


def fetch_tile(z: int, x: int, y: int) -> Image.Image:
    """Fetch a single OSM tile, using on-disk cache with TTL and If-Modified-Since."""
    n = 2 ** z
    x_wrapped = x % n
    y_clamped = int(_clamp(y, 0, n - 1))

    path = _cache_path(z, x_wrapped, y_clamped)
    _ensure_dir(os.path.dirname(path))

    if os.path.exists(path) and _tile_is_fresh(path, TILE_CACHE_MIN_TTL_DAYS):
        return Image.open(path).convert("RGBA")

    url = TILE_URL_TEMPLATE.format(z=z, x=x_wrapped, y=y_clamped)
    req = urllib.request.Request(url)
    req.add_header("User-Agent", OSM_USER_AGENT)

    if os.path.exists(path):
        try:
            ims = datetime.fromtimestamp(os.path.getmtime(path), tz=time.timezone.utc)
            req.add_header("If-Modified-Since", ims.strftime("%a, %d %b %Y %H:%M:%S GMT"))
        except Exception:
            pass

    try:
        with urllib.request.urlopen(req, timeout=TILE_TIMEOUT_S) as resp:
            if hasattr(resp, "status") and resp.status == 304 and os.path.exists(path):
                return Image.open(path).convert("RGBA")

            data = resp.read()
            img = Image.open(io.BytesIO(data)).convert("RGBA")
            try:
                img.save(path)
            except Exception:
                pass
            return img
    except urllib.error.HTTPError as e:
        if e.code == 304 and os.path.exists(path):
            return Image.open(path).convert("RGBA")
        raise


class TileMemCache:
    """Thread-safe small in-memory LRU to avoid re-decoding the same tiles every frame."""
    def __init__(self, max_items: int = 256) -> None:
        self.max_items = max(32, int(max_items))
        self._cache: "OrderedDict[Tuple[int,int,int], Image.Image]" = OrderedDict()
        self._lock = threading.Lock()

    def get(self, z: int, x: int, y: int) -> Image.Image:
        n = 2 ** z
        xw = x % n
        yc = int(_clamp(y, 0, n - 1))
        key = (z, xw, yc)

        with self._lock:
            img = self._cache.get(key)
            if img is not None:
                self._cache.move_to_end(key)
                return img

        img = fetch_tile(z, xw, yc)  # RGBA

        with self._lock:
            self._cache[key] = img
            self._cache.move_to_end(key)
            if len(self._cache) > self.max_items:
                self._cache.popitem(last=False)

        return img


def latlon_to_world_px(lat: float, lon: float, z: int) -> Tuple[float, float]:
    """Convert geographic coordinates to Web Mercator pixel coordinates at zoom z."""
    lat = _clamp(lat, -MERCATOR_LAT_LIMIT, MERCATOR_LAT_LIMIT)
    lon = ((lon + 180.0) % 360.0) - 180.0

    n = 2 ** z
    x = (lon + 180.0) / 360.0 * n * TILE_SIZE

    lat_rad = math.radians(lat)
    y = (1.0 - (math.log(math.tan(lat_rad) + (1.0 / math.cos(lat_rad))) / math.pi)) / 2.0 * n * TILE_SIZE
    return x, y


def pick_zoom_and_view(tr: TrackData, panel_w: int, panel_h: int, pad_px: int) -> Tuple[int, float, float]:
    """Choose a zoom level and world-space view box that fits the full track in the panel."""
    min_lat = min(tr.lat)
    max_lat = max(tr.lat)
    min_lon = min(tr.lon)
    max_lon = max(tr.lon)

    avail_w = max(1, panel_w - 2 * pad_px)
    avail_h = max(1, panel_h - 2 * pad_px)

    best_z = 0
    best_bbox = 1000

    for z in range(MAX_ZOOM, -1, -1):
        x1, y1 = latlon_to_world_px(max_lat, min_lon, z)  # NW
        x2, y2 = latlon_to_world_px(min_lat, max_lon, z)  # SE

        x_min = min(x1, x2)
        x_max = max(x1, x2)
        y_min = min(y1, y2)
        y_max = max(y1, y2)

        bbox_w = x_max - x_min
        bbox_h = y_max - y_min

        if bbox_w <= avail_w and bbox_h <= avail_h:
            best_z = z
            best_bbox = (x_min, y_min, x_max, y_max)
            break

    if best_bbox is None:
        x1, y1 = latlon_to_world_px(max_lat, min_lon, best_z)
        x2, y2 = latlon_to_world_px(min_lat, max_lon, best_z)
        best_bbox = (min(x1, x2), min(y1, y2), max(x1, x2), max(y1, y2))

    x_min, y_min, x_max, y_max = best_bbox
    bbox_w = x_max - x_min
    bbox_h = y_max - y_min

    extra_w = max(0.0, (panel_w - 2 * pad_px) - bbox_w)
    extra_h = max(0.0, (panel_h - 2 * pad_px) - bbox_h)

    top_left_x = x_min - pad_px - extra_w / 2.0
    top_left_y = y_min - pad_px - extra_h / 2.0

    return best_z, top_left_x, top_left_y


def _choose_zoom_and_scale(
    tr: TrackData,
    panel_w: int,
    panel_h: int,
    pad_px: int,
    zoom_override: Optional[int],
    zoom_delta: int,
    zoom_factor: float,
) -> Tuple[int, float]:
    """Combine configured zoom/zoom-delta/zoom-factor into a tile zoom and scale.

    Folds powers of two in the scale factor into the zoom level for sharper tiles.
    """
    z_auto, _tlx, _tly = pick_zoom_and_view(tr, panel_w, panel_h, pad_px)

    if zoom_override is not None:
        z = int(_clamp(int(zoom_override), 0, MAX_ZOOM))
    else:
        z = int(_clamp(int(z_auto + int(zoom_delta)), 0, MAX_ZOOM))

    scale = float(zoom_factor) if zoom_factor else 1.0
    if scale <= 0.0:
        scale = 1.0

    # Fold powers of two into z for better quality
    while scale >= 2.0 and z < MAX_ZOOM:
        scale /= 2.0
        z += 1
    while scale <= 0.5 and z > 0:
        scale *= 2.0
        z -= 1

    return z, scale


class MovingOSMMapRenderer:
    """Per-frame OpenStreetMap panel renderer for the moving map overlay.

    Keeps the current position centered, draws the full track plus the
    already-travelled segment with different styling, a centered marker, and
    OSM attribution text, using a small in-memory tile cache and thread pool.
    """
    def __init__(
        self,
        tr: TrackData,
        panel_w: int,
        panel_h: int,
        pad_px: int,
        border_px: int,
        border_color: Tuple[int, int, int, int],
        bg_color: Tuple[int, int, int, int],
        path_thick_px: int,
        path_border_px: int,
        marker_px: int,
        path_dim_color: Tuple[int, int, int, int],
        path_color: Tuple[int, int, int, int],
        path_border_dim_color: Tuple[int, int, int, int],
        path_border_color: Tuple[int, int, int, int],
        marker_fill_color: Tuple[int, int, int, int],
        marker_outline_color: Tuple[int, int, int, int],
        attribution_text: str,
        fc: FontCache,
        zoom_override: Optional[int],
        zoom_delta: int,
        zoom_factor: float,
        tile_mem_max: int = 256,
    ) -> None:
        self.tr = tr
        self.panel_w = int(panel_w)
        self.panel_h = int(panel_h)
        self.pad_px = int(pad_px)
        self.border_px = int(border_px)
        self.border_color = border_color
        self.bg_color = bg_color
        self.path_thick_px = int(path_thick_px)
        self.path_border_px = int(path_border_px)
        self.marker_px = int(marker_px)
        self.path_dim_color = path_dim_color
        self.path_color = path_color
        self.path_border_dim_color = path_border_dim_color
        self.path_border_color = path_border_color
        self.marker_fill_color = marker_fill_color
        self.marker_outline_color = marker_outline_color
        self.attribution_text = attribution_text

        self.z, self.scale = _choose_zoom_and_scale(
            tr=tr,
            panel_w=panel_w,
            panel_h=panel_h,
            pad_px=pad_px,
            zoom_override=zoom_override,
            zoom_delta=zoom_delta,
            zoom_factor=zoom_factor,
        )

        os.makedirs(TILE_CACHE_DIR, exist_ok=True)
        self.tile_cache = TileMemCache(max_items=tile_mem_max)
        self._ex = ThreadPoolExecutor(max_workers=TILE_MAX_WORKERS)

        # Precompute world coords at chosen integer zoom (saves work per frame)
        self._track_world: List[Tuple[float, float]] = [
            latlon_to_world_px(la, lo, self.z) for la, lo in zip(tr.lat, tr.lon)
        ]

        # Attribution font
        self.attr_font = fc.get(max(12, int(self.panel_h * 0.045)))

    def close(self) -> None:
        """Shut down background tile-fetch worker threads."""
        try:
            self._ex.shutdown(wait=False, cancel_futures=True)
        except Exception:
            pass

    def _compose_tiles(self, top_left_x: float, top_left_y: float, raw_w: int, raw_h: int) -> Image.Image:
        """Assemble a raw RGBA map patch from cached OSM tiles for a world-space view box."""
        x0 = top_left_x
        y0 = top_left_y
        x1 = top_left_x + raw_w
        y1 = top_left_y + raw_h

        tx0 = int(math.floor(x0 / TILE_SIZE))
        ty0 = int(math.floor(y0 / TILE_SIZE))
        tx1 = int(math.floor((x1 - 1) / TILE_SIZE))
        ty1 = int(math.floor((y1 - 1) / TILE_SIZE))

        raw = Image.new("RGBA", (raw_w, raw_h), self.bg_color)

        futs: List[Tuple] = []
        for ty in range(ty0, ty1 + 1):
            for tx in range(tx0, tx1 + 1):
                futs.append((self._ex.submit(self.tile_cache.get, self.z, tx, ty), tx, ty))

        for fut, tx, ty in futs:
            tile = fut.result()
            tile_origin_x = tx * TILE_SIZE
            tile_origin_y = ty * TILE_SIZE

            dst_x = int(round(tile_origin_x - top_left_x))
            dst_y = int(round(tile_origin_y - top_left_y))

            src_x0 = max(0, -dst_x)
            src_y0 = max(0, -dst_y)
            src_x1 = min(TILE_SIZE, raw_w - dst_x)
            src_y1 = min(TILE_SIZE, raw_h - dst_y)
            if src_x1 <= src_x0 or src_y1 <= src_y0:
                continue

            crop = tile.crop((src_x0, src_y0, src_x1, src_y1))
            raw.alpha_composite(crop, (dst_x + src_x0, dst_y + src_y0))

        return raw

    def render(self, center_lat: float, center_lon: float, t_s: float) -> Image.Image:
        """Render a full map panel for the given center position and time.

        Scales/tiles OSM imagery, draws the full and travelled track segments,
        centers a marker, applies attribution text, and draws an optional
        border, returning an RGBA panel to composite into the main frame.
        """
        raw_w = int(math.ceil(self.panel_w / self.scale))
        raw_h = int(math.ceil(self.panel_h / self.scale))

        cx, cy = latlon_to_world_px(center_lat, center_lon, self.z)
        top_left_x = cx - raw_w * 0.5
        top_left_y = cy - raw_h * 0.5

        raw = self._compose_tiles(top_left_x, top_left_y, raw_w, raw_h)

        if abs(self.scale - 1.0) > 1e-6:
            panel = raw.resize((self.panel_w, self.panel_h), resample=Image.BILINEAR)
        else:
            panel = raw

        d = ImageDraw.Draw(panel)

        # Track -> panel coords
        pts_all = [((wx - top_left_x) * self.scale, (wy - top_left_y) * self.scale) for (wx, wy) in self._track_world]

        if len(pts_all) >= 2:
            # Full track (dim)
            if self.path_border_px > 0:
                d.line(
                    pts_all,
                    fill=self.path_border_dim_color,
                    width=self.path_thick_px + 2 * self.path_border_px,
                    joint="curve",
                )
            d.line(pts_all, fill=self.path_dim_color, width=self.path_thick_px, joint="curve")

            # Travelled (bright)
            k = bisect.bisect_right(self.tr.times_s, t_s)
            k = max(2, min(k, len(pts_all)))
            pts_done = pts_all[:k]
            if self.path_border_px > 0:
                d.line(
                    pts_done,
                    fill=self.path_border_color,
                    width=self.path_thick_px + 2 * self.path_border_px,
                    joint="curve",
                )
            d.line(pts_done, fill=self.path_color, width=self.path_thick_px, joint="curve")

        # Marker: centered
        cxp = self.panel_w // 2
        cyp = self.panel_h // 2
        r = max(4, self.marker_px // 2)
        outline_w = max(2, r // 6)
        d.ellipse(
            [cxp - r, cyp - r, cxp + r, cyp + r],
            fill=self.marker_fill_color,
            outline=self.marker_outline_color,
            width=outline_w,
        )

        # Attribution
        bbox = d.textbbox((0, 0), self.attribution_text, font=self.attr_font)
        tw = bbox[2] - bbox[0]
        th = bbox[3] - bbox[1]
        ax = self.panel_w - 8 - tw
        ay = self.panel_h - 8 - th
        d.rectangle([ax - 6, ay - 4, ax + tw + 6, ay + th + 4], fill=(0, 0, 0, 140))
        d.text((ax, ay), self.attribution_text, font=self.attr_font, fill=(255, 255, 255, 255))

        # Border
        if self.border_px > 0:
            d.rectangle([0, 0, self.panel_w - 1, self.panel_h - 1], outline=self.border_color, width=self.border_px)

        return panel
