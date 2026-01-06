# GPX Overlay Video Generator

This project generates high‑resolution video overlays from GPX tracks, drawing analog/digital flight‑style widgets and a moving OpenStreetMap panel into each frame, then encoding the result to an MP4 using `ffmpeg`.

The main entry point is a single script, `gpxoverlay_monolith.py`, with most logic factored into small helper modules for layout parsing, map rendering, gauges, and GPX processing.

---

## Features

- Turn a GPX flight/track log into a rendered video overlay
- Analog gauges for airspeed, altimeter, vertical speed, and heading
- Digital widgets for speed, elevation, vertical speed, heading, time, date, and duration
- Moving OpenStreetMap panel that keeps the current position centered
- XML‑driven layout: control resolution, background, widget positions, sizes, and gauge options
- Automatic video encoder selection (hardware encoders when available, `libx264` fallback)
- Local tile cache for OSM tiles (`tile_cache/`) to limit network usage

---

## Requirements

- **Python**: 3.8+ (tested with modern CPython)
- **Python packages**:
  - [`Pillow`](https://pillow.readthedocs.io/) (PIL)
  - [`tqdm`](https://tqdm.github.io/)
- **System tools**:
  - [`ffmpeg`](https://ffmpeg.org/) installed and available on `PATH`
- **Network** (optional):
  - Internet access for OpenStreetMap tiles, unless the `tile_cache/` directory is already populated.

Install the Python dependencies (for example):

```bash
pip install pillow tqdm
```

Ensure `ffmpeg` is installed and on your `PATH` (e.g. via Homebrew on macOS: `brew install ffmpeg`).

---

## Quick Start

1. **Prepare inputs**
   - Place your GPX file somewhere accessible.
   - Optionally customize the provided layout file `layout-3840x2160-flying.xml`, or copy it and edit the copy.

2. **Configure the script**

   Open `gpxoverlay_monolith.py` and adjust the configuration constants near the top:

   ```python
   INPUT_GPX = "../Downloads/your-flight.gpx"   # path to your GPX
   LAYOUT_XML = "layout-3840x2160-flying.xml"   # layout file to use
   OUTPUT_MP4 = "overlay_black.mp4"             # output video path

   OUT_W = 3840
   OUT_H = 2160
   FPS = 30
   MAX_FRAMES = None  # set to an int to limit length during testing
   ```

   The effective output resolution and FPS are normally taken from the `<video>` section in the layout XML; `OUT_W`, `OUT_H`, and `FPS` act as fallbacks.

3. **Run the renderer**

   From the project directory:

   ```bash
   python gpxoverlay_monolith.py
   ```

   The script will:
   - Load and smooth the GPX track
   - Parse the layout XML
   - Prebuild a static background and widget/map frames
   - Render each frame with dynamic widget values and moving map
   - Pipe raw frames into `ffmpeg` to produce the final MP4.

4. **Check the output**

   The rendered video will be written to the path configured in `OUTPUT_MP4` (default: `overlay_black.mp4`).

---

## Layout & Widgets

The overall look and behavior is controlled by an XML layout file. A sample is provided in `layout-3840x2160-flying.xml`.

### `<video>` section

Defines global video settings and background:

```xml
<video>
    <width>3840</width>
    <height>2160</height>
    <fps>30</fps>
    <background-color>#aaaaaaff</background-color>
    <!-- optional: <aspect-ratio>16:9</aspect-ratio> or <resolution>3840x2160</resolution> -->
    <!-- optional: <background-image>bg.png</background-image> -->
</video>
```

- `width` / `height` / `fps` – preferred output resolution and frame rate.
- `aspect-ratio` / `aspect_ratio` / `aspect` – used to infer missing dimension when only one of width/height is set.
- `resolution` – convenience shorthand (`3840x2160`).
- `background-color` – RGBA hex (`#RRGGBBAA`).
- `background-image` – optional image; scaled to fill and center‑cropped.

### `<widget>` elements

Each `<widget>` defines a panel (box) placed in the layout. Example (from the sample layout):

```xml
<widget width="640" height="640" position="left" align="vertical">
    <type>speed</type>
    <unit>kts</unit>
    <margin>40</margin>
    <padding>12</padding>
    <text-shadow>4</text-shadow>
    <border>8</border>
    <border-color>#44444466</border-color>
    <background-color>#44444466</background-color>
    <render>analog</render>
    <gauge>
        <min>0</min>
        <max>200</max>
        <start-angle>0</start-angle>
        <sweep-deg>300</sweep-deg>
        <major-step>10</major-step>
        <minor-step>5</minor-step>
        <label-step>20</label-step>
        <vso>40</vso>
        <vfe>85</vfe>
        <vs1>50</vs1>
        <vno>129</vno>
        <vne>163</vne>
        <units>KTS</units>
    </gauge>
</widget>
```

Key attributes and child elements:

- `width`, `height` – nominal widget size (scaled to the target resolution).
- `position` – one of `left`, `right`, `top`, `bottom` (used for grouping/stacking).
- `align` – layout direction within a group (e.g. `vertical`).
- `margin`, `padding` – spacing around and inside widgets.
- `border`, `border-color`, `background-color` – visual styling.
- `type` – what the widget shows:
  - `speed`, `kts`, `knots` → airspeed from GPX (`m/s`, `kts`, `mph`, `km/h`)
  - `elevation` → altitude from GPX (`m` or `ft`)
  - `vspeed`, `vsi`, `verticalspeed` → vertical speed (`m/s` or `fpm`)
  - `heading` → track heading (degrees + cardinal)
  - `time`, `date`, `duration` → time of day, date, elapsed duration
- `unit` – target display unit; normalized by the widgets layer.
- `with-label`, `with-unit` – control whether labels/units are rendered.
- `render` – `digital` (default) or `analog`.
- `<gauge>` – additional gauge configuration for analog widgets; exact keys vary per gauge type (see below).

#### Analog gauges

Analog rendering is handled by specialized modules:

- `asi.py` – airspeed indicator (`render_gauge_speed`)
- `alt.py` – altimeter (`render_gauge_altimeter`)
- `vsi.py` – vertical speed indicator (`render_gauge_vspeed`)
- `di.py` – directional gyro / heading indicator (`render_gauge_heading`)

Each gauge type has its own `<gauge>` parameters (min/max ranges, tick spacing, colors, etc.). The provided sample layout shows reasonable defaults for a light aircraft panel.

Digital widgets use bold fonts for values and regular fonts for units, with shadow and centering handled automatically.

### `<map>` section

Defines an optional moving map panel (see the sample layout):

```xml
<map width="1150" height="720" position="bottom-right" display="true">
    <zoom>15</zoom>
    <factor>2.0</factor>
    <marker>30</marker>
    <marker-fill-color>#ff555578</marker-fill-color>
    <marker-outline-color>#ff5555ff</marker-outline-color>
    <path-thick>4.0</path-thick>
    <path-border>2.0</path-border>
    <path-dim-color>#0000ff8c</path-dim-color>
    <path-color>#0000ffe6</path-color>
    <path-border-dim-color>#0000ff8c</path-border-dim-color>
    <path-border-color>#0000ffe6</path-border-color>
    <margin>40</margin>
    <border>8</border>
    <border-color>#44444466</border-color>
    <background-color>#44444466</background-color>
</map>
```

- `display` – `true`/`false` to enable/disable map.
- `width`, `height`, `position`, `margin`, `border`, colors – same idea as widgets.
- `zoom` – base zoom level; if omitted, an automatic zoom is chosen from the track.
- `factor` – additional zoom factor (powers of two folded into the tile zoom when possible).
- `marker` and marker colors – style of the current‑position marker.
- `path-*` – line widths and colors for full and travelled track.

The moving map is implemented by `osm.py` and `MovingOSMMapRenderer`, which keeps the current position centered within the panel and draws full+partial track paths.

---

## Map Tiles & Caching

OpenStreetMap tiles are fetched via HTTP and cached on disk:

- Cache root: `tile_cache/`
- Layout: `tile_cache/{z}/{x}/{y}.png`
- Minimum TTL is controlled in `osm.py` (default: 7 days)

If a tile exists and is still considered "fresh", it is reused from disk; otherwise the code fetches an updated version.

The user agent and attribution string are set in `osm.py` and the map panel renders the required `© OpenStreetMap contributors` attribution text.

To work fully offline, you can pre‑populate `tile_cache/` with the tiles you need.

---

## Internals & Module Overview

- `gpxoverlay_monolith.py` – main script; config constants, orchestration, and main render loop.
- `layout.py` – parses the XML layout and produces a `Layout`/`VideoSettings` object and placed widgets/map.
- `classes.py` – dataclasses for track data, widgets, map overlay, video settings, and layout; plus font cache.
- `graphics.py` – builds the static background frame and widget/map panels (`build_static_base`).
- `widgets.py` – converts track data into numeric values and formatted strings for each widget type.
- `asi.py`, `alt.py`, `vsi.py`, `di.py` – analog gauge renderers (airspeed, altimeter, vertical speed, heading).
- `gpx.py` – GPX loader and motion processing: smoothing, Kalman/robust estimation of position/speed/vspeed/heading.
- `osm.py` – OpenStreetMap integration: tile fetching/caching, world‑pixel math, moving map renderer.
- `renderer.py` – chooses a working `ffmpeg` encoder and options based on platform and availability.
- `utils.py` – shared math helpers (interpolation, color parsing, polar coordinates, clamping, etc.).
- `layout-3840x2160-flying.xml` – example layout for a 3840×2160 (4K) flight panel overlay.

---

## Tips & Troubleshooting

- **Performance / testing**: set `MAX_FRAMES` in `gpxoverlay_monolith.py` to a small number (e.g. `300`) to test layouts without rendering the full track.
- **Time zone handling**: set `SHOW_UTC` in `gpxoverlay_monolith.py` to `False` to display local time for `time`/`date` widgets when the GPX timestamps include timezone information.
- **Encoder selection**: the script will try hardware encoders (e.g. `*_videotoolbox` on macOS) first and automatically fall back to `libx264` if needed.
- **Missing tiles**: if map tiles fail to load, check network connectivity and that you have not exceeded OpenStreetMap usage policies.

---

## Future Ideas

- CLI arguments instead of only editing constants in `gpxoverlay_monolith.py`
- Additional widget types (e.g. G‑meter, fuel, engine gauges) driven by extended data sources
- Multiple layout profiles and automatic selection based on input aspect ratio
