"""Write the slides.txt verses as an ASS subtitle file, burnt into the video by video.py.

Each verse is shown in pages of at most MAX_LINES lines; every line is its own event, so the line spacing is ours.
"""

import subprocess
from functools import cache
from math import ceil
from pathlib import Path
from typing import Literal

from PIL import ImageFont

from hymn import FONT, SIZE, font_file

Style = Literal["band", "shadow"]

INTRO_ALONE = 8.0  # organ piece with no verses: show the title card this long
INTRO_MIN = 1.0  # first verse later than this: show the title card until it starts
FADE = 0.5  # seconds; between slides the text fades out then in, half each side of the marker
MAX_LINES = 4  # a longer verse is split into balanced pages (8 -> 4+4, 5 -> 3+2, 10 -> 4+3+3)
LEADING = 1.2  # distance between lines / ASS font size (an ASS size is ~1.1 em, so ~1.3 em)
SHRINK = 0.75  # shrink a page to fit down to this fraction of its size; wrap lines that are still too wide
# font sizes at 1080p (short side), vertical centre of the text block (fraction of height), side margin (fraction of
# width) and the height the text may fill. Portrait keeps clear of the Shorts/Reels UI: top ~12%, bottom ~20%.
LANDSCAPE = {"verse": 104, "title": 132, "subtitle": 72, "y": 0.5, "margin": 0.06, "height": 0.84}
PORTRAIT = {"verse": 80, "title": 116, "subtitle": 64, "y": 0.44, "margin": 0.075, "height": 0.6}
# per style at 1080p: outline and shadow (px), their colours (&HAABBGGRR, AA = transparency)
LOOKS = {
    "band": {"outline": 0, "shadow": 0, "outline_colour": "&HFF000000", "shadow_colour": "&HFF000000"},
    "shadow": {"outline": 1.5, "shadow": 3.0, "outline_colour": "&H50000000", "shadow_colour": "&H50000000"},
}
BAND = "&H70000000"  # ~56% black box behind the text block in the "band" style
BAND_PAD = (0.5, 0.32)  # horizontal / vertical padding around the text block, in verse font sizes
BAND_RADIUS = 0.22  # corner radius, in verse font sizes
TITLE_GAP = 0.3  # extra space between title and subtitle, in title font sizes
HEADER = """\
[Script Info]
ScriptType: v4.00+
PlayResX: {w}
PlayResY: {h}
WrapStyle: 2
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, \
Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, \
MarginV, Encoding
"""
STYLE = "Style: {},{},{},{},&H00FFFFFF,{},{},0,{},0,0,100,100,0,0,1,{:g},{:g},{},0,0,0,1\n"
EVENTS = "\n[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"


@cache
def family():
    """The installed font fontconfig substitutes for FONT (e.g. Liberation Serif), so libass and PIL agree."""
    return subprocess.check_output(["fc-match", "-f", "%{family[0]}", FONT], text=True)


def timestamp(t):
    cs = round(max(t, 0) * 100)
    return f"{cs // 360000}:{cs // 6000 % 60:02}:{cs // 100 % 60:02}.{cs % 100:02}"


def escape(text):
    """Literal text for an ASS event: neutralise override blocks/escapes, keep the typed line breaks."""
    text = text.replace("\\", "\\⁠").replace("{", "\\{").replace("}", "\\}")
    return "\\N".join(line.strip() for line in text.splitlines())


def pages(lines, max_lines=MAX_LINES):
    """Split lines into the fewest pages of <= max_lines, as even as possible, longer pages first."""
    n = max(1, ceil(len(lines) / max_lines))
    sizes = [len(lines) // n + (i < len(lines) % n) for i in range(n)]
    starts = [sum(sizes[:i]) for i in range(n)]
    return [lines[s : s + size] for s, size in zip(starts, sizes, strict=True)]


def split_time(start, end, counts):
    """Divide start..end into consecutive spans proportional to counts."""
    total, done, spans = sum(counts), 0, []
    for c in counts:
        spans.append((start + (end - start) * done / total, start + (end - start) * (done + c) / total))
        done += c
    return spans


@cache
def _font(italic, size):
    """PIL font whose line height (ascent + descent) is size px, as libass sizes fonts."""
    path = font_file("italic" if italic else "regular")
    ascent, descent = ImageFont.truetype(path, 100).getmetrics()
    return ImageFont.truetype(path, size * 100 / (ascent + descent))


def measure(line, size, italic=False):
    return _font(italic, size).getlength(line)


def wrap(line, size, width, italic=False):
    """line as one or more lines that fit width at size, broken between words as evenly as possible."""
    words = line.split()
    if len(words) < 2 or measure(line, size, italic) <= width:
        return [line]
    halves = [(" ".join(words[:i]), " ".join(words[i:])) for i in range(1, len(words))]
    a, b = min(halves, key=lambda ab: max(measure(s, size, italic) for s in ab))
    return wrap(a, size, width, italic) + wrap(b, size, width, italic)


def fit(lines, size, width, height, italic=False):
    """(font size <= size, lines) that fit width x height, shrinking down to SHRINK, then wrapping long lines."""
    floor = size * SHRINK
    lines = [part for line in lines for part in wrap(line, floor, width, italic)]
    while size > floor and (
        max(measure(line, size, italic) for line in lines) > width or len(lines) * size * LEADING > height
    ):
        size -= 1
    return round(size), lines


def write_ass(
    path: Path,
    meta: dict[str, str],
    verses: list[tuple[float, str]],
    duration: float,
    size: tuple[int, int] = SIZE,
    style: Style = "band",
) -> None:
    """Subtitles for the audio timeline in a size[0] x size[1] frame: the title card, then each verse until the next.

    style "band": white text on a translucent dark box; "shadow": white text with a thin dark outline and drop shadow.
    """
    if style not in LOOKS:
        raise ValueError(f"style must be one of {', '.join(LOOKS)}, not {style!r}")
    w, h = size
    layout = PORTRAIT if h > w else LANDSCAPE
    k = min(w, h) / 1080
    margin = round(w * layout["margin"])
    width, height = w - 2 * margin, h * layout["height"]
    verse_size = layout["verse"] * k

    def block(groups):
        """[(style, lines, size, italic)] -> [(style, line, size, y)] centred around the layout's y, and its bbox."""
        rows, y, pitch = [], 0.0, 0.0
        for i, (name, lines, base, italic) in enumerate(groups):
            fs, lines = fit(lines, base, width, height, italic)
            if i:
                y += pitch / 2 + TITLE_GAP * pitch / LEADING + fs * LEADING / 2  # gap after the previous group
            pitch = fs * LEADING
            for j, line in enumerate(lines):
                rows.append((name, line, fs, y + j * pitch, italic))
            y += (len(lines) - 1) * pitch
        top = min(r[3] - r[2] / 2 for r in rows)
        bottom = max(r[3] + r[2] / 2 for r in rows)
        shift = h * layout["y"] - (top + bottom) / 2
        half = max(measure(r[1], r[2], r[4]) for r in rows) / 2
        rows = [(name, line, fs, y + shift) for name, line, fs, y, _ in rows]
        return rows, (w / 2 - half, top + shift, w / 2 + half, bottom + shift)

    def band(box):
        px, py = BAND_PAD[0] * verse_size, BAND_PAD[1] * verse_size
        x0, y0, x1, y1 = box[0] - px, box[1] - py, box[2] + px, box[3] + py
        bw, bh, r = x1 - x0, y1 - y0, min(BAND_RADIUS * verse_size, (y1 - y0) / 2)
        c = r * 0.45  # bezier handle offset from the corner for a near-circular arc
        path = (
            f"m {r:.0f} 0 l {bw - r:.0f} 0 b {bw - c:.0f} 0 {bw:.0f} {c:.0f} {bw:.0f} {r:.0f} "
            f"l {bw:.0f} {bh - r:.0f} b {bw:.0f} {bh - c:.0f} {bw - c:.0f} {bh:.0f} {bw - r:.0f} {bh:.0f} "
            f"l {r:.0f} {bh:.0f} b {c:.0f} {bh:.0f} 0 {bh - c:.0f} 0 {bh - r:.0f} "
            f"l 0 {r:.0f} b 0 {c:.0f} {c:.0f} 0 {r:.0f} 0"
        )
        return f"\\pos({x0:.0f},{y0:.0f})\\p1}}{path}{{\\p0"

    def intro():
        groups = [("Title", [meta.get("title", "")], layout["title"] * k, False)]
        groups.append(("Subtitle", [meta.get("subtitle", "")], layout["subtitle"] * k, True))
        return [g for g in groups if g[1][0].strip()]

    slides = []  # (start, end, groups)
    if not verses:
        slides.append((0, min(INTRO_ALONE, duration), intro()))
    elif verses[0][0] > INTRO_MIN:
        slides.append((0, verses[0][0], intro()))
    ends = [t for t, _ in verses[1:]] + [duration]
    for (start, text), end in zip(verses, ends, strict=False):  # no verses: ends is just [duration]
        if end <= start:
            continue
        lines = [line.strip() for line in text.splitlines() if line.strip()]
        if not lines:
            slides.append((start, end, intro()))
            continue
        parts = pages(lines)
        for (a, b), page in zip(split_time(start, end, [len(p) for p in parts]), parts, strict=True):
            slides.append((a, b, [("Verse", page, verse_size, False)]))

    def joined(i, j):  # slides i and j both show something and j starts as i ends: a transition, not a gap
        return i >= 0 and j < len(slides) and slides[i][2] and slides[j][2] and slides[i][1] == slides[j][0]

    events = []
    for i, (start, end, groups) in enumerate(slides):
        if not groups:
            continue
        fade = min(FADE, (end - start) / 3)
        after, before = joined(i - 1, i), joined(i, i + 1)
        # text: the old page fades out in the half-fade before the boundary, the new one in after it
        fad = f"\\fad({round(fade * (500 if after else 1000))},{round(fade * (500 if before else 1000))})"
        rows, box = block(groups)
        if style == "band":  # back-to-back pages: one steady band, resized at the cut while the text is out
            times = f"{timestamp(start)},{timestamp(end)}"
            band_fad = f"\\fad({0 if after else round(fade * 1000)},{0 if before else round(fade * 1000)})"
            events.append(f"Dialogue: 0,{times},Band,,0,0,0,,{{{band_fad}{band(box)}}}\n")
        for name, line, fs, y in rows:
            events.append(f"Dialogue: 1,{timestamp(start)},{timestamp(end)},{name},,0,0,0,,")
            events.append(f"{{{fad}\\fs{fs}\\pos({w / 2:.0f},{y:.0f})}}{escape(line)}\n")

    look = LOOKS[style]
    styles = [
        STYLE.format(
            name,
            family(),
            round(fs),
            "&H00FFFFFF",
            look["outline_colour"],
            look["shadow_colour"],
            italic,
            look["outline"] * k,
            look["shadow"] * k,
            5,
        )
        for name, fs, italic in [
            ("Verse", verse_size, 0),
            ("Title", layout["title"] * k, 0),
            ("Subtitle", layout["subtitle"] * k, -1),
        ]
    ]
    styles.append(STYLE.format("Band", family(), 20, BAND, "&HFF000000", "&HFF000000", 0, 0, 0, 7))
    path.write_text(HEADER.format(w=w, h=h) + "".join(styles) + EVENTS + "".join(events), encoding="utf-8")
