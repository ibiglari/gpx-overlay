# GPX Overlay Video

Generate a **transparent video overlay** (gauges + moving map) from a **GPX track**. The output is a **ProRes 4444 `.mov` with alpha**, so you can drop it straight on top of your footage in tools like **DaVinci Resolve**, Premiere, Final Cut, etc.

This repo is intentionally simple: one main script (`gpxoverlay_monolith.py`) plus small modules for GPX processing, layout parsing, gauge rendering, and OpenStreetMap tile rendering/caching.

## What it does

- Renders aviation-style widgets driven by GPX data:
  - **Airspeed** (analog/digital)
  - **Altitude** (analog/digital)
  - **Vertical speed** (analog/digital)
  - **Heading** (analog/digital)
  - **Time / Date / Duration** (digital)
- Optional **moving OpenStreetMap panel**:
  - Keeps the current position centered
  - Draws full track + “travelled so far”
  - Includes required OSM attribution text
- Layout is controlled by an **XML file** (resolution, widget placement, map placement, styling, gauge options).
- Outputs **ProRes 4444 with alpha**:
  - macOS: prefers `prores_videotoolbox` if available
  - other platforms: falls back to `prores_ks`

## Sample
[Sample video](https://youtu.be/FjR7kr3K2vE) with flight log extracted out of Garmin Pilot in a Cessna 172N.

## Requirements

- **Python 3.10+**
- Python packages:
  - `Pillow`
  - `tqdm`
- **ffmpeg** available on `PATH` (with ProRes support)

Install Python deps:

```bash
python -m pip install --upgrade pip
python -m pip install pillow tqdm
```

Install ffmpeg:
- macOS (Homebrew): `brew install ffmpeg`
- Linux: install via your package manager
- Windows: install ffmpeg and add it to `PATH`

## Command line

```
python gpxoverlay_monolith.py -l LAYOUT.xml -g TRACK.gpx -o overlay.mov [--max-frames N]
```

Arguments:
- `-l / --layout` : Layout XML file.
- `-g / --gpx` : Input GPX track.
- `-o / --output` : Output file path (**use `.mov`** for ProRes + alpha).
- `--max-frames N` : Optional hard limit on rendered frames (omit for full length).

Path handling:
- Relative paths are resolved **relative to the script directory**, so you can run the CLI from any working directory.

## Quick start

From the repo directory:

```bash
python gpxoverlay_monolith.py   -l layout-3840x2160-flying.xml   -g path/to/track.gpx   -o output/overlay.mov
```

Fast iteration (render first 10 seconds at 30fps):

```bash
python gpxoverlay_monolith.py   -l layout-3840x2160-flying.xml   -g path/to/track.gpx   -o output/overlay.mov   --max-frames 300
```

Notes:
- The encoder pipeline is **raw RGBA → ProRes 4444**, so **use `.mov`**.
- First run may be slower while the map tile cache warms up.

## Layout XML

A layout file looks like this (see `layout-3840x2160-flying.xml`):

```xml
<layout>
  <video>
    <width>3840</width>
    <height>2160</height>
    <fps>30</fps>

    <!-- Transparent overlay output -->
    <transparent_background>True</transparent_background>

    <!-- Optional -->
    <!-- <background-color>#000000ff</background-color> -->
    <!-- <background-image>bg.png</background-image> -->
  </video>

  <widget width="640" height="640" position="left" align="vertical">
    <type>speed</type>
    <unit>kts</unit>
    <render>analog</render>
    <gauge>...</gauge>
  </widget>

  <map width="1150" height="720" position="bottom-right" display="true">
    <zoom>15</zoom>
    <factor>2.0</factor>
    ...
  </map>
</layout>
```

### `<video>` options

- `width`, `height`, `fps` — output video parameters (width/height may be coerced to even values when needed).
- `transparent_background` — when `true`, the renderer builds a fully transparent base frame (ideal for overlays).
- `background-color` — RGBA hex (`#RRGGBBAA`) for a solid background when not transparent.
- `background-image` — optional image (scaled to fill and center-cropped).
- `aspect` / `aspect-ratio` — if you specify only one dimension (width or height), aspect can be used to infer the other.
- `resolution` — shorthand like `3840x2160` (optional convenience).

### Widget placement (`<widget>`)

Each widget defines a panel rectangle and styling. Placement is controlled by:

- `position` attribute:
  - Vertical stacks: `left`, `right`
  - Horizontal rows: `top`, `bottom`, plus variants like `top-left`, `top-right`, `top-center`,
    `bottom-left`, `bottom-right`, `bottom-center`
- `align` attribute:
  - `vertical` (stack downwards)
  - `horizontal` (row left-to-right, anchored by the `position`)

Common styling controls:
- `<margin>`, `<padding>`
- `<border>`, `<border-color>`
- `<background-color>`
- `<text-shadow>`
- `<with-label>` (kept for layout compatibility)
- `<with-unit>` (controls whether the unit text is shown for digital widgets)
- `<render>`: `digital` (default) or `analog`

### Supported widget types

- `speed` (aliases: `kts`, `kt`, `knots`, `gs`, etc.)
  - units: `kts`, `mph`, `km/h`, `m/s`
- `elevation`
  - units: `ft`, `m`
- `vspeed` (aliases: `vsi`, `verticalspeed`, `fpm`, etc.)
  - units: `fpm`, `m/s`
- `heading`
  - displayed as `CARDINAL (DDD)` for digital; rendered as a heading indicator for analog
- `time`, `date`, `duration` (digital)

### Analog gauges (`<gauge>`)

Analog widgets accept a `<gauge>...</gauge>` block with type-specific options.

Example (airspeed):

```xml
<gauge>
  <min>0</min>
  <max>200</max>
  <start-angle>0</start-angle>   <!-- 0 at 12 o'clock, clockwise -->
  <sweep-deg>300</sweep-deg>

  <major-step>10</major-step>
  <minor-step>5</minor-step>
  <label-step>20</label-step>

  <!-- optional arc speeds -->
  <vso>40</vso>
  <vs1>50</vs1>
  <vfe>85</vfe>
  <vno>129</vno>
  <vne>163</vne>

  <units>KTS</units>
</gauge>
```

Vertical speed commonly uses:

```xml
<gauge>
  <min>-2000</min>
  <max>2000</max>
</gauge>
```

## Moving map (`<map>`)

The map panel renders OpenStreetMap tiles and draws the track.

Key options:
- `display="true|false"`
- `position`: `bottom-left`, `bottom-right`, `top-right`, etc.
- `width`, `height`, `position`, `margin`, `border`, colors – same idea as widgets.
- `zoom` – base zoom level; if omitted, an automatic zoom is chosen from the track.
- `factor` – additional zoom factor (powers of two folded into the tile zoom when possible).
- `marker` and marker colors – style of the current‑position marker.
- `path-*` – line widths and colors for full and travelled track.

The moving map is implemented by `osm.py` and `MovingOSMMapRenderer`, which keeps the current position centered within the panel and draws full+partial track paths.

## Map Tiles & Caching

OpenStreetMap tiles are fetched via HTTP and cached on disk:

- Cache root: `tile_cache/`
- Layout: `tile_cache/{z}/{x}/{y}.png`
- Minimum TTL is controlled in `osm.py` (default: 7 days)

If a tile exists and is still considered "fresh", it is reused from disk; otherwise the code fetches an updated version.

The user agent and attribution string are set in `osm.py` and the map panel renders the required `© OpenStreetMap contributors` attribution text.

To work fully offline, you can pre‑populate `tile_cache/` with the tiles you need.

## Internals & Module Overview

- `gpxoverlay_monolith.py` – main script; config constants, orchestration, and main render loop.
- `layout.py` – parses the XML layout and produces a `Layout`/`VideoSettings` object and placed widgets/map.
- `classes.py` – dataclasses for track data, widgets, map overlay, video settings, and layout; plus font cache.
- `graphics.py` – builds the static background frame and widget/map panels (`build_static_base`).
- `widgets.py` – converts track data into numeric values and formatted strings for each widget type.
- `asi.py`, `alt.py`, `vsi.py`, `di.py` – analog gauge renderers (airspeed, altimeter, vertical speed, heading).
- `gpx.py` – GPX loader and motion processing: smoothing, Kalman/robust estimation of position/speed/vspeed/heading.
- `osm.py` – OpenStreetMap integration: tile fetching/caching, world‑pixel math, moving map renderer.
- `renderer.py` – encoder probing utilities (helper functions; current default output is ProRes 4444 `.mov`).
- `utils.py` – shared math helpers (interpolation, color parsing, polar coordinates, clamping, etc.).
- `layout-3840x2160-flying.xml` – example layout for a 3840×2160 (4K) flight panel overlay.

## Tips & Troubleshooting

- **Performance / testing**: use `--max-frames` (e.g. `--max-frames 300`) to test layouts without rendering the full track.
- **Time zone handling**: set `SHOW_UTC` in `gpxoverlay_monolith.py` to `False` to display local time for `time`/`date` widgets when GPX timestamps include timezone information.
- **ProRes encoding**: macOS uses `prores_videotoolbox` when available; other platforms fall back to `prores_ks`. If `ffmpeg` can’t find either encoder, install a fuller ffmpeg build.
- **Missing tiles**: if map tiles fail to load, check network connectivity and ensure your User-Agent complies with OpenStreetMap usage policies.

## License

No license has been selected yet. Before publishing to GitHub, add a `LICENSE` file (MIT/Apache-2.0/GPL/etc.) that matches how you want others to use the code.

## Credits

- OpenStreetMap contributors (tiles + attribution)
- ffmpeg
- Pillow / tqdm
