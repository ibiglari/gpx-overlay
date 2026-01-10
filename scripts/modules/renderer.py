import subprocess
import sys
from typing import List, Tuple


def _encoder_works(enc: str, opts: List[str]) -> bool:
    """Return True if a given ffmpeg video encoder/option combo successfully encodes a tiny test clip."""
    cmd = [
        "ffmpeg", "-hide_banner", "-loglevel", "error",
        "-f", "lavfi", "-i", "color=c=black:s=64x64:r=30",
        "-t", "0.1",
        "-an",
        "-c:v", enc,
        *opts,
        "-f", "null", "-"
    ]
    try:
        r = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        return r.returncode == 0
    except Exception:
        return False


def _encoder_opts(enc: str) -> List[str]:
    """Return reasonable default encoding options for a given ffmpeg encoder name."""
    if enc.endswith("_nvenc"):
        return ["-preset", "p5", "-rc", "vbr", "-cq", "19", "-b:v", "0"]
    if enc.endswith("_videotoolbox"):
        return ["-b:v", "20M", "-maxrate", "30M", "-bufsize", "60M"]
    if enc.endswith("_qsv"):
        return ["-global_quality", "20"]
    if enc.endswith("_amf"):
        return ["-quality", "quality"]
    if enc == "libx264":
        return ["-preset", "veryfast", "-crf", "18"]
    if enc == "libx265":
        return ["-preset", "medium", "-crf", "24"]
    return []


def choose_working_encoder(prefer_hevc: bool = False) -> Tuple[str, List[str]]:
    """Probe ffmpeg for a hardware-accelerated or software encoder that works on this platform.

    Tries platform-appropriate encoders in order of preference (optionally
    prioritising HEVC) and returns the first encoder name plus its option list.
    """
    plat = sys.platform
    candidates: List[str] = []

    if prefer_hevc:
        if plat == "darwin":
            candidates += ["hevc_videotoolbox"]
        candidates += ["hevc_nvenc", "hevc_qsv", "hevc_amf", "libx265"]

    if plat == "darwin":
        candidates += ["h264_videotoolbox"]

    candidates += ["h264_nvenc", "h264_qsv", "h264_amf", "libx264"]

    for enc in candidates:
        opts = _encoder_opts(enc)
        if _encoder_works(enc, opts):
            return enc, opts

    return "libx264", _encoder_opts("libx264")
