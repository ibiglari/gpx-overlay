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

## Requirements

- **Python 3.10+**
- Python packages:
  - `Pillow`
  - `tqdm`
- **ffmpeg** available on `PATH`

Install Python deps:

```bash
python -m pip install --upgrade pip
python -m pip install pillow tqdm
```

Install ffmpeg:
- macOS (Homebrew): `brew install ffmpeg`
- Linux: install via your package manager (ensure it includes ProRes encoders)
- Windows: install ffmpeg and add it to `PATH`

## Quick start

From the repo directory:

```bash
python gpxoverlay_monolith.py   -l layout-3840x2160-flying.xml   -g path/to/track.gpx   -o output/overlay.mov
```

Notes:
- The current pipeline is **RGBA → ProRes 4444**, so **use `.mov`**.
- Run from the project folder so the `tile_cache/` directory lands in a predictable place.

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

- `width`, `height`, `fps` — output video parameters (width/height will be coerced to even values when needed).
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
- `<with-label>` (currently labels aren’t drawn in the main loop, but this remains for layout compatibility)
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
- `width`, `height`, `<margin>`, `<border>`, `<border-color>`, `<background-color>`
- `zoom` — fixed zoom (optional). If omitted, the renderer can pick an appropriate zoom from the track.
- `factor` / `zoom-factor` — additional scaling factor (useful for “closer” map without changing the tile zoom)
- `zoom-delta` — small integer adjustment on top of the chosen zoom (optional)
- `marker`, `marker-fill-color`, `marker-outline-color`
- `path-thick`, `path-border`, and the `path-*` colors for track styling

## OpenStreetMap tile usage & caching (important)

Tiles are fetched from:

- `https://tile.openstreetmap.org/{z}/{x}/{y}.png`

Caching:
- Disk cache directory: `tile_cache/`
- Minimum TTL: **7 days**
- Cached path format: `tile_cache/{z}/{x}/{y}.png`

User-Agent:
- The code sets a User-Agent string in `osm.py` (`OSM_USER_AGENT`).
- **You should change it** to identify your project and provide a contact method, per OSM tile usage policy.

Attribution:
- The map panel renders: `© OpenStreetMap contributors`

Please follow the OpenStreetMap tile usage policy.

## Performance tips

- First run may be slower while the tile cache warms up.
- If you don’t need the map, disable it: `<map ... display="false">`.
- For quick layout iteration, temporarily reduce:
  - output resolution in `<video>`
  - `<fps>`
  - or test with a shorter GPX file segment

## Troubleshooting

**`TypeError: 'type' object is not subscriptable`**
- You’re almost certainly running an older Python. Use **Python 3.10+**.

**`ffmpeg not found on PATH`**
- Install ffmpeg and ensure it’s available as `ffmpeg` in your terminal.

**Output has a solid background instead of transparency**
- Ensure the layout has:
  ```xml
  <transparent_background>True</transparent_background>
  ```
- Use a `.mov` output (the current encoder pipeline is ProRes + alpha).

**Map tiles not loading**
- Check network access.
- Make sure you updated `OSM_USER_AGENT` in `osm.py`.
- Re-run to populate `tile_cache/`.

## Repo structure

- `gpxoverlay_monolith.py` — main entry point (parses args, renders frames, pipes to ffmpeg)
- `layout.py` — XML parsing + widget/map placement
- `gpx.py` — GPX parsing + motion estimation/smoothing (default: Kalman RTS)
- `osm.py` — tile fetching/caching + moving map renderer
- `asi.py`, `alt.py`, `vsi.py`, `di.py` — analog gauge renderers
- `graphics.py` — static background/panel rendering
- `widgets.py` — value extraction/formatting per widget type
- `renderer.py` — encoder probing utilities (kept for experimentation/expansion)
- `utils.py` — shared helpers + CLI argument parsing

## License

No license has been selected yet. Before publishing to GitHub, add a `LICENSE` file (MIT/Apache-2.0/GPL/etc.) that matches how you want others to use the code.

## Credits

- OpenStreetMap contributors (tiles + attribution)
- ffmpeg
- Pillow / tqdm
