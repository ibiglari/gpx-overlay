#!/usr/bin/env python3

# GPXOverlay Monolithic Renderer v1.0
# This script combines GPX track loading, layout parsing, map rendering,
# widget rendering, and video encoding.

import math
import os
import subprocess

from datetime import timedelta
from typing import Optional

from tqdm.auto import tqdm
from PIL import ImageDraw

from modules.alt import render_gauge_altimeter
from modules.classes import FontCache

from modules.di import render_gauge_heading
from modules.gpx import MOTION_METHOD, load_gpx_track
from modules.graphics import build_static_base
from modules.layout import parse_layout_xml, place_layout
from modules.osm import OSM_ATTRIBUTION_TEXT, MovingOSMMapRenderer
from modules.renderer import choose_working_encoder
from modules.utils import _interp, ffmpeg_has_encoder, parse_args
from modules.vsi import render_gauge_vspeed
from modules.widgets import _norm_widget_type, _widget_numeric, _widget_value
from modules.asi import render_gauge_speed

# Output video
FPS = 30

# Layout reference resolution (scaled to output)
LAYOUT_REF_W = 3840
LAYOUT_REF_H = 2160

SHOW_UTC = True  # if False, show local time for widgets of type "time"/"date"

def render_video(gpx_path: str, layout_path: str, out_path: str, max_frames: Optional[int] = None) -> None:
    """Render an overlay video from a GPX track and layout XML to a ProRes 4444 MOV.

    This loads and smooths the GPX data, parses and places the layout, builds a static
    background frame, then iterates over time to draw the moving map and widgets while
    streaming raw RGBA frames into an ffmpeg ProRes encoder.

    Args:
        gpx_path: Path to the input GPX file containing the flight/track.
        layout_path: Path to the XML layout describing video, widgets, and map.
        out_path: Destination MOV file path (ProRes 4444 with alpha).
    """
    tr = load_gpx_track(gpx_path)
    layout = parse_layout_xml(layout_path, default_ref=(LAYOUT_REF_W, LAYOUT_REF_H))
    out_w = layout.video.width or LAYOUT_REF_W
    out_h = layout.video.height or LAYOUT_REF_H
    fps = layout.video.fps or FPS

    placed_widgets, placed_map, sx, sy = place_layout(layout, out_w, out_h)
    fc = FontCache()
    base = build_static_base(out_w, out_h, placed_widgets, placed_map, sx, sy, fc, layout.video)

    map_renderer: Optional[MovingOSMMapRenderer] = None
    if placed_map:
        mo = placed_map.map
        mx, my, mw, mh = placed_map.rect
        s = min(sx, sy)

        pad_px = max(8, int(round(12 * s)))
        border_px = int(round(mo.border * s))
        path_thick_px = max(1, int(round(mo.path_thick * s)))
        path_border_px = max(0, int(round(mo.path_border * s)))
        marker_px = max(8, int(round(mo.marker * s)))

        map_renderer = MovingOSMMapRenderer(
            tr=tr,
            panel_w=mw,
            panel_h=mh,
            pad_px=pad_px,
            border_px=border_px,
            border_color=mo.border_color,
            bg_color=mo.bg_color,
            path_thick_px=path_thick_px,
            path_border_px=path_border_px,
            marker_px=marker_px,

            path_dim_color=mo.path_dim_color,
            path_color=mo.path_color,
            path_border_dim_color=mo.path_border_dim_color,
            path_border_color=mo.path_border_color,
            marker_fill_color=mo.marker_fill_color,
            marker_outline_color=mo.marker_outline_color,

            attribution_text=OSM_ATTRIBUTION_TEXT,
            fc=fc,
            zoom_override=mo.zoom,
            zoom_delta=mo.zoom_delta,
            zoom_factor=mo.zoom_factor,
            tile_mem_max=256,
        )

    use_vtb = ffmpeg_has_encoder("prores_videotoolbox")
    prores_enc = "prores_videotoolbox" if use_vtb else "prores_ks"

    cmd = [
        "ffmpeg", "-y",
        "-f", "rawvideo",
        "-vcodec", "rawvideo",
        "-pix_fmt", "rgba",
        "-s", f"{out_w}x{out_h}",
        "-r", str(fps),
        "-i", "-",
        "-an",
        "-f", "mov",
        "-c:v", prores_enc,
    ]

    if prores_enc == "prores_videotoolbox":
        cmd += [
            "-allow_sw", "1",        # <-- key fix for -12908 :contentReference[oaicite:2]{index=2}
            "-profile:v", "4",       # ProRes 4444
            "-pix_fmt", "ayuv64le",  # vtb auto-picks this anyway; setting is fine
        ]
    else:
        cmd += [
            "-profile:v", "4444",
            "-pix_fmt", "yuva444p10le",
            "-alpha_bits", "16",
            "-bits_per_mb", "800",
        ]

    cmd += [out_path]  # must be .mov


    print(f"[info] motion method: {MOTION_METHOD}")
    print(f"[info] prores encoder: {prores_enc}")
    print(f"[info] writing: {out_path}")

    p = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)

    duration_s = tr.times_s[-1]
    total_frames = int(math.ceil(duration_s * fps))
    effective_max = max_frames
    if effective_max is not None:
        if effective_max <= 0:
            # Treat 0/negative as "no limit" rather than erroring out.
            effective_max = None
        else:
            total_frames = min(total_frames, effective_max)
    if effective_max is not None:
        total_frames = min(total_frames, max_frames)

    s = min(sx, sy)

    try:
        for fi in tqdm(range(total_frames), desc="Rendering", unit="frame", dynamic_ncols=True):
            t_s = fi / fps
            t_abs = tr.t0 + timedelta(seconds=t_s)

            if not SHOW_UTC and t_abs.tzinfo is not None:
                t_abs = t_abs.astimezone().replace(tzinfo=None)

            frame = base.copy()
            dr = ImageDraw.Draw(frame)

            # Moving map (keeps you centered)
            if placed_map and map_renderer is not None:
                mx, my, mw, mh = placed_map.rect
                la = _interp(tr.times_s, tr.lat, t_s)
                lo = _interp(tr.times_s, tr.lon, t_s)
                panel = map_renderer.render(la, lo, t_s)
                frame.alpha_composite(panel, (mx, my))

            # Dynamic widgets (centered text, no label)
            for pw in placed_widgets:
                w = pw.widget

                if (w.render or "digital").strip().lower() == "analog":
                    wt, ul = _norm_widget_type(w.type, w.unit)
                    val_num, ul2 = _widget_numeric(w.type, w.unit, t_s, tr)

                    # Call per-gauge renderers (assumed to exist)
                    if wt == "speed":
                        render_gauge_speed(frame, pw.rect, val_num, ul, w.gauge, s, fc)
                    elif wt == "vspeed":
                        render_gauge_vspeed(frame, pw.rect, val_num, ul, w.gauge, s, fc)
                    elif wt == "heading":
                        render_gauge_heading(frame, pw.rect, val_num, ul, w.gauge, s, fc)
                    elif wt == "elevation":
                        render_gauge_altimeter(frame, pw.rect, val_num, ul, w.gauge, s, fc)
                    else:
                        # Unknown analog type: fall back to digital rendering below
                        pass
                    if wt in ("speed", "vspeed", "heading", "elevation"):
                        continue
                else:
                    x, y, ww, hh = pw.rect
                    shadow = int(round(w.text_shadow * s))

                    val = _widget_value(w.type, w.unit, w.fmt, t_abs, t_s, tr)

                    # Different fonts: value bold, unit regular
                    vf = fc.get(pw.value_fs, bold=True)
                    uf = fc.get(pw.unit_fs, bold=False)

                    unit_txt = w.unit if (w.with_unit and w.unit) else ""
                    gap = max(6, int(round(10 * s)))

                    # ---- Vertical centering via font metrics (baseline-based) ----
                    av, dv = vf.getmetrics()  # ascent, descent
                    baseline_y = int(round(y + (hh - (av + dv)) * 0.5 + av))

                    # ---- Measure value accurately (incl. left bearing) ----
                    vb = dr.textbbox((0, 0), val, font=vf)
                    val_w = vb[2] - vb[0]

                    # Center the VALUE ALONE horizontally in the widget
                    vx = int(round(x + (ww - val_w) * 0.5 - vb[0]))
                    vy = baseline_y - av

                    # Draw value (shadow + main)
                    if shadow > 0:
                        dr.text((vx + shadow, vy + shadow), val, font=vf, fill=(0, 0, 0, 200))
                    dr.text((vx, vy), val, font=vf, fill=(255, 255, 255, 255))

                    # ---- Unit: baseline aligned with value baseline, placed to the right ----
                    if unit_txt:
                        au, du = uf.getmetrics()
                        ub = dr.textbbox((0, 0), unit_txt, font=uf)
                        unit_w = ub[2] - ub[0]

                        value_right = vx + val_w
                        ux = int(round(value_right + gap - ub[0]))
                        uy = baseline_y - au

                        if shadow > 0:
                            dr.text((ux + shadow, uy + shadow), unit_txt, font=uf, fill=(0, 0, 0, 200))
                        dr.text((ux, uy), unit_txt, font=uf, fill=(255, 255, 255, 255))

            try:
                assert p.stdin is not None
                p.stdin.write(frame.tobytes())
            except BrokenPipeError:
                break
    finally:
        if map_renderer is not None:
            map_renderer.close()

    if p.stdin:
        p.stdin.close()
        p.stdin = None

    err = p.stderr.read().decode("utf-8", errors="replace") if p.stderr else ""
    rc = p.wait()

    if rc != 0:
        raise RuntimeError(f"ffmpeg failed (rc={rc}). stderr:\n{err[:2000]}")

    print("[info] done")

def main() -> None:
    """CLI entry point.

    Parses arguments, resolves and validates paths, checks that ffmpeg is
    available on PATH, and then invokes render_video() to generate the overlay.
    """
    args = parse_args()

    script_dir = os.path.dirname(os.path.abspath(__file__))

    def to_abs(p: str) -> str:
        """Resolve a user-supplied path to an absolute path.

        Expands tildes and, if the path is relative, treats it as relative to
        the script directory so the CLI can be run from any working directory.
        """
        p = os.path.expanduser(p)
        if not os.path.isabs(p):
            p = os.path.join(script_dir, p)
        return os.path.abspath(p)

    gpx_path = to_abs(args.gpx)
    layout_path = to_abs(args.layout)
    out_path = to_abs(args.output)
    effective_max_frames = args.max_frames

    # Now do all checks using absolute paths
    for fp in (gpx_path, layout_path):
        if not os.path.exists(fp):
            raise FileNotFoundError(f"Missing file: {fp}")

    out_dir = os.path.dirname(out_path)
    if out_dir and not os.path.isdir(out_dir):
        raise FileNotFoundError(f"Output directory does not exist: {out_dir}")

    try:
        subprocess.run(
            ["ffmpeg", "-version"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=True,
        )
    except Exception as e:
        raise RuntimeError("ffmpeg not found on PATH. Install ffmpeg and try again.") from e

    render_video(gpx_path, layout_path, out_path, effective_max_frames)

if __name__ == "__main__":
    main()
