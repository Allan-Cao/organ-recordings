"""Turn a phone/camera video into a blurred lyrics video (landscape or portrait) carrying the recorder's audio."""

import json
import subprocess
from pathlib import Path
from typing import Literal, NamedTuple

from constants import FPS, MIN_CROP
from themes import FONTS

BLUR = 14.0  # gaussian sigma, in pixels of a 1080p frame (short side), for the picture: nobody must be recognisable
DIM = 0.2  # darken the framed picture by this fraction (multiplicatively, toward black) so the lyrics stand out
FILL_BLUR = 12.0  # sigma for the blurred fill behind a pillar/letterboxed picture, at its 1/4 working size
CLOSE = 0.03  # source aspect within 3% of the output's: fill the frame instead of pillarboxing
SEEK_MARGIN = 2.0  # seek the input video to this many seconds before the first frame needed
BT709 = "setparams=color_primaries=bt709:color_trc=bt709:colorspace=bt709"  # output tags (ffmpeg takes the frame's)
HDR = {"arib-std-b67": "HLG", "smpte2084": "PQ"}  # color_transfer of HDR video: iPhone HLG/Dolby Vision, HDR10
# HDR -> BT.709 SDR on the CPU (zscale): to linear light (1.0 = 100 nits), hable tone curve, back to 8-bit BT.709
TONEMAP = (
    "setparams=color_trc={color_transfer}:color_primaries={color_primaries}:colorspace={color_space},"
    "zscale=t=linear:npl=100,format=gbrpf32le,zscale=p=bt709,tonemap=hable:desat=0,"
    "zscale=t=bt709:m=bt709:r=tv,format=yuv420p"
)

Orientation = Literal["landscape", "portrait"]
Box = tuple[int, int, int, int]  # x, y, w, h


class Framing(NamedTuple):
    mode: Literal["crop", "cover", "fill"]  # crop region / whole source / blurred-fill pillar- or letterbox
    region: Box  # source pixels that end up in the frame (the whole source for "fill")


def output_size(orientation: Orientation = "landscape", height: int | None = None) -> tuple[int, int]:
    """(width, height) of the output: 16:9 or 9:16, 1920x1080 / 1080x1920 by default."""
    height = height or (1080 if orientation == "landscape" else 1920)
    width = height * 16 / 9 if orientation == "landscape" else height * 9 / 16
    return round(width / 2) * 2, height


def cover(box: Box, aspect: float) -> Box:
    """The centred part of box with the given aspect (w/h), as large as possible."""
    x, y, w, h = box
    if w / h > aspect:
        cw, ch = min(w, round(h * aspect / 2) * 2), h
    else:
        cw, ch = w, min(h, round(w / aspect / 2) * 2)
    return x + (w - cw) // 2, y + (h - ch) // 2, cw, ch


def framing(source: tuple[int, int], out: tuple[int, int], crop: Box | None = None) -> Framing:
    """Which part of the (rotated) source fills the output frame, and how."""
    sw, sh = source
    aspect = out[0] / out[1]
    if crop:
        x, y, w, h = crop
        if x < 0 or y < 0 or w <= 0 or h <= 0 or x + w > sw or y + h > sh:
            raise ValueError(f"crop {crop} is outside the {sw}x{sh} video")
        region = cover(crop, aspect)
        if min(region[2:]) < MIN_CROP:
            raise ValueError(
                f"crop {crop} is only {region[2]}x{region[3]} pixels once trimmed to the {out[0]}:{out[1]} frame"
                f" shape; it needs at least {MIN_CROP} on each side"
            )
        return Framing("crop", region)
    if abs(sw / sh / aspect - 1) <= CLOSE:
        return Framing("cover", cover((0, 0, sw, sh), aspect))
    return Framing("fill", (0, 0, sw, sh))


def probe_stream(video: Path) -> dict:
    """ffprobe's description of the first video stream; raises CalledProcessError if there is none."""
    cmd = ["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_streams", "-of", "json", str(video)]
    streams = json.loads(subprocess.check_output(cmd)).get("streams")
    if not streams:
        raise subprocess.CalledProcessError(1, cmd, "no video stream")
    return streams[0]


def probe_color(video: Path) -> dict[str, str]:
    """The first video stream's color_transfer, color_primaries, color_space and pix_fmt ("" if untagged)."""
    stream = probe_stream(video)
    return {key: stream.get(key, "") for key in ["color_transfer", "color_primaries", "color_space", "pix_fmt"]}


def to_sdr(color: dict[str, str]) -> str:
    """Filters (with a leading comma) tone-mapping an HDR source (per probe_color) to BT.709 SDR; "" for SDR."""
    if color.get("color_transfer") not in HDR:
        return ""
    defaults = {"color_primaries": "bt2020", "color_space": "bt2020nc"}  # what HDR phone video always uses
    return "," + TONEMAP.format(**(defaults | {k: v for k, v in color.items() if v}))


def probe_size(video: Path) -> tuple[int, int]:
    """Display size of the first video stream, after the rotation ffmpeg applies by default."""
    stream = probe_stream(video)
    rotation = stream.get("tags", {}).get("rotate", 0)
    for side in stream.get("side_data_list", []):
        rotation = side.get("rotation", rotation)
    w, h = stream["width"], stream["height"]
    return (h, w) if int(float(rotation)) % 180 else (w, h)


def picture(frame: Framing, out: tuple[int, int], blur: float, sdr: str = "") -> str:
    """Filtergraph from [src] to a blurred, framed [pic] of the output size. Blurs at half/quarter size for speed.

    sdr (to_sdr()) runs right after the first downscale: tone-mapping a 4K HDR frame costs ~16x more.
    """
    w, h = out
    k = min(w, h) / 540  # working size: short side 540, where the 1080p sigma halves
    small = f"{round(w / k / 2) * 2}:{round(h / k / 2) * 2}"
    if frame.mode != "fill":
        x, y, cw, ch = frame.region
        return f"[src]crop={cw}:{ch}:{x}:{y},scale={small}{sdr},gblur=sigma={blur / 2:g},scale={w}:{h},setsar=1[pic]"
    tiny = f"{round(w / k / 4) * 2}:{round(h / k / 4) * 2}"
    return (
        "[src]split[a][b];"
        f"[a]scale={tiny}:force_original_aspect_ratio=increase,crop={tiny}{sdr},gblur=sigma={FILL_BLUR:g},"
        f"eq=brightness=-0.12:saturation=0.8,scale={w}:{h},setsar=1[bg];"
        f"[b]scale={small}:force_original_aspect_ratio=decrease:force_divisible_by=2{sdr},gblur=sigma={blur / 2:g},"
        f"scale={w}:{h}:force_original_aspect_ratio=decrease:force_divisible_by=2,setsar=1[fg];"
        "[bg][fg]overlay=(W-w)/2:(H-h)/2[pic]"
    )


def darken(dim: float) -> str:
    """Filter scaling 8-bit limited-range YUV toward black by (1 - dim): the same as multiplying R, G and B."""
    if not 0 <= dim <= 1:
        raise ValueError(f"dim must be between 0 and 1, not {dim}")
    k = f"{1 - dim:.4g}"
    return f"lutyuv=y=16+(val-16)*{k}:u=128+(val-128)*{k}:v=128+(val-128)*{k}"


def filter_escape(value):
    """Quote a filter option value (e.g. a path) for use inside -filter_complex."""
    for c in "\\':":
        value = value.replace(c, "\\" + c)  # option level
    for c in "\\'[],;":
        value = value.replace(c, "\\" + c)  # filtergraph level
    return value


def build_command(
    video: Path,
    audio: Path,
    ass: Path | None,
    out: Path,
    offset: float,
    drift: float,
    duration: float,
    blur: float = BLUR,
    dim: float = DIM,
    start: float = 0.0,
    length: float | None = None,
    orientation: Orientation = "landscape",
    height: int | None = None,
    crop: Box | None = None,
    source_size: tuple[int, int] | None = None,
    color: dict[str, str] | None = None,
) -> list[str]:
    """ffmpeg argv: output time t (audio time start + t) shows the video at offset + (start + t) * (1 + drift).

    source_size is the video's display size after rotation (probed when omitted); crop is (x, y, w, h) in it.
    color is probe_color(video) (probed when omitted): an HDR source is tone-mapped to SDR first. Output is BT.709.
    dim darkens the framed picture (0 = unchanged, 1 = black), under the lyrics.
    """
    size = output_size(orientation, height)
    frame = framing(source_size or probe_size(video), size, crop)
    length = duration - start if length is None else min(length, duration - start)
    rate = 1 + drift
    seek = max(0.0, offset + start * rate - SEEK_MARGIN)
    shift = (seek - offset) / rate - start  # PTS after the seek are video time - seek; make them audio time - start
    timing = f"setpts=PTS/{rate:.9f}+{shift:.6f}/TB,fps={FPS}:start_time=0,tpad=stop=-1:stop_mode=clone"
    sdr = to_sdr(probe_color(video) if color is None else color)
    graph = f"[0:v]{timing},trim=end={length:.6f}[src];{picture(frame, size, blur, sdr)};[pic]format=yuv420p,{BT709}"
    if dim:
        graph += "," + darken(dim)
    if ass:  # the subtitles are in audio time: shift the clock to it while rendering them
        subtitles = (
            f"ass=filename={filter_escape(str(ass))}:fontsdir={filter_escape(str(FONTS))}"  # the themes' vendored fonts
        )
        graph += f",setpts=PTS+{start:.6f}/TB,{subtitles},setpts=PTS-{start:.6f}/TB"
    return [
        *["ffmpeg", "-y", "-loglevel", "warning", "-stats"],
        *(["-ss", f"{seek:.6f}"] if seek else []),
        *["-i", str(video)],
        *(["-ss", f"{start:.6f}"] if start else []),
        *["-t", f"{length:.6f}", "-i", str(audio)],
        *["-filter_complex", graph + "[v]", "-map", "[v]", "-map", "1:a"],
        *["-c:v", "libx264", "-preset", "medium", "-crf", "18", "-r", str(FPS)],
        *["-color_primaries", "bt709", "-color_trc", "bt709", "-colorspace", "bt709"],
        *["-c:a", "copy", "-t", f"{length:.6f}", str(out)],  # audio is copied bit-for-bit, never re-encoded
    ]


def render(*args, **kwargs):
    subprocess.run(build_command(*args, **kwargs), check=True)
