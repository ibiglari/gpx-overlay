from typing import Tuple
from typing import List, Optional
from PIL import Image, ImageDraw
from modules.classes import FontCache, PlacedMap, PlacedWidget, VideoSettings

def _build_background(out_w: int, out_h: int, video: VideoSettings) -> Image.Image:
    """Construct the base background image according to <video> settings.

    Respects transparent backgrounds, optional background images (scaled and
    center-cropped), or a solid RGBA background color from the layout.
    """
    # If you want a transparent overlay, ignore any solid background.
    # (If you want "background_image" sometimes, add a separate flag.)
    if getattr(video, "background_transparent", False):
        return Image.new("RGBA", (out_w, out_h), (0, 0, 0, 0))

    if video.background_image:
        img = Image.open(video.background_image).convert("RGBA")
        iw, ih = img.size
        if iw <= 0 or ih <= 0:
            raise RuntimeError(f"Invalid background image size: {video.background_image}")

        scale = max(out_w / iw, out_h / ih)
        nw = max(1, int(round(iw * scale)))
        nh = max(1, int(round(ih * scale)))
        img = img.resize((nw, nh), resample=Image.LANCZOS)

        x0 = max(0, (nw - out_w) // 2)
        y0 = max(0, (nh - out_h) // 2)
        img = img.crop((x0, y0, x0 + out_w, y0 + out_h))
        return img

    return Image.new("RGBA", (out_w, out_h), video.background_color)

def build_static_base(
    out_w: int,
    out_h: int,
    widgets: List[PlacedWidget],
    placed_map: Optional[PlacedMap],
    sx: float,
    sy: float,
    fc: FontCache,
    video: VideoSettings,
) -> Image.Image:
    """Pre-render the static parts of a frame: background, panels, and map box.

    This is called once per render and reused for each frame, with only the
    moving map and dynamic widget contents drawn on top in the main loop.
    """
    # background comes from layout <video> (image or solid color)
    base = _build_background(out_w, out_h, video)
    draw = ImageDraw.Draw(base)

    s = min(sx, sy)

    # Widget boxes + labels are static
    for pw in widgets:
        w = pw.widget
        x, y, ww, hh = pw.rect
        border_w = int(round(w.border * s))
        shadow = int(round(w.text_shadow * s))

        if border_w > 0:
            draw.rectangle([x, y, x + ww, y + hh], fill=w.bg_color, outline=w.border_color, width=border_w)
        else:
            draw.rectangle([x, y, x + ww, y + hh], fill=w.bg_color)

    # Map placeholder background/border is static; panel is composited per-frame
    if placed_map:
        mo = placed_map.map
        mx, my, mw, mh = placed_map.rect
        border_w = int(round(mo.border * s))
        draw.rectangle([mx, my, mx + mw, my + mh], fill=mo.bg_color)
        if border_w > 0:
            draw.rectangle([mx, my, mx + mw, my + mh], outline=mo.border_color, width=border_w)

    return base

def _composite_rgba_onto_frame(frame: Image.Image, src_rgba: Image.Image, xy: Tuple[int, int]) -> None:
    """Works for both RGBA and RGB destination frames."""
    if frame.mode == "RGBA":
        frame.alpha_composite(src_rgba, xy)
    else:
        # paste with alpha as mask (renders onto RGB frames)
        frame.paste(src_rgba.convert(frame.mode), xy, src_rgba.split()[-1])
