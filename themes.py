"""Slide themes: colours and the vendored font family (fonts/), plus refrain detection and the corner labels."""

import struct
from collections.abc import Callable
from functools import cache
from pathlib import Path
from typing import NamedTuple

FONTS = Path(__file__).parent / "fonts"  # static Regular + Italic TTFs (OFL), also passed to libass as fontsdir
LINE_HEIGHT = 1.45  # line pitch, in font sizes (em)
TITLE = 1.7  # title size, in lyrics sizes
SUBTITLE = 0.8  # subtitle size, in lyrics sizes
LABEL = 26  # corner label size at 1080p (short side), px
TRACKING = 0.12  # extra space between the label's capitals, in label sizes


class Theme(NamedTuple):
    background: str
    lyrics: str
    accent: str  # title and refrains
    label: str  # the corner label
    family: str  # family name inside the font files (what libass matches)
    file: str  # fonts/<file>-Regular.ttf / -Italic.ttf
    size: int  # lyrics font size (em, px) at 1920x1080


THEMES = {
    "hymnal": Theme("#EEE7D8", "#1F1B16", "#9A2B22", "#6F665A", "Libre Caslon Text", "LibreCaslonText", 64),
    "night": Theme("#1E2A33", "#EEE9DF", "#D9C9A8", "#8E99A3", "IM FELL English", "IMFellEnglish", 72),
    "frost": Theme("#E7EBED", "#1B2127", "#2F4A63", "#66717B", "Crimson Pro", "CrimsonPro", 70),
}
DEFAULT = "hymnal"
VIDEO_COLORS = THEMES["night"]  # light on dark, for lyrics over (darkened) video whatever the theme


def font_path(theme: Theme, italic: bool = False) -> Path:
    return FONTS / f"{theme.file}-{'Italic' if italic else 'Regular'}.ttf"


@cache
def ass_scale(path: Path) -> float:
    """ASS font size per em for this font: libass sizes a font by its OS/2 usWinAscent + usWinDescent."""
    data = path.read_bytes()
    count = struct.unpack_from(">H", data, 4)[0]
    offsets = {data[12 + 16 * i : 16 + 16 * i]: struct.unpack_from(">I", data, 20 + 16 * i)[0] for i in range(count)}
    units_per_em = struct.unpack_from(">H", data, offsets[b"head"] + 18)[0]
    ascent, descent = struct.unpack_from(">HH", data, offsets[b"OS/2"] + 74)
    return (ascent + descent) / units_per_em


def normalise(text: str) -> str:
    return "\n".join(line.strip() for line in text.splitlines() if line.strip())


def labels(slides: list[tuple[float, str]], refrains: list[bool] | None = None) -> list[tuple[str | None, bool]]:
    """Per slide: (corner label, is refrain). refrains: the slides marked "[m:ss] refrain"; None to detect them: a
    slide whose text occurs more than once in the hymn is a refrain. The other slides with text are numbered verses;
    an empty slide (the intro again) has no label."""
    texts = [normalise(text) for _, text in slides]
    if refrains is None:
        refrains = [texts.count(t) > 1 for t in texts]
    result, verse = [], 0
    for text, refrain in zip(texts, refrains, strict=True):
        if not text:
            result.append((None, False))
        elif refrain:
            result.append(("REFRAIN", True))
        else:
            verse += 1
            result.append((f"VERSE {verse}", False))
    return result


class Page(NamedTuple):
    """What one slide shows from start to end. Both line lists empty: the intro (title card) again."""

    start: float
    end: float
    verse: list[str]  # lines in the lyrics colour
    refrain: list[str]  # lines in the accent colour, italic: below the verse, one line apart, or on their own
    label: str | None  # corner label


def pages(
    slides: list[tuple[float, str]],
    tags: list[tuple[str | None, bool]],
    duration: float,
    fits: Callable[[list[str], list[str]], bool] = lambda verse, refrain: True,
) -> list[Page]:
    """The slides (with their labels()) as pages. A refrain right after a verse joins the verse's page (keeping its
    label, so the refrain's marker changes nothing) when fits(verse, refrain) says they fit on one page."""
    result = []
    ends = [*(t for t, _ in slides[1:]), duration]
    for (start, text), end, (label, refrain) in zip(slides, ends, tags, strict=False):  # no slides: ends is [duration]
        lines = normalise(text).splitlines()
        last = result[-1] if result else None
        if refrain and last and last.verse and not last.refrain and fits(last.verse, lines):
            result[-1] = last._replace(end=end, refrain=lines)
        else:
            result.append(Page(start, end, [] if refrain else lines, lines if refrain else [], label))
    return result
