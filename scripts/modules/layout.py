from typing import Dict, Tuple
import os
import re
from modules.classes import MapOverlay, PlacedMap, PlacedWidget, Widget
from typing import List, Optional
import xml.etree.ElementTree as ET

from modules.classes import Layout, VideoSettings
from modules.utils import _parse_color_rgba


def _get_text(e: ET.Element) -> str:
    """Return the trimmed text contents of an XML element.

    Safely handles missing text by returning an empty string.
    """
    return (e.text or "").strip()


def _parse_aspect_ratio(s: str) -> Optional[float]:
    """Parse an aspect ratio string like "16:9" or "1.777" into a float.

    Returns None on invalid or empty input.
    """
    t = (s or "").strip()
    if not t:
        return None
    if ":" in t:
        a, b = t.split(":", 1)
        try:
            na = float(a.strip())
            nb = float(b.strip())
            if nb <= 0.0:
                return None
            r = na / nb
            return r if r > 0.0 else None
        except Exception:
            return None
    try:
        r = float(t)
        return r if r > 0.0 else None
    except Exception:
        return None


def _resolve_layout_relative_path(layout_path: str, maybe_rel: str) -> str:
    """Resolve a possibly relative path from layout XML against the layout file.

    Expands user home, preserves absolute paths, and joins relative paths with
    the directory containing the layout XML file.
    """
    p = (maybe_rel or "").strip()
    if not p:
        return ""
    p = os.path.expanduser(p)
    if os.path.isabs(p):
        return p
    return os.path.normpath(os.path.join(os.path.dirname(layout_path), p))


def _coerce_even_positive(n: Optional[int]) -> Optional[int]:
    """Coerce an integer to a positive even value suitable for video dimensions.

    Returns None for non-positive or missing values and rounds odd values down
    to the nearest even integer (with a minimum of 2).
    """
    if n is None:
        return None
    v = int(n)
    if v <= 0:
        return None
    # yuv420p prefers even dims; make it even by rounding down
    if v & 1:
        v -= 1
    return v if v >= 2 else None


def parse_layout_xml(path: str, default_ref: Tuple[int, int]) -> Layout:
    """Parse a layout XML file into a Layout model.

    Reads <video>, <widget>, and <map> elements, applies defaults and
    conveniences (like <resolution> and aspect ratio), and returns a Layout
    describing widgets, optional map, reference resolution, and video settings.

    Args:
        path: Path to the layout XML file.
        default_ref: Fallback (width, height) reference resolution when none is
            encoded in the file name.
    """
    ref_w, ref_h = default_ref
    m = re.search(r"(\d{3,5})x(\d{3,5})", os.path.basename(path))
    if m:
        ref_w = int(m.group(1))
        ref_h = int(m.group(2))

    tree = ET.parse(path)
    root = tree.getroot()

    # ---- <video> section (optional) ----
    # Example:
    # <video>
    #   <width>3840</width>
    #   <height>2160</height>
    #   <fps>30</fps>
    #   <aspect-ratio>16:9</aspect-ratio>
    #   <background-color>#000000ff</background-color>
    #   <background-image>bg.png</background-image>
    # </video>

    vid_el = root.find("video")
    vid_conf: Dict[str, str] = {c.tag: _get_text(c) for c in vid_el} if vid_el is not None else {}

    # Allow a convenience <resolution>3840x2160</resolution>
    res_txt = (vid_conf.get("resolution") or "").strip()
    res_w: Optional[int] = None
    res_h: Optional[int] = None
    if res_txt:
        mres = re.match(r"^\s*(\d{2,6})\s*[xX]\s*(\d{2,6})\s*$", res_txt)
        if mres:
            res_w = int(mres.group(1))
            res_h = int(mres.group(2))

    w_txt = (vid_conf.get("width") or vid_conf.get("w") or "").strip()
    h_txt = (vid_conf.get("height") or vid_conf.get("h") or "").strip()
    fps_txt = (vid_conf.get("fps") or "").strip()
    ar_txt = (vid_conf.get("aspect-ratio") or vid_conf.get("aspect_ratio") or vid_conf.get("aspect") or "").strip()

    bg_transparent = (vid_conf.get("transparent_background") or "False").strip().lower() == "true"
    bgc_txt = (vid_conf.get("background-color") or vid_conf.get("background_color") or "").strip()
    bgi_txt = (vid_conf.get("background-image") or vid_conf.get("background_image") or "").strip()

    vid_w = int(float(w_txt)) if w_txt else res_w
    vid_h = int(float(h_txt)) if h_txt else res_h
    vid_fps = int(round(float(fps_txt))) if fps_txt else None
    vid_ar = _parse_aspect_ratio(ar_txt)

    if vid_fps is not None and vid_fps <= 0:
        raise ValueError(f"Invalid <fps> in layout: {vid_fps}")

    # If only one dimension provided, use aspect ratio to infer the other
    if (vid_w is None) != (vid_h is None):
        if vid_ar and vid_ar > 0.0:
            if vid_w is None and vid_h is not None:
                vid_w = int(round(float(vid_h) * vid_ar))
            elif vid_h is None and vid_w is not None:
                vid_h = int(round(float(vid_w) / vid_ar))

    vid_w = _coerce_even_positive(vid_w)
    vid_h = _coerce_even_positive(vid_h)

    bg_color = _parse_color_rgba(bgc_txt) if bgc_txt else (0, 0, 0, 255)

    bg_img: Optional[str] = None
    if bgi_txt:
        p = _resolve_layout_relative_path(path, bgi_txt)
        if not os.path.exists(p):
            raise FileNotFoundError(f"Background image not found: {p}")
        bg_img = p

    video = VideoSettings(
        width=vid_w,
        height=vid_h,
        fps=vid_fps,
        aspect_ratio=vid_ar,
        background_transparent=bg_transparent,
        background_color=bg_color,
        background_image=bg_img,
    )

    widgets: List[Widget] = []
    for w in root.findall("widget"):
        attrib = w.attrib
        conf: Dict[str, str] = {c.tag: _get_text(c) for c in w}

        wtype = conf.get("type", "").strip()
        name = conf.get("name", wtype.upper()).strip()
        unit = conf.get("unit", "").strip()
        fmt = conf.get("format") or None

        position = attrib.get("position", "top-left").strip()
        align = attrib.get("align", "vertical").strip()

        width = int(float(attrib.get("width", "300")))
        height = int(float(attrib.get("height", "120")))
        margin = int(float(conf.get("margin", "20")))
        padding = int(float(conf.get("padding", "10")))
        border = int(float(conf.get("border", "0")))

        border_color = _parse_color_rgba(conf.get("border-color", "#000000ff"))
        bg_color = _parse_color_rgba(conf.get("background-color", "#00000000"))
        text_shadow = int(float(conf.get("text-shadow", "0")))

        with_label = conf.get("with-label", "true").strip().lower() != "false"
        with_unit = conf.get("with-unit", "true").strip().lower() != "false"

        render_kind = (conf.get("render") or conf.get("style") or "digital").strip().lower()
        if render_kind not in ("digital", "analog"):
            render_kind = "digital"

        gauge_el = w.find("gauge")
        gauge_conf: Dict[str, str] = {c.tag: _get_text(c) for c in gauge_el} if gauge_el is not None else {}

        widgets.append(
            Widget(
                type=wtype,
                name=name,
                unit=unit,
                fmt=fmt,
                position=position,
                align=align,
                width=width,
                height=height,
                margin=margin,
                padding=padding,
                border=border,
                border_color=border_color,
                bg_color=bg_color,
                text_shadow=text_shadow,
                with_label=with_label,
                with_unit=with_unit,
                render=render_kind,
                gauge=gauge_conf,
            )
        )

    map_el = root.find("map")
    map_overlay: Optional[MapOverlay] = None
    if map_el is not None:
        attrib = map_el.attrib
        conf: Dict[str, str] = {c.tag: _get_text(c) for c in map_el}

        display = attrib.get("display", "true").strip().lower() == "true"
        position = attrib.get("position", "bottom-left").strip()
        width = int(float(attrib.get("width", "400")))
        height = int(float(attrib.get("height", "300")))
        margin = int(float(conf.get("margin", "20")))
        border = int(float(conf.get("border", "0")))

        border_color = _parse_color_rgba(conf.get("border-color", "#000000ff"))
        bg_color = _parse_color_rgba(conf.get("background-color", "#00000000"))

        marker = int(float(conf.get("marker", "30")))
        path_thick = float(conf.get("path-thick", "3.0"))
        path_border = float(conf.get("path-border", "0.0"))

        marker_fill_color = _parse_color_rgba(conf.get("marker-fill-color", "#ffffff78"))
        marker_outline_color = _parse_color_rgba(conf.get("marker-outline-color", "#ffffffff"))

        path_dim_color = _parse_color_rgba(conf.get("path-dim-color", "#ffffff8c"))
        path_color = _parse_color_rgba(conf.get("path-color", "#ffffffe6"))

        path_border_dim_color = _parse_color_rgba(conf.get("path-border-dim-color", "#0000008c"))
        path_border_color = _parse_color_rgba(conf.get("path-border-color", "#000000dc"))

        zoom_txt = (attrib.get("zoom") or conf.get("zoom") or "").strip()
        zoom = int(zoom_txt) if zoom_txt else None

        zoom_delta_txt = (attrib.get("zoom-delta") or conf.get("zoom-delta") or conf.get("zoom_delta") or "").strip()
        zoom_delta = int(zoom_delta_txt) if zoom_delta_txt else 0

        zoom_factor_txt = (
            attrib.get("zoom-factor")
            or conf.get("zoom-factor")
            or conf.get("zoom_factor")
            or conf.get("factor")          # <-- your XML uses <factor>
            or ""
        ).strip()

        zoom_factor = float(zoom_factor_txt) if zoom_factor_txt else 1.0
        if zoom_factor <= 0.0:
            zoom_factor = 1.0

        map_overlay = MapOverlay(
            display=display,
            position=position,
            width=width,
            height=height,
            margin=margin,
            border=border,
            border_color=border_color,
            bg_color=bg_color,

            marker=marker,
            marker_fill_color=marker_fill_color,
            marker_outline_color=marker_outline_color,

            path_thick=path_thick,
            path_border=path_border,
            path_dim_color=path_dim_color,
            path_color=path_color,
            path_border_dim_color=path_border_dim_color,
            path_border_color=path_border_color,

            zoom=zoom,
            zoom_delta=zoom_delta,
            zoom_factor=zoom_factor,
        )

    return Layout(widgets=widgets, map=map_overlay, ref_w=ref_w, ref_h=ref_h, video=video)


def place_layout(
    layout: Layout,
    out_w: int,
    out_h: int
) -> Tuple[List[PlacedWidget], Optional[PlacedMap], float, float]:
    """Place logical widgets and map into concrete rectangles for a given output size.

    Scales the layout reference resolution to the requested output dimensions,
    groups widgets by position/align, and returns PlacedWidget/PlacedMap
    objects plus the x/y scale factors.

    Args:
        layout: Parsed layout model.
        out_w: Output video width in pixels.
        out_h: Output video height in pixels.
    """
    sx = out_w / layout.ref_w
    sy = out_h / layout.ref_h
    s = min(sx, sy)

    groups: Dict[Tuple[str, str], List[Widget]] = {}
    for w in layout.widgets:
        groups.setdefault((w.position, w.align), []).append(w)

    placed_widgets: List[PlacedWidget] = []

    def _mk_placed(w: Widget, x: int, y: int, ww: int, hh: int) -> None:
        """Create a PlacedWidget for a widget at the given rectangle."""
        pad = int(round(w.padding * s))
        label_fs = int(hh * 0.23)
        value_fs = int(hh * 0.55)
        unit_fs = int(hh * 0.22)
        rect = (x, y, ww, hh)
        label_pos = (x + pad, y + pad)  # harmless even if you stop drawing labels
        placed_widgets.append(PlacedWidget(w, rect, label_pos, label_fs, value_fs, unit_fs))

    def _place_vertical_right(ws: List[Widget]) -> None:
        """Stack widgets vertically along the right edge with per-widget margins."""
        y = 0
        for idx, w in enumerate(ws):
            ww = int(round(w.width * sx))
            hh = int(round(w.height * sy))
            m = int(round(w.margin * s))
            x = out_w - m - ww
            if idx == 0:
                y = m
            else:
                prev_hh = int(round(ws[idx - 1].height * sy))
                y = y + prev_hh + m
            _mk_placed(w, x, y, ww, hh)

    def _place_vertical_left(ws: List[Widget]) -> None:
        """Stack widgets vertically along the left edge with per-widget margins."""
        y = 0
        for idx, w in enumerate(ws):
            ww = int(round(w.width * sx))
            hh = int(round(w.height * sy))
            m = int(round(w.margin * s))
            x = m
            if idx == 0:
                y = m
            else:
                prev_hh = int(round(ws[idx - 1].height * sy))
                y = y + prev_hh + m
            _mk_placed(w, x, y, ww, hh)

    def _place_horizontal(ws: List[Widget], top: bool, anchor: str) -> None:
        """Lay out a horizontal row of widgets at top or bottom with alignment.

        Args:
            ws: Widgets in this row.
            top: Whether the row is anchored to the top (else bottom).
            anchor: Horizontal anchor: "left", "center", or "right".
        """
        if not ws:
            return

        # Use one consistent margin/gap for the whole row.
        m_row = max(0, max(int(round(w.margin * s)) for w in ws))
        gap = m_row

        scaled: List[Tuple[Widget, int, int]] = []
        for w in ws:
            ww = int(round(w.width * sx))
            hh = int(round(w.height * sy))
            scaled.append((w, ww, hh))

        total_w = sum(ww for _w, ww, _hh in scaled) + gap * (len(scaled) - 1)

        if anchor == "right":
            x = out_w - m_row - total_w
        elif anchor == "center":
            x = (out_w - total_w) // 2
        else:  # "left"
            x = m_row

        for w, ww, hh in scaled:
            y = m_row if top else (out_h - m_row - hh)
            _mk_placed(w, x, y, ww, hh)
            x += ww + gap

    for (pos, align), ws in groups.items():
        pos_l = (pos or "").strip().lower()
        align_l = (align or "").strip().lower()

        if align_l == "horizontal":
            # TOP row
            if pos_l in ("top", "top-left"):
                _place_horizontal(ws, top=True, anchor="left")
            elif pos_l == "top-right":
                _place_horizontal(ws, top=True, anchor="right")
            elif pos_l in ("top-center", "top-centre", "top-middle"):
                _place_horizontal(ws, top=True, anchor="center")
            # BOTTOM row
            elif pos_l in ("bottom", "bottom-left"):
                _place_horizontal(ws, top=False, anchor="left")
            elif pos_l == "bottom-right":
                _place_horizontal(ws, top=False, anchor="right")
            elif pos_l in ("bottom-center", "bottom-centre", "bottom-middle"):
                _place_horizontal(ws, top=False, anchor="center")
            else:
                # fallback: treat unknown horizontal position as top-left
                _place_horizontal(ws, top=True, anchor="left")
            continue

        # Existing vertical behavior
        if pos_l == "right" and align_l == "vertical":
            _place_vertical_right(ws)
        elif pos_l in ("top-left", "left") and align_l == "vertical":
            _place_vertical_left(ws)
        else:
            _place_vertical_left(ws)

    placed_map: Optional[PlacedMap] = None
    if layout.map and layout.map.display:
        mo = layout.map
        ww = int(round(mo.width * sx))
        hh = int(round(mo.height * sy))
        m = int(round(mo.margin * s))

        if mo.position == "bottom-left":
            x = m
            y = out_h - m - hh
        elif mo.position == "bottom-right":
            x = out_w - m - ww
            y = out_h - m - hh
        elif mo.position == "top-right":
            x = out_w - m - ww
            y = m
        else:
            x = m
            y = m

        placed_map = PlacedMap(mo, (x, y, ww, hh))

    return placed_widgets, placed_map, sx, sy
