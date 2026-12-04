"""Write the slides.txt verses as an ASS subtitle file, burnt into the video by video.py.

Each verse is shown in pages of at most MAX_LINES lines; every line is its own event, so the line spacing is ours.
"""

from functools import cache
from math import ceil
from pathlib import Path
from typing import Literal

from PIL import ImageFont

from hymn import SIZE
from themes import DEFAULT, LABEL, LINE_HEIGHT, SUBTITLE, THEMES, TITLE, TRACKING, VIDEO_COLORS, ass_scale, font_path
from themes import labels as slide_labels
from themes import pages as theme_pages

Style = Literal["band", "shadow"]

INTRO_ALONE = 8.0  # organ piece with no verses: show the title card this long
INTRO_MIN = 1.0  # first verse later than this: show the title card until it starts
FADE = 0.5  # seconds; between slides the text fades out then in, finishing at the marker
MAX_LINES = 4  # a longer verse is split into balanced pages (8 -> 4+4, 5 -> 3+2, 10 -> 4+3+3)
SHRINK = 0.75  # shrink a page to fit down to this fraction of its size; wrap lines that are still too wide
# lyrics size at 1080p (short side) in theme lyrics sizes (sizes are em, px; title and subtitle as themes.py), vertical
# centre of the text block (fraction of height), side margin (fraction of width), the height the text may fill and
# where the corner label goes (\\an alignment, x, y as fractions of the frame). Portrait keeps clear of the
# Shorts/Reels UI (top ~12%, bottom ~20%, buttons bottom right), so its label is top left.
LANDSCAPE = {"scale": 1.4, "y": 0.5, "margin": 0.06, "height": 0.84, "label": (3, 1 - 72 / 1920, 1 - 60 / 1080)}
PORTRAIT = {"scale": 1.1, "y": 0.44, "margin": 0.075, "height": 0.6, "label": (7, 0.075, 0.13)}
# per style at 1080p: outline and shadow (px), their colours (&HAABBGGRR, AA = transparency)
LOOKS = {
    "band": {"outline": 0, "shadow": 0, "outline_colour": "&HFF000000", "shadow_colour": "&HFF000000"},
    "shadow": {"outline": 1.5, "shadow": 3.0, "outline_colour": "&H50000000", "shadow_colour": "&H50000000"},
}
BAND = "&H70000000"  # ~56% black box behind the text block in the "band" style
BAND_PAD = (0.5, 0.32)  # horizontal / vertical padding around the text block, in verse font sizes
BAND_RADIUS = 0.22  # corner radius, in verse font sizes
TITLE_GAP = 0.2  # extra space between title and subtitle, in title font sizes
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
STYLE = "Style: {},{},{:g},{},&H00FFFFFF,{},{},0,{},0,0,100,100,{:g},0,1,{:g},{:g},{},0,0,0,1\n"
EVENTS = "\n[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"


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


def ass_colour(hex_colour):
    """'#RRGGBB' -> ASS '&H00BBGGRR' (opaque)."""
    r, g, b = hex_colour[1:3], hex_colour[3:5], hex_colour[5:7]
    return f"&H00{b}{g}{r}".upper()


@cache
def _font(path, size):
    return ImageFont.truetype(path, size)


def measure(line, size, path=None):
    """Width of line in px at font size (em) size, in the font file path (default: the default theme's Regular)."""
    return _font(path or font_path(THEMES[DEFAULT]), size).getlength(line)


def wrap(line, size, width, path=None):
    """line as one or more lines that fit width at size, broken between words as evenly as possible."""
    words = line.split()
    if len(words) < 2 or measure(line, size, path) <= width:
        return [line]
    halves = [(" ".join(words[:i]), " ".join(words[i:])) for i in range(1, len(words))]
    a, b = min(halves, key=lambda ab: max(measure(s, size, path) for s in ab))
    return wrap(a, size, width, path) + wrap(b, size, width, path)


def fit(lines, size, width, height, path=None):
    """(font size <= size, lines) that fit width x height, shrinking down to SHRINK, then wrapping long lines."""
    floor = size * SHRINK
    lines = [part for line in lines for part in wrap(line, floor, width, path)]
    while size > floor and (
        max(measure(line, size, path) for line in lines) > width or len(lines) * size * LINE_HEIGHT > height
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
    theme: str = DEFAULT,
    labels: list[tuple[str | None, bool]] | None = None,
) -> None:
    """Subtitles for the audio timeline in a size[0] x size[1] frame: the title card, then each verse until the next.

    The theme gives the font (fonts/, ffmpeg's ass filter needs fontsdir=themes.FONTS) and the size ratios; the
    colours are always VIDEO_COLORS (light on dark). labels: themes.labels() per verse (detected when omitted);
    a refrain is accent italic, and joins the verse before it on one page if that page has at most MAX_LINES lines.
    style "band": text on a translucent dark box; "shadow": text with a thin dark outline and drop shadow.
    """
    if style not in LOOKS:
        raise ValueError(f"style must be one of {', '.join(LOOKS)}, not {style!r}")
    look, colours, theme = LOOKS[style], VIDEO_COLORS, THEMES[theme]
    w, h = size
    layout = PORTRAIT if h > w else LANDSCAPE
    k = min(w, h) / 1080
    margin = round(w * layout["margin"])
    width, height = w - 2 * margin, h * layout["height"]
    verse_size = theme.size * layout["scale"] * k
    regular, italic = font_path(theme), font_path(theme, True)
    # name: (size, italic, colour)
    kinds = {
        "Verse": (verse_size, False, colours.lyrics),
        "Refrain": (verse_size, True, colours.accent),
        "Title": (verse_size * TITLE, False, colours.accent),
        "Subtitle": (verse_size * SUBTITLE, True, colours.lyrics),
        "Label": (LABEL * k, False, colours.label),
    }

    def font_of(name):
        return italic if kinds[name][1] else regular

    def block(groups, gap):
        """[(style, lines)] -> [(style, line, size, y)] centred around the layout's y, and its bbox.

        Lines are LINE_HEIGHT sizes apart; consecutive groups gap of the previous group's lines further. A verse +
        refrain page shares one size."""
        fitted = [(name, *fit(lines, kinds[name][0], width, height, font_of(name))) for name, lines in groups]
        if [name for name, *_ in fitted] == ["Verse", "Refrain"]:
            common = min(fs for _, fs, _ in fitted)
            fitted = [(name, common, lines) for name, _, lines in fitted]
        rows, y, pitch = [], 0.0, 0.0
        for i, (name, fs, lines) in enumerate(fitted):
            if i:
                y += pitch / 2 + gap * pitch + fs * LINE_HEIGHT / 2  # from the previous group's last line
            pitch = fs * LINE_HEIGHT
            for j, line in enumerate(lines):
                rows.append((name, line, fs, y + j * pitch))
            y += (len(lines) - 1) * pitch
        top = min(y - fs * ass_scale(font_of(name)) / 2 for name, _, fs, y in rows)
        bottom = max(y + fs * ass_scale(font_of(name)) / 2 for name, _, fs, y in rows)
        shift = h * layout["y"] - (top + bottom) / 2
        half = max(measure(line, fs, font_of(name)) for name, line, fs, _ in rows) / 2
        rows = [(name, line, fs, y + shift) for name, line, fs, y in rows]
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
        groups = [("Title", [meta.get("title", "")]), ("Subtitle", [meta.get("subtitle", "")])]
        return [g for g in groups if g[1][0].strip()], TITLE_GAP, None

    def fits(verse, refrain):
        return len(verse) + len(refrain) <= MAX_LINES

    slides = []  # (start, end, (groups, gap, label))
    if not verses:
        slides.append((0, min(INTRO_ALONE, duration), intro()))
    elif verses[0][0] > INTRO_MIN:
        slides.append((0, verses[0][0], intro()))
    for page in theme_pages(verses, labels or slide_labels(verses), duration, fits):
        if page.end <= page.start:
            continue
        if not (page.verse or page.refrain):
            slides.append((page.start, page.end, intro()))
        elif page.verse and page.refrain:  # the refrain one line below the verse
            slides.append((page.start, page.end, ([("Verse", page.verse), ("Refrain", page.refrain)], 1, page.label)))
        else:
            name, lines = ("Verse", page.verse) if page.verse else ("Refrain", page.refrain)
            parts = pages(lines)
            for (a, b), part in zip(split_time(page.start, page.end, [len(p) for p in parts]), parts, strict=True):
                slides.append((a, b, ([(name, part)], 0, page.label)))

    def joined(i, j):  # slides i and j both show something and j starts as i ends: a transition, not a gap
        return i >= 0 and j < len(slides) and slides[i][2][0] and slides[j][2][0] and slides[i][1] == slides[j][0]

    # Every transition completes at its marker. At a joined boundary the old page fades out and the new one in
    # back to back, half a fade each, cutting over (and resizing the band) half a fade before the marker; a page
    # after a gap fades in over the whole fade before it. A page ending at a gap fades out up to its end.
    fades = [min(FADE, (end - start) / 3) for start, end, _ in slides]
    shown = []  # per slide: (start, end, fade in, fade out) in s, as displayed
    for i, (start, end, _) in enumerate(slides):
        fade_in = fade_out = fades[i]
        if joined(i - 1, i):
            fade_in = min(fades[i - 1], fades[i]) / 2
            start -= fade_in
        else:
            lead = min(fades[i], start - (slides[i - 1][1] if i and slides[i - 1][2][0] else 0.0))
            if lead > 0:
                start, fade_in = start - lead, lead
        if joined(i, i + 1):
            fade_out = min(fades[i], fades[i + 1]) / 2
            end -= fade_out
        shown.append((start, end, fade_in, fade_out))

    def fad(i, steady=False):
        """\\fad for slide i; steady (the band): 0 at a joined boundary, it stays."""
        *_, fade_in, fade_out = shown[i]
        into = 0 if steady and joined(i - 1, i) else fade_in
        out = 0 if steady and joined(i, i + 1) else fade_out
        return f"\\fad({round(into * 1000)},{round(out * 1000)})"

    events, label_events = [], []
    for i, (start, end, (groups, gap, label)) in enumerate(slides):
        if not groups:
            continue
        times = f"{timestamp(shown[i][0])},{timestamp(shown[i][1])}"
        rows, box = block(groups, gap)
        if style == "band":  # back-to-back pages: one steady band, resized at the cut while the text is out
            events.append(f"Dialogue: 0,{times},Band,,0,0,0,,{{{fad(i, steady=True)}{band(box)}}}\n")
        for name, line, fs, y in rows:
            fs_ass = fs * ass_scale(font_of(name))
            events.append(f"Dialogue: 1,{times},{name},,0,0,0,,")
            events.append(f"{{{fad(i)}\\fs{fs_ass:.2f}\\pos({w / 2:.0f},{y:.0f})}}{escape(line)}\n")
        if label:  # pages of one verse share one steady label
            if label_events and label_events[-1][2] == label and label_events[-1][1] == start:
                label_events[-1] = (label_events[-1][0], end, label, label_events[-1][3], i)
            else:
                label_events.append((start, end, label, i, i))
    an, lx, ly = layout["label"]
    for _, _, label, first, last in label_events:
        start, into, end, out = shown[first][0], shown[first][2], shown[last][1], shown[last][3]
        events.append(f"Dialogue: 1,{timestamp(start)},{timestamp(end)},Label,,0,0,0,,")
        events.append(f"{{\\fad({round(into * 1000)},{round(out * 1000)})\\an{an}\\pos({w * lx:.0f},{h * ly:.0f})}}")
        events.append(f"{escape(label.upper())}\n")

    styles = [
        STYLE.format(
            name,
            theme.family,
            round(fs * ass_scale(regular if not slant else italic), 2),
            ass_colour(colour),
            look["outline_colour"],
            look["shadow_colour"],
            -1 if slant else 0,
            TRACKING * fs if name == "Label" else 0,
            look["outline"] * k,
            look["shadow"] * k,
            5,
        )
        for name, (fs, slant, colour) in kinds.items()
    ]
    styles.append(STYLE.format("Band", theme.family, 20, BAND, "&HFF000000", "&HFF000000", 0, 0, 0, 0, 7))
    path.write_text(HEADER.format(w=w, h=h) + "".join(styles) + EVENTS + "".join(events), encoding="utf-8")
