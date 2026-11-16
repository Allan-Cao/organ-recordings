"""Make YouTube videos (slides + audio) from organ recordings. See README.md."""

import argparse
import re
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
TEMPLATE = """\
title: {title}
subtitle: {subtitle}
color: {color}

# Each [m:ss] marker starts a new slide at that time in the audio; the text under it is the slide.
# The intro slide (title + subtitle) shows from 0:00 until the first marker.
# A marker with no text under it shows the intro slide again.
# Organ piece with no verses? Delete everything below this line.
# Optional: put a photo (jpg/png) in this folder to use it as the intro background.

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


def create(audio):
    if not audio.is_file():
        sys.exit(f"No such audio file: {audio}")
    title = input("Hymn name: ").strip()
    subtitle = input("Subtitle shown under the title (author / composer): ").strip()
    default = list(COLORS)[len(list(Path().glob("*/slides.txt"))) % len(COLORS)]
    color = input(f"Colour ({', '.join(COLORS)}, or #hex) [{default}]: ").strip() or default
    ImageColor.getrgb(COLORS.get(color, color))  # fail now on a typo, not at generate time
    folder = Path(title.replace("/", "-"))
    folder.mkdir()
    shutil.copy2(audio, folder)
    (folder / "slides.txt").write_text(TEMPLATE.format(title=title, subtitle=subtitle, color=color))
    print(f"\nCreated '{folder}/'. Edit '{folder}/slides.txt', then run `uv run hymn.py` to make the video.")


def generate(folder):
    meta, slides = parse(folder)
    audio = next((p for p in sorted(folder.iterdir()) if p.suffix.lower() in AUDIO), None)
    if not audio:
        sys.exit(f"No audio file in '{folder}/'")
    probe = ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(audio)]
    duration = float(subprocess.check_output(probe))
    times = [0.0, *(t for t, _ in slides), duration]
    if any(a >= b for a, b in zip(times, times[1:], strict=False)):
        sys.exit(
            f"Timings in '{folder}/slides.txt' must increase and fit in the audio ({duration:.0f}s): {times[1:-1]}"
        )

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
    text = youtube_text(meta, [body for _, body in slides if body])
    (folder / "youtube.txt").write_text(text)
    print(f"\nWrote '{video}'\n\n--- YouTube title + description (saved to '{folder}/youtube.txt') ---\n{text}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("audio", nargs="?", type=Path, help="new recording to set up; omit to generate a video")
    args = parser.parse_args()
    if args.audio:
        return create(args.audio)
    if not (shutil.which("ffmpeg") and shutil.which("ffprobe")):
        sys.exit("ffmpeg not found. Install it with: sudo apt install ffmpeg")
    pending = sorted(p.parent for p in Path().glob("*/slides.txt") if not list(p.parent.glob("*.mkv")))
    if not pending:
        sys.exit("No folders waiting for a video. Start one with: uv run hymn.py recording.wav")
    for i, folder in enumerate(pending, 1):
        print(f"{i}. {folder}")
    generate(pending[int(input("Generate which? [1]: ") or 1) - 1])


if __name__ == "__main__":
    main()
