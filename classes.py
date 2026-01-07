from typing import Dict
from dataclasses import dataclass
from datetime import datetime
from typing import List, Optional, Tuple
from PIL import ImageFont

@dataclass(frozen=True)
class TrackData:
    t0: datetime
    times_s: List[float]
    lat: List[float]
    lon: List[float]
    ele_m: List[float]
    speed_mps: List[float]
    vspeed_mps: List[float]
    heading_deg: List[float]

@dataclass(frozen=True)
class Widget:
    type: str
    name: str
    unit: str
    fmt: Optional[str]
    position: str
    align: str
    width: int
    height: int
    margin: int
    padding: int
    border: int
    border_color: Tuple[int, int, int, int]
    bg_color: Tuple[int, int, int, int]
    text_shadow: int
    with_label: bool
    with_unit: bool
    render: str                  # "digital" (default) or "analog"
    gauge: Dict[str, str]        # params from <gauge>...</gauge>

@dataclass(frozen=True)
class MapOverlay:
    display: bool
    position: str
    width: int
    height: int
    margin: int
    border: int
    border_color: Tuple[int, int, int, int]
    bg_color: Tuple[int, int, int, int]

    marker: int
    marker_fill_color: Tuple[int, int, int, int]
    marker_outline_color: Tuple[int, int, int, int]

    path_thick: float
    path_border: float
    path_dim_color: Tuple[int, int, int, int]
    path_color: Tuple[int, int, int, int]
    path_border_dim_color: Tuple[int, int, int, int]
    path_border_color: Tuple[int, int, int, int]

    zoom: Optional[int]
    zoom_delta: int
    zoom_factor: float


@dataclass(frozen=True)
class VideoSettings:
    width: Optional[int]                 # final output width (px)
    height: Optional[int]                # final output height (px)
    fps: Optional[int]                   # output fps
    aspect_ratio: Optional[float]        # used only if one of width/height is missing
    background_transparent: bool
    background_color: Tuple[int, int, int, int]  # RGBA
    background_image: Optional[str]      # path to image; overrides background_color if set

@dataclass(frozen=True)
class Layout:
    widgets: List[Widget]
    map: Optional[MapOverlay]
    ref_w: int
    ref_h: int
    video: VideoSettings

class FontCache:
    def __init__(self) -> None:
        self._cache: Dict[Tuple[int, bool], ImageFont.ImageFont] = {}

        # Value (bold) vs Unit (regular)
        self._value_fonts = [
            "DejaVuSans-Bold.ttf",
            "Arial Bold.ttf",
            "LiberationSans-Bold.ttf",
            "Arialbd.ttf",  # common Windows name
        ]
        self._unit_fonts = [
            "DejaVuSans.ttf",
            "Arial.ttf",
            "LiberationSans-Regular.ttf",
        ]

    def get(self, size: int, bold: bool = False) -> ImageFont.ImageFont:
        size = max(10, int(size))
        key = (size, bool(bold))
        f = self._cache.get(key)
        if f is not None:
            return f

        names = self._value_fonts if bold else self._unit_fonts
        for name in names:
            try:
                f = ImageFont.truetype(name, size=size)
                self._cache[key] = f
                return f
            except Exception:
                pass

        f = ImageFont.load_default()
        self._cache[key] = f
        return f

@dataclass
class PlacedWidget:
    widget: Widget
    rect: Tuple[int, int, int, int]  # x,y,w,h
    label_pos: Tuple[int, int]
    label_fs: int
    value_fs: int
    unit_fs: int

@dataclass
class PlacedMap:
    map: MapOverlay
    rect: Tuple[int, int, int, int]  # x,y,w,h