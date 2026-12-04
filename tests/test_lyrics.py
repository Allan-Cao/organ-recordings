import re

import pytest

from lyrics import (
    FADE,
    LANDSCAPE,
    MAX_LINES,
    PORTRAIT,
    ass_colour,
    ass_escape,
    fit,
    measure,
    split_lines,
    split_time,
    timestamp,
    write_ass,
)
from themes import LINE_HEIGHT, THEMES, VIDEO_COLORS, ass_scale, font_path

META = {"title": "Hark! The Herald Angels Sing", "subtitle": "Mendelssohn"}
EVENT = re.compile(r"^Dialogue: (\d),([\d:.]+),([\d:.]+),(\w+),,0,0,0,,\{([^}]*)\}(.*)$", flags=re.M)


def write(tmp_path, verses, duration=100.0, size=(1920, 1080), **kwargs):
    write_ass(tmp_path / "x.ass", META, verses, duration, size, **kwargs)
    return (tmp_path / "x.ass").read_text(encoding="utf-8")


def events(tmp_path, verses, duration=100.0, size=(1920, 1080), **kwargs):
    """Text events as (start, end, style, text)."""
    text = write(tmp_path, verses, duration, size, **kwargs)
    return [
        (a, b, style, body) for layer, a, b, style, _, body in EVENT.findall(text) if style not in ("Band", "Label")
    ]


def verse_em(theme="hymnal", layout=LANDSCAPE, k=1.0):
    return round(THEMES[theme].size * layout["scale"] * k)


def ass_size(em, theme="hymnal", italic=False):
    return em * ass_scale(font_path(THEMES[theme], italic))


def tagged(tmp_path, verses, **kwargs):
    """Text events as (style, override tags)."""
    text = write(tmp_path, verses, **kwargs)
    return [(style, tags) for _, _, _, style, tags, _ in EVENT.findall(text) if style not in ("Band", "Label")]


def tag(text, name):
    return [float(x) for x in re.findall(rf"\\{name}([\d.]+)", text)]


def test_timestamp():
    assert timestamp(0) == "0:00:00.00"
    assert timestamp(83.456) == "0:01:23.46"
    assert timestamp(3725.5) == "1:02:05.50"


def test_ass_escape():
    assert ass_escape("a {b} c\\N d") == "a \\{b\\} c\\\u2060N d"
    assert ass_escape("Line one \nline two") == "Line one\\Nline two"


def test_ass_escaped_in_events(tmp_path):
    (ev,) = events(tmp_path, [(0.0, "Höh {sei} Ehr\\N")])
    assert ev[3] == "Höh \\{sei\\} Ehr\\\u2060N"


@pytest.mark.parametrize(
    ("n", "sizes"),
    [(1, [1]), (4, [4]), (5, [3, 2]), (6, [3, 3]), (7, [4, 3]), (8, [4, 4]), (9, [3, 3, 3]), (10, [4, 3, 3])],
)
def test_pages(n, sizes):
    lines = [str(i) for i in range(n)]
    split = split_lines(lines)
    assert [len(p) for p in split] == sizes and sum(split, []) == lines
    assert all(len(p) <= MAX_LINES for p in split)


def test_split_time():
    assert split_time(10.0, 20.0, [4, 3, 3]) == [(10.0, 14.0), (14.0, 17.0), (17.0, 20.0)]


def test_verses_run_until_the_next(tmp_path):
    evs = events(tmp_path, [(0.0, "One\nTwo"), (30.0, "Höh sei Ehr"), (60.0, "")])
    assert [e[:3] for e in evs] == [
        ("0:00:00.00", "0:00:29.75", "Verse"),  # changes complete at the markers: cut half a fade before
        ("0:00:00.00", "0:00:29.75", "Verse"),
        ("0:00:29.75", "0:00:59.75", "Verse"),
        ("0:00:59.75", "0:01:40.00", "Title"),  # empty verse = intro card again
        ("0:00:59.75", "0:01:40.00", "Subtitle"),
    ]
    assert [e[3] for e in evs[:3]] == ["One", "Two", "Höh sei Ehr"]


def test_long_verse_is_paged_by_lines(tmp_path):
    verse = "\n".join(f"Line {i}" for i in range(10))
    evs = events(tmp_path, [(10.0, verse), (60.0, "Next")])
    pages_ = {}
    for start, end, _, text in evs[2:-1]:  # skip the title card and the next verse
        pages_.setdefault((start, end), []).append(text)
    assert list(pages_.values()) == [[f"Line {i}" for i in r] for r in (range(4), range(4, 7), range(7, 10))]
    assert list(pages_) == [("0:00:09.75", "0:00:29.75"), ("0:00:29.75", "0:00:44.75"), ("0:00:44.75", "0:00:59.75")]


def test_lines_are_spaced_and_centred(tmp_path):
    evs = tagged(tmp_path, [(0.0, "A\nB\nC\nD")], style="shadow")
    ys = [re.search(r"\\pos\((\d+),(\d+)\)", tags).group(2) for _, tags in evs]
    gaps = {int(b) - int(a) for a, b in zip(ys, ys[1:], strict=False)}
    assert len(ys) == 4 and max(gaps) - min(gaps) <= 1
    assert min(gaps) == pytest.approx(verse_em() * LINE_HEIGHT, abs=1)
    assert abs((int(ys[0]) + int(ys[-1])) / 2 - 540) <= 1


def test_intro_before_late_first_verse(tmp_path):
    evs = events(tmp_path, [(12.0, "Verse")])
    assert [e[:3] for e in evs] == [
        ("0:00:00.00", "0:00:11.75", "Title"),
        ("0:00:00.00", "0:00:11.75", "Subtitle"),
        ("0:00:11.75", "0:01:40.00", "Verse"),
    ]
    assert evs[0][3] == META["title"]


def test_no_verses_shows_intro_briefly(tmp_path):
    evs = events(tmp_path, [])
    assert {e[:2] for e in evs} == {("0:00:00.00", "0:00:08.00")}
    assert f"\\fad({FADE * 1000:.0f},{FADE * 1000:.0f})" in write(tmp_path, [])


def test_fades_finish_at_the_marker(tmp_path):
    evs = events(tmp_path, [(0.0, "One"), (30.0, "Two")], style="shadow")
    assert [e[:2] for e in evs] == [("0:00:00.00", "0:00:29.75"), ("0:00:29.75", "0:01:40.00")]  # cut at 29.75
    evs = tagged(tmp_path, [(0.0, "One"), (30.0, "Two")], style="shadow")
    half = f"{FADE * 500:.0f}"
    full = f"{FADE * 1000:.0f}"
    assert [re.search(r"\\fad\((\d+),(\d+)\)", tags).groups() for _, tags in evs] == [(full, half), (half, full)]


def test_page_after_a_gap_is_in_by_its_marker(tmp_path):
    evs = events(tmp_path, [(0.6, "One")], style="shadow")  # too early for the intro, too late to fade in from it
    assert evs[0][:2] == ("0:00:00.10", "0:01:40.00")
    assert "\\fad(500,500)" in write(tmp_path, [(0.6, "One")], style="shadow")
    assert "\\fad(300,500)" in write(tmp_path, [(0.3, "One")], style="shadow")  # not before 0


def test_sizes(tmp_path):
    text = write(tmp_path, [(0.0, "Short line")])
    assert tag(text, "fs") == [pytest.approx(ass_size(verse_em()), abs=0.01)]
    text = write(tmp_path, [(0.0, "Short line")], size=(3840, 2160))
    assert tag(text, "fs") == [pytest.approx(ass_size(verse_em(k=2)), abs=0.01)] and "\\pos(1920,1080)" in text
    text = write(tmp_path, [(0.0, "Short line")], size=(1080, 1920), theme="frost")
    assert tag(text, "fs") == [pytest.approx(ass_size(verse_em("frost", PORTRAIT), "frost"), abs=0.01)]


def test_shrinks_or_wraps_long_lines(tmp_path):
    long = "Ein Wohlgefallen Gott an uns hat, nun ist groß Fried ohn Unterlaß"
    size, lines = fit([long], 90, 1700, 900)
    assert lines == ["Ein Wohlgefallen Gott an uns hat,", "nun ist groß Fried ohn Unterlaß"]
    assert size == 90
    size, lines = fit(["Allein Gott in der Höh sei Ehr"], 90, 1000, 900)
    assert len(lines) == 1 and 68 <= size < 90 and measure(lines[0], size) <= 1000


def test_portrait_clear_of_shorts_ui(tmp_path):
    verse = (
        "Hark! the herald angels sing,\n'Glory to the new-born King;\nPeace on earth, and mercy mild,\nGod and sinners"
    )
    text = write(tmp_path, [(0.0, verse)], size=(1080, 1920), style="band")
    assert "PlayResX: 1080\nPlayResY: 1920" in text
    for _, tags in tagged(tmp_path, [(0.0, verse)], size=(1080, 1920)):
        (fs,), (x, y) = tag(tags, "fs"), re.search(r"\\pos\((\d+),(\d+)\)", tags).groups()
        assert fs >= 0.75 * ass_size(verse_em(layout=PORTRAIT))
        assert x == "540" and int(y) - fs / 2 > 1920 * 0.12 and int(y) + fs / 2 < 1920 * 0.8
    (label,) = [e for e in EVENT.findall(text) if e[3] == "Label"]
    x, y = (int(v) for v in re.search(r"\\an7\\pos\((\d+),(\d+)\)", label[4]).groups())
    assert x < 1080 * 0.1 and 1920 * 0.12 <= y < 1920 * 0.2  # top left, below the Shorts UI


def test_shadow_style(tmp_path):
    text = write(tmp_path, [(0.0, "Verse")], style="shadow")
    assert "\\blur" not in text and "\\p1" not in text
    verse = next(line for line in text.splitlines() if line.startswith("Style: Verse"))
    outline, shadow = (float(x) for x in verse.split(",")[16:18])
    assert 1 <= outline <= 3 and 2 <= shadow <= 4


def test_band_style(tmp_path):
    text = write(tmp_path, [(0.0, "One\nTwo"), (30.0, "Three"), (60.0, "Four")])  # band is the default
    assert "\\blur" not in text
    verse = next(line for line in text.splitlines() if line.startswith("Style: Verse"))
    assert verse.split(",")[16:18] == ["0", "0"]  # no outline, no shadow
    bands = [e for e in EVENT.findall(text) if e[3] == "Band"]
    assert [b[0] for b in bands] == ["0", "0", "0"]  # drawn under the text
    # back-to-back pages: the bands abut (no overlap, so no dip) and only fade in/out at the ends of the run
    assert [b[1:3] for b in bands] == [
        ("0:00:00.00", "0:00:29.75"),
        ("0:00:29.75", "0:00:59.75"),
        ("0:00:59.75", "0:01:40.00"),
    ]
    assert [re.search(r"\\fad\((\d+),(\d+)\)", b[4]).groups() for b in bands] == [
        ("500", "0"),
        ("0", "0"),
        ("0", "500"),
    ]
    for band in bands:
        assert "\\p1" in band[4] and band[5].startswith("m ")
    x, y = (int(v) for v in re.search(r"\\pos\((\d+),(\d+)\)\\p1", text).groups())
    assert 0 < x < 960 and 0 < y < 540
    box = next(line for line in text.splitlines() if line.startswith("Style: Band"))
    assert box.split(",")[3] == "&H70000000"


def test_unknown_style(tmp_path):
    with pytest.raises(ValueError, match="style"):
        write(tmp_path, [], style="glow")


def styles(text):
    return {line.split(",")[0][7:]: line.split(",") for line in text.splitlines() if line.startswith("Style: ")}


def labels_of(text):
    return [(a, b, body) for _, a, b, style, _, body in EVENT.findall(text) if style == "Label"]


def test_theme_font_and_video_colours(tmp_path):
    for name, theme in THEMES.items():
        found = styles(write(tmp_path, [(0.0, "One")], theme=name))
        assert {s[1] for s in found.values()} == {theme.family}
        assert found["Verse"][3] == ass_colour(VIDEO_COLORS.lyrics)  # light on dark whatever the theme
        assert found["Title"][3] == found["Refrain"][3] == ass_colour(VIDEO_COLORS.accent)
        assert found["Label"][3] == ass_colour(VIDEO_COLORS.label)
        assert (found["Refrain"][8], found["Subtitle"][8], found["Verse"][8]) == ("-1", "-1", "0")  # italic
    assert ass_colour("#D9C9A8") == "&H00A8C9D9"


REFRAIN = "Gloria, in excelsis Deo!\nGloria, in excelsis Deo!"


def test_refrain_joins_the_verse_page(tmp_path):
    verses = [
        (10.0, "Angels we have heard\nSweetly singing"),
        (30.0, REFRAIN),
        (50.0, "Shepherds, why"),
        (60.0, REFRAIN),
    ]
    text = write(tmp_path, verses, style="shadow")
    evs = [(a, b, style, body) for _, a, b, style, _, body in EVENT.findall(text) if style != "Label"]
    assert [e[2:] for e in evs if e[2] != "Title" and e[2] != "Subtitle"] == [
        ("Verse", "Angels we have heard"),
        ("Verse", "Sweetly singing"),
        ("Refrain", "Gloria, in excelsis Deo!"),
        ("Refrain", "Gloria, in excelsis Deo!"),
        ("Verse", "Shepherds, why"),
        ("Refrain", "Gloria, in excelsis Deo!"),
        ("Refrain", "Gloria, in excelsis Deo!"),
    ]
    assert {e[:2] for e in evs[2:6]} == {("0:00:09.75", "0:00:49.75")}  # one page: no change at the refrain
    ys = [int(re.search(r"\\pos\(\d+,(\d+)\)", tags).group(1)) for _, tags in tagged(tmp_path, verses)][2:6]
    pitch = verse_em() * LINE_HEIGHT
    assert ys[1] - ys[0] == pytest.approx(pitch, abs=1) and ys[2] - ys[1] == pytest.approx(2 * pitch, abs=1)
    assert labels_of(text) == [
        ("0:00:09.75", "0:00:49.75", "VERSE 1"),
        ("0:00:49.75", "0:01:40.00", "VERSE 2"),
    ]


def test_refrain_on_its_own_page_when_too_long(tmp_path):
    verses = [(10.0, "A\nB\nC"), (30.0, REFRAIN), (50.0, "D"), (60.0, REFRAIN)]  # 3 + 2 lines > MAX_LINES
    text = write(tmp_path, verses)
    assert [e[1:] for e in events(tmp_path, verses)[2:7]] == [
        ("0:00:29.75", "Verse", "A"),
        ("0:00:29.75", "Verse", "B"),
        ("0:00:29.75", "Verse", "C"),
        ("0:00:49.75", "Refrain", "Gloria, in excelsis Deo!"),
        ("0:00:49.75", "Refrain", "Gloria, in excelsis Deo!"),
    ]
    assert [b for *_, b in labels_of(text)] == ["VERSE 1", "REFRAIN", "VERSE 2"]


def test_label_stays_over_the_pages_of_a_verse(tmp_path):
    verse = "\n".join(f"Line {i}" for i in range(8))  # two pages
    text = write(tmp_path, [(10.0, verse), (50.0, "Next"), (70.0, "")])
    assert labels_of(text) == [
        ("0:00:09.75", "0:00:49.75", "VERSE 1"),
        ("0:00:49.75", "0:01:09.75", "VERSE 2"),
    ]
    first = next(e for e in EVENT.findall(text) if e[3] == "Label")
    assert "\\an3\\pos(1848,1020)" in first[4] and "\\fad(250,250)" in first[4]  # after the intro


def test_explicit_refrain_labels(tmp_path):
    verses = [(10.0, "One"), (20.0, "Chorus"), (30.0, "Two")]
    tags = [("VERSE 1", False), ("REFRAIN", True), ("VERSE 2", False)]  # "Chorus" isn't repeated: marked
    assert [style for _, _, style, _ in events(tmp_path, verses, labels=tags)[2:]] == ["Verse", "Refrain", "Verse"]
    assert [style for _, _, style, _ in events(tmp_path, verses)[2:]] == ["Verse", "Verse", "Verse"]
