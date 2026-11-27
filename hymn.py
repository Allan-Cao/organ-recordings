"""Make YouTube videos from organ recordings: slides, or a blurred phone/camera video, with lyrics. See README.md."""

import argparse
import json
import math
import os
import re
import shlex
import shutil
import subprocess
import sys
from functools import cache
from pathlib import Path

from PIL import Image, ImageColor, ImageDraw, ImageFilter, ImageFont, ImageOps

SIZE = W, H = 1920, 1080
FPS = 30
FONT = "Times New Roman"  # fontconfig picks the closest installed font (Liberation Serif on most Linux)
COLORS = {  # new hymns rotate through these as the suggested default
    "green": "#38761d",
    "blue": "#1155cc",
    "red": "#85200c",
    "purple": "#5b3a9b",
    "teal": "#134f5c",
    "brown": "#7f4a12",
}
AUDIO = {".wav", ".flac", ".aiff", ".aif", ".mp3", ".m4a", ".ogg", ".opus"}
IMAGES = {".jpg", ".jpeg", ".png", ".webp"}
VIDEO = {".mp4", ".mov", ".m4v"}  # not .mkv: that is what we write, and an .mkv in a folder means "already built"
PREVIEW = "preview"  # --preview output name; these don't count as built
PREVIEWS = {f"{PREVIEW}.mkv", f"{PREVIEW} (portrait).mkv"}
PREVIEW_LENGTH = 15.0  # s
CROP_KEYS = {"landscape": "crop", "portrait": "crop_portrait"}
MIN_CROP = 64  # px: the smallest crop width/height
TEMPLATE = """\
title: {title}
subtitle: {subtitle}
color: {color}

# Each [m:ss] marker starts a new slide at that time in the audio; the text under it is the slide.
# The intro slide (title + subtitle) shows from 0:00 until the first marker.
# A marker with no text under it shows the intro slide again.
# Organ piece with no verses? Delete everything below this line.
# Optional: put a photo (jpg/png) in this folder to use it as the intro background.

# Optional: put a phone/camera video (mp4/mov/m4v) in this folder to use it, blurred, instead of the slides.
# The recording replaces its sound and is synced to it automatically. To change a setting below,
# delete the "# " in front of it:
#   blur           how strongly the picture is blurred (0 = sharp, default 14)
#   dim            how much to darken the picture so the lyrics stand out (0 to 1, default 0.2)
#   crop           x,y,w,h: the part of the video shown in the landscape version, in pixels as the video plays
#   crop_portrait  x,y,w,h: the same for the portrait (9:16) version
#   offset         sync by hand: the time (seconds) in the video at which the recording starts, if auto-sync fails
#   drift          with offset: how much faster the camera's clock runs than the recorder's, in ppm
#   style          lyrics look: band (white text on a dark box, default) or shadow (white text, soft shadow)
# blur: 14
# dim: 0.2
# crop: 0,0,3840,2160
# crop_portrait: 1312,0,1216,2160
# offset: 2.5
# drift: 0
# style: band

[0:00]
First verse, one line of the slide per line here

[0:00]
Second verse
"""


@cache
def font_file(style):
    return subprocess.check_output(["fc-match", "-f", "%{file}", f"{FONT}:{style}"], text=True)


def draw_text(img, text, cy, size, style="regular", box=False):
    """Draw centred text at height cy, shrunk until it fits, on a black box or with a soft shadow."""
    draw = ImageDraw.Draw(img)
    while True:
        kw = {
            "font": ImageFont.truetype(font_file(style), size),
            "anchor": "mm",
            "align": "center",
            "spacing": size * 0.55,
        }
        x0, y0, x1, y1 = draw.multiline_textbbox((W / 2, cy), text, **kw)
        if size <= 24 or (x1 - x0 <= W * 0.92 and y1 - y0 <= H * 0.9):
            break
        size -= 2
    if box:
        pad = size * 0.2
        draw.rectangle((x0 - pad, y0 - pad, x1 + pad, y1 + pad), fill="black")
    else:
        shadow = Image.new("RGBA", SIZE, (0, 0, 0, 0))
        ImageDraw.Draw(shadow).multiline_text((W / 2 + 3, cy + 3), text, fill="black", **kw)
        img.alpha_composite(shadow.filter(ImageFilter.GaussianBlur(4)))
    draw.multiline_text((W / 2, cy), text, fill="white", **kw)


def intro_slide(meta, color, photo):
    img = ImageOps.fit(Image.open(photo), SIZE).convert("RGBA") if photo else Image.new("RGBA", SIZE, color)
    draw_text(img, meta["title"], H * 0.42, 100, box=True)
    if meta.get("subtitle"):
        draw_text(img, meta["subtitle"], H * 0.61, 56, style="italic", box=True)
    return img.convert("RGB")


def verse_slide(text, color):
    img = Image.new("RGBA", SIZE, color)
    draw_text(img, text, H / 2, 74)
    return img.convert("RGB")


def seconds(t):
    """'1:23.5' -> 83.5"""
    return sum(float(x) * 60**i for i, x in enumerate(reversed(t.split(":"))))


def parse(folder):
    """Return (meta dict, [(start_seconds, slide_text), ...]) from slides.txt."""
    head, *rest = re.split(r"^\[(.+?)\][^\n]*$", (folder / "slides.txt").read_text(), flags=re.M)
    meta = dict(re.findall(r"^(\w+):[ \t]*(.*?)[ \t]*$", head, flags=re.M))
    return meta, [(seconds(t), body.strip()) for t, body in zip(rest[::2], rest[1::2], strict=True)]


def youtube_text(meta, verses):
    """Suggested YouTube title (first line) and description."""
    title, subtitle = meta["title"], meta.get("subtitle", "")
    if verses:
        description = "\n\n".join([f"Organ Hymns for Congregational Singing\n{subtitle}", *verses])
        return f"{title} - Organ Accompaniment / Hymn / Lyrics\n\n{description}\n"
    composer = re.sub(r"\s*\(.*", "", subtitle)  # "J. G. Walther (1684-1748)" -> "J. G. Walther"
    return f"{title} - {composer}\n\n{title}\n{subtitle}\n"


def create(audio, video=None):
    if not audio.is_file() or audio.suffix.lower() not in AUDIO:
        sys.exit(f"Not an audio file ({', '.join(sorted(AUDIO))}): {audio}")
    if video and (not video.is_file() or video.suffix.lower() not in VIDEO):
        sys.exit(f"Not a video file ({', '.join(sorted(VIDEO))}): {video}")
    title = input("Hymn name: ").strip()
    folder = Path(title.replace("/", "-"))
    if not title:
        sys.exit("The hymn name can't be empty: it names the folder and the video")
    if folder.exists():
        sys.exit(f"'{folder}/' already exists here: pick another name, or delete or rename that folder first")
    subtitle = input("Subtitle shown under the title (author / composer): ").strip()
    default = list(COLORS)[len(list(Path().glob("*/slides.txt"))) % len(COLORS)]
    color = input(f"Colour ({', '.join(COLORS)}, or #hex) [{default}]: ").strip() or default
    ImageColor.getrgb(COLORS.get(color, color))  # fail now on a typo, not at generate time
    folder.mkdir()
    shutil.copy2(audio, folder)
    if video:
        try:
            os.link(video, folder / video.name)  # videos can be GBs: share the file instead of copying it
        except OSError:  # different filesystem, or links not supported
            shutil.copy2(video, folder)
    (folder / "slides.txt").write_text(TEMPLATE.format(title=title, subtitle=subtitle, color=color))
    print(f"\nCreated '{folder}/'. Edit '{folder}/slides.txt', then run `uv run hymn.py` to make the video.")
    if video:
        print(f"To check sync, framing and lyrics first: uv run hymn.py {shlex.quote(str(folder))} --preview 0:30+15")


def probe_duration(path, stream="a:0"):
    """Duration of the file's first audio ("a:0") / video ("v:0") stream, else of the file; seconds."""
    probe = ["ffprobe", "-v", "error", "-select_streams", stream, "-show_entries", "stream=duration:format=duration"]
    info = json.loads(subprocess.check_output([*probe, "-of", "json", str(path)]))
    found = [s.get("duration") for s in info.get("streams", [])] + [info.get("format", {}).get("duration")]
    duration = next((float(d) for d in found if d not in (None, "N/A")), None)
    if duration is None:
        raise subprocess.CalledProcessError(1, [*probe, str(path)], "no duration")
    return duration


def failed(error):
    """Exit message for an ffmpeg/ffprobe run that failed, naming the files it read (e.g. a corrupt one)."""
    cmd = [str(a) for a in error.cmd]
    files = [b for a, b in zip(cmd, cmd[1:], strict=False) if a == "-i"] or cmd[-1:]
    return (
        f"{Path(cmd[0]).name} could not process {' / '.join(repr(f) for f in files)} (see any message above)."
        " Check that the file plays, isn't damaged and has finished copying."
    )


def built(folder):
    """Whether the folder already has its video (preview.mkv / preview (portrait).mkv don't count)."""
    return any(p.name not in PREVIEWS for p in folder.glob("*.mkv"))


def media(folder):
    """(recorder audio, phone/camera video or None) in folder; exits unless there is exactly one audio file."""
    files = sorted(p for p in folder.iterdir() if p.is_file())
    found = []
    for kind, extensions in [("audio", AUDIO), ("video", VIDEO)]:
        matches = [p for p in files if p.suffix.lower() in extensions]
        if len(matches) > 1:
            sys.exit(f"Several {kind} files in '{folder}/', keep only one: {', '.join(p.name for p in matches)}")
        found.append(matches[0] if matches else None)
    if not found[0]:
        sys.exit(f"No audio file in '{folder}/'")
    return tuple(found)


def number(meta, key, low=None, high=None):
    """slides.txt header value meta[key] as a float in [low, high], None if absent; exits if invalid."""
    if key not in meta:
        return None
    try:
        value = float(meta[key])
    except ValueError:
        value = math.nan
    if not math.isfinite(value) or (low is not None and value < low) or (high is not None and value > high):
        limits = (
            f" from {low:g} to {high:g}" if high is not None else f" of at least {low:g}" if low is not None else ""
        )
        sys.exit(f"slides.txt: '{key}: {meta[key]}' should be a number{limits}")
    return value


def box(meta, key):
    """slides.txt header value 'x,y,w,h' as a tuple of ints, None if absent; exits if invalid."""
    if key not in meta:
        return None
    try:
        x, y, w, h = (int(v) for v in meta[key].split(","))
        valid = x >= 0 and y >= 0 and w > 0 and h > 0
    except ValueError:
        valid = False
    if not valid:
        sys.exit(
            f"slides.txt: '{key}: {meta[key]}' should be x,y,w,h in whole pixels: the top-left corner, width and"
            f" height of the part of the video to show, e.g. '{key}: 960,540,1920,1080'"
        )
    if min(w, h) < MIN_CROP:
        sys.exit(f"slides.txt: '{key}: {meta[key]}' is {w}x{h} pixels; it needs at least {MIN_CROP} on each side")
    return x, y, w, h


def video_options(meta):
    """The optional video settings from a slides.txt header, validated. drift is a fraction (ppm / 1e6)."""
    options = {
        "blur": number(meta, "blur", 0),
        "dim": number(meta, "dim", 0, 1),
        "crop": {orientation: box(meta, key) for orientation, key in CROP_KEYS.items()},
        "offset": number(meta, "offset"),
        "drift": number(meta, "drift", -1000, 1000),  # ppm; real clocks are within ~100 ppm
        "style": meta.get("style"),  # None: lyrics.py's default
    }
    from lyrics import LOOKS  # imported here because lyrics imports hymn

    if options["style"] is not None and options["style"] not in LOOKS:
        sys.exit(f"slides.txt: 'style: {options['style']}' should be one of: {', '.join(LOOKS)}")
    if options["drift"] is not None:
        if options["offset"] is None:
            sys.exit("slides.txt: 'drift:' only applies together with a manual 'offset:'")
        options["drift"] *= 1e-6
    return options


def preview_arg(text):
    """--preview value 'START[+LEN]' (seconds or m:ss) -> (start, length); LEN defaults to PREVIEW_LENGTH."""
    start, plus, length = text.partition("+")
    try:
        start, length = seconds(start), seconds(length) if plus else PREVIEW_LENGTH
    except ValueError:
        start = length = math.nan
    if not (math.isfinite(start) and math.isfinite(length) and start >= 0 and length > 0):
        raise argparse.ArgumentTypeError(f"'{text}' should be START or START+LENGTH in seconds or m:ss, e.g. 60+15")
    return start, length


def height_arg(text):
    if not text.isdigit() or int(text) % 2 or int(text) < 240:
        raise argparse.ArgumentTypeError(f"'{text}' should be an even number of pixels, e.g. 1080 or 2160")
    return int(text)


def frame_height(orientation, height):
    """Output frame height for a --height (the short side: 1080 = 1920x1080 / 1080x1920)."""
    if height is None or orientation == "landscape":
        return height
    return round(height * 8 / 9) * 2  # 16:9 of the short side, kept even


def coverage(start, end, offset, drift, video_length):
    """The part of the recording's [start, end] that the video covers; exits if none of it is.

    Sync convention (sync.py): video_time = offset + audio_time * (1 + drift).
    """
    rate = 1 + drift
    first, last = max(start, -offset / rate), min(end, (video_length - offset) / rate)
    if first >= last:
        sys.exit(
            f"Recording {start:.1f}-{end:.1f}s is at {offset + start * rate:.1f}-{offset + end * rate:.1f}s in the"
            f" video, which is only {video_length:.1f}s long: there is no picture to show. Check the sync"
            f" (offset/drift) or pick a --preview section inside the video."
        )
    return first, last


def make_video(folder, meta, slides, audio, video, duration, portrait=True, height=None, preview=None):
    """Render the blurred lyrics video(s) from the folder's video; returns the output paths."""
    from lyrics import write_ass  # imported here because these modules import hymn
    from sync import MIN_CONFIDENCE, find_sync
    from video import BLUR, DIM, HDR, framing, output_size, probe_color, probe_size, render

    options = video_options(meta)
    if options["offset"] is not None:
        offset, drift = options["offset"], options["drift"] or 0.0
        print(f"Sync from slides.txt: offset {offset:+.3f}s, drift {drift * 1e6:+.1f} ppm")
    else:
        print(f"Syncing '{video.name}' to '{audio.name}'...", flush=True)
        manual = (
            f" find the time in the video at which the recording starts (e.g. a clap) and add it to the header of"
            f" '{folder}/slides.txt' as 'offset: <seconds>'."
        )
        try:
            result = find_sync(video, audio)
        except subprocess.CalledProcessError:  # e.g. the video has no sound track to sync with
            sys.exit(f"Auto-sync failed: could not read the sound of '{video.name}'. To sync by hand,{manual}")
        offset, drift = result.offset, result.drift
        print(f"Sync: offset {offset:+.3f}s, drift {drift * 1e6:+.1f} ppm, confidence {result.confidence:.2f}")
        if result.confidence < MIN_CONFIDENCE:
            sys.exit(
                f"Auto-sync failed (confidence {result.confidence:.2f}, needs {MIN_CONFIDENCE}). Are the video and"
                f" '{audio.name}' the same performance? If so,{manual}"
            )

    start, length = preview or (0.0, None)
    if start >= duration:
        sys.exit(f"--preview starts at {start:.1f}s, after the end of the recording ({duration:.1f}s)")
    end = duration if length is None else min(start + length, duration)
    first, last = coverage(start, end, offset, drift, probe_duration(video, "v:0"))
    if first > start + 0.5 or last < end - 0.5:
        print(f"Note: the video only covers {first:.1f}-{last:.1f}s of the recording; its edge frames are held.")

    source, color = probe_size(video), probe_color(video)
    if color["color_transfer"] in HDR:
        print(f"HDR video ({HDR[color['color_transfer']]}, {color['pix_fmt']}): tone-mapping it to SDR")
    subtitles = folder / "subtitles"
    subtitles.mkdir(exist_ok=True)
    name = PREVIEW if preview else folder.name
    outputs = []
    for orientation in ["landscape", "portrait"] if portrait else ["landscape"]:
        size = output_size(orientation, frame_height(orientation, height))
        crop = options["crop"][orientation]
        try:
            framing(source, size, crop)
        except ValueError as e:
            sys.exit(f"slides.txt: '{CROP_KEYS[orientation]}': {e}")
        ass = subtitles / f"{orientation}.ass"
        style = {} if options["style"] is None else {"style": options["style"]}
        write_ass(ass, meta, slides, duration, size, **style)
        out = folder / (f"{name}.mkv" if orientation == "landscape" else f"{name} (portrait).mkv")
        section = f", {start:.1f}-{end:.1f}s" if preview else ""
        print(f"\nRendering '{out}' ({size[0]}x{size[1]}{section})", flush=True)
        render(
            video,
            audio,
            ass,
            out,
            offset,
            drift,
            duration,
            blur=BLUR if options["blur"] is None else options["blur"],
            dim=DIM if options["dim"] is None else options["dim"],
            start=start,
            length=length,
            orientation=orientation,
            height=size[1],
            crop=crop,
            source_size=source,
            color=color,
        )
        outputs.append(out)
    return outputs


def slideshow(folder, meta, slides, audio, duration):
    """Render the slides + audio video; returns its path."""
    times = [0.0, *(t for t, _ in slides), duration]
    out = folder / "slides"
    out.mkdir(exist_ok=True)
    color = COLORS.get(meta.get("color"), meta.get("color", "green"))
    photo = next((p for p in sorted(folder.iterdir()) if p.suffix.lower() in IMAGES), None)
    intro_slide(meta, color, photo).save(out / "00.png")
    concat = []
    for i, (_, text) in enumerate(slides, 1):
        name = f"{i:02}.png" if text else "00.png"
        if text:
            verse_slide(text, color).save(out / name)
        concat.append(name)
    lines = [f"file '{n}'\nduration {b - a}\n" for n, a, b in zip(["00.png", *concat], times, times[1:], strict=False)]
    lines.append(f"file '{(['00.png', *concat])[-1]}'\n")  # concat demuxer needs the last file repeated
    (out / "concat.txt").write_text("".join(lines))

    video = folder / f"{folder.name}.mkv"
    subprocess.run(
        ["ffmpeg", "-y", "-loglevel", "warning", "-stats"]
        + ["-f", "concat", "-safe", "0", "-i", str(out / "concat.txt"), "-i", str(audio)]
        + ["-vf", f"fps={FPS}", "-c:v", "libx264", "-tune", "stillimage", "-crf", "18", "-pix_fmt", "yuv420p"]
        + ["-c:a", "copy", "-t", str(duration), str(video)],  # audio is copied bit-for-bit, never re-encoded
        check=True,
    )
    return video


def generate(folder, portrait=True, height=None, preview=None):
    meta, slides = parse(folder)
    audio, video = media(folder)
    duration = probe_duration(audio)
    times = [0.0, *(t for t, _ in slides), duration]
    if any(a >= b for a, b in zip(times, times[1:], strict=False)):
        sys.exit(
            f"Timings in '{folder}/slides.txt' must increase and fit in the audio ({duration:.0f}s): {times[1:-1]}"
        )
    if video:
        outputs = make_video(folder, meta, slides, audio, video, duration, portrait, height, preview)
    elif preview:
        sys.exit(f"--preview needs a video (mp4/mov/m4v) in '{folder}/'; without one it makes a slideshow")
    else:
        if height or not portrait:
            print("Note: --height and --no-portrait are for videos; this folder has none, so they're ignored.")
        outputs = [slideshow(folder, meta, slides, audio, duration)]
    wrote = "".join(f"\nWrote '{p}'" for p in outputs)
    if preview:
        return print(wrote)
    text = youtube_text(meta, [body for _, body in slides if body])
    (folder / "youtube.txt").write_text(text)
    print(f"{wrote}\n\n--- YouTube title + description (saved to '{folder}/youtube.txt') ---\n{text}")


def main():
    parser = argparse.ArgumentParser(
        description=__doc__,
        epilog="examples: hymn.py rec.wav [clip.mp4] (set up) | hymn.py (choose a folder to build) |"
        " hymn.py 'Hark! The Herald Angels Sing' --preview 1:00+15 (build that folder)",
    )
    parser.add_argument(
        "paths",
        nargs="*",
        type=Path,
        metavar="PATH",
        help="RECORDING [VIDEO]: set up a new hymn folder | FOLDER: build that hymn folder | none: pick one to build",
    )
    parser.add_argument("--no-portrait", action="store_true", help="video: build landscape only, not also portrait")
    parser.add_argument("--height", type=height_arg, help="video: short side in pixels (default 1080; 2160 = 4K)")
    parser.add_argument(
        "--preview",
        type=preview_arg,
        metavar="START[+LEN]",
        help=f"video: render only LEN (default {PREVIEW_LENGTH:g}) seconds from START (s or m:ss) to preview*.mkv",
    )
    args = parser.parse_args()
    for path in args.paths:
        if not path.exists():
            sys.exit(f"No such folder or file: '{path}'")
    if args.paths and not args.paths[0].is_dir():
        audio = [p for p in args.paths if p.suffix.lower() in AUDIO]
        video = [p for p in args.paths if p.suffix.lower() in VIDEO]
        if len(audio) != 1 or len(video) > 1 or len(audio) + len(video) != len(args.paths):
            parser.error(f"to set up a hymn, give one recording ({', '.join(sorted(AUDIO))}) and optionally one video")
        if args.no_portrait or args.height or args.preview:
            parser.error("--no-portrait, --height and --preview are for building a folder, not setting one up")
        return create(audio[0], video[0] if video else None)
    if not (shutil.which("ffmpeg") and shutil.which("ffprobe")):
        sys.exit("ffmpeg not found. Install it with: sudo apt install ffmpeg")
    if args.paths:
        if len(args.paths) > 1:
            parser.error("give one hymn folder to build")
        folder = args.paths[0].resolve()
        if not (folder / "slides.txt").is_file():
            sys.exit(f"No slides.txt in '{folder}/': not a hymn folder")
    else:
        pending = sorted(p.parent for p in Path().glob("*/slides.txt") if not built(p.parent))
        if not pending:
            sys.exit("No folders waiting for a video. Start one with: uv run hymn.py recording.wav [video.mp4]")
        for i, folder in enumerate(pending, 1):
            print(f"{i}. {folder}")
        choice = input("Generate which? [1]: ").strip() or "1"
        while not (choice.isdigit() and 0 < int(choice) <= len(pending)):
            choice = input(f"Type a number from 1 to {len(pending)}: ").strip()
        folder = pending[int(choice) - 1]
    try:
        generate(folder, portrait=not args.no_portrait, height=args.height, preview=args.preview)
    except subprocess.CalledProcessError as e:  # ffprobe/ffmpeg on a corrupt or unreadable file
        sys.exit(failed(e))


if __name__ == "__main__":
    main()
