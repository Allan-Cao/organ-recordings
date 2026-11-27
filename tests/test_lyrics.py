import re

import pytest

from lyrics import FADE, LANDSCAPE, MAX_LINES, PORTRAIT, escape, fit, measure, pages, split_time, timestamp, write_ass

META = {"title": "Hark! The Herald Angels Sing", "subtitle": "Mendelssohn"}
EVENT = re.compile(r"^Dialogue: (\d),([\d:.]+),([\d:.]+),(\w+),,0,0,0,,\{([^}]*)\}(.*)$", flags=re.M)


def write(tmp_path, verses, duration=100.0, size=(1920, 1080), **kwargs):
    write_ass(tmp_path / "x.ass", META, verses, duration, size, **kwargs)
    return (tmp_path / "x.ass").read_text(encoding="utf-8")


def events(tmp_path, verses, duration=100.0, size=(1920, 1080), **kwargs):
    """Text events as (start, end, style, text)."""
    text = write(tmp_path, verses, duration, size, **kwargs)
    return [(a, b, style, body) for layer, a, b, style, _, body in EVENT.findall(text) if layer == "1"]


def tag(text, name):
    return [float(x) for x in re.findall(rf"\\{name}([\d.]+)", text)]


def test_timestamp():
    assert timestamp(0) == "0:00:00.00"
    assert timestamp(83.456) == "0:01:23.46"
    assert timestamp(3725.5) == "1:02:05.50"


def test_escape():
    assert escape("a {b} c\\N d") == "a \\{b\\} c\\\u2060N d"
    assert escape("Line one \nline two") == "Line one\\Nline two"


def test_escaped_in_events(tmp_path):
    (ev,) = events(tmp_path, [(0.0, "Höh {sei} Ehr\\N")])
    assert ev[3] == "Höh \\{sei\\} Ehr\\\u2060N"


@pytest.mark.parametrize(
    ("n", "sizes"),
    [(1, [1]), (4, [4]), (5, [3, 2]), (6, [3, 3]), (7, [4, 3]), (8, [4, 4]), (9, [3, 3, 3]), (10, [4, 3, 3])],
)
def test_pages(n, sizes):
    lines = [str(i) for i in range(n)]
    split = pages(lines)
    assert [len(p) for p in split] == sizes and sum(split, []) == lines
    assert all(len(p) <= MAX_LINES for p in split)


def test_split_time():
    assert split_time(10.0, 20.0, [4, 3, 3]) == [(10.0, 14.0), (14.0, 17.0), (17.0, 20.0)]


def test_verses_run_until_the_next(tmp_path):
    evs = events(tmp_path, [(0.0, "One\nTwo"), (30.0, "Höh sei Ehr"), (60.0, "")])
    assert [e[:3] for e in evs] == [
        ("0:00:00.00", "0:00:30.00", "Verse"),
        ("0:00:00.00", "0:00:30.00", "Verse"),
        ("0:00:30.00", "0:01:00.00", "Verse"),
        ("0:01:00.00", "0:01:40.00", "Title"),  # empty verse = intro card again
        ("0:01:00.00", "0:01:40.00", "Subtitle"),
    ]
    assert [e[3] for e in evs[:3]] == ["One", "Two", "Höh sei Ehr"]


def test_long_verse_is_paged_by_lines(tmp_path):
    verse = "\n".join(f"Line {i}" for i in range(10))
    evs = events(tmp_path, [(10.0, verse), (60.0, "Next")])
    pages_ = {}
    for start, end, _, text in evs[2:-1]:  # skip the title card and the next verse
        pages_.setdefault((start, end), []).append(text)
    assert list(pages_.values()) == [[f"Line {i}" for i in r] for r in (range(4), range(4, 7), range(7, 10))]
    assert list(pages_) == [("0:00:10.00", "0:00:30.00"), ("0:00:30.00", "0:00:45.00"), ("0:00:45.00", "0:01:00.00")]


def test_lines_are_spaced_and_centred(tmp_path):
    text = write(tmp_path, [(0.0, "A\nB\nC\nD")], style="shadow")
    ys = [y for _, y in re.findall(r"\\pos\((\d+),(\d+)\)", text)]
    gaps = {int(b) - int(a) for a, b in zip(ys, ys[1:], strict=False)}
    assert len(ys) == 4 and max(gaps) - min(gaps) <= 1 and min(gaps) > LANDSCAPE["verse"]
    assert abs((int(ys[0]) + int(ys[-1])) / 2 - 540) <= 1


def test_intro_before_late_first_verse(tmp_path):
    evs = events(tmp_path, [(12.0, "Verse")])
    assert [e[:3] for e in evs] == [
        ("0:00:00.00", "0:00:12.00", "Title"),
        ("0:00:00.00", "0:00:12.00", "Subtitle"),
        ("0:00:12.00", "0:01:40.00", "Verse"),
    ]
    assert evs[0][3] == META["title"]


def test_no_verses_shows_intro_briefly(tmp_path):
    evs = events(tmp_path, [])
    assert {e[:2] for e in evs} == {("0:00:00.00", "0:00:08.00")}
    assert f"\\fad({FADE * 1000:.0f},{FADE * 1000:.0f})" in write(tmp_path, [])


def test_fades_meet_at_the_marker(tmp_path):
    text = write(tmp_path, [(0.0, "One"), (30.0, "Two")], style="shadow")
    half = f"{FADE * 500:.0f}"
    full = f"{FADE * 1000:.0f}"
    assert re.findall(r"\\fad\((\d+),(\d+)\)", text) == [(full, half), (half, full)]


def test_sizes(tmp_path):
    text = write(tmp_path, [(0.0, "Short line")])
    assert 100 <= tag(text, "fs")[0] <= 110
    text = write(tmp_path, [(0.0, "Short line")], size=(3840, 2160))
    assert tag(text, "fs") == [2 * LANDSCAPE["verse"]] and "\\pos(1920,1080)" in text
    text = write(tmp_path, [(0.0, "Short line")], size=(1080, 1920))
    assert tag(text, "fs") == [PORTRAIT["verse"]]


def test_shrinks_or_wraps_long_lines(tmp_path):
    long = "Ein Wohlgefallen Gott an uns hat, nun ist groß Fried ohn Unterlaß"
    size, lines = fit([long], 104, 1700, 900)
    assert lines == ["Ein Wohlgefallen Gott an uns hat,", "nun ist groß Fried ohn Unterlaß"]
    assert size == 104
    size, lines = fit(["Allein Gott in der Höh sei Ehr"], 104, 1100, 900)
    assert len(lines) == 1 and 78 <= size < 104 and measure(lines[0], size) <= 1100


def test_portrait_clear_of_shorts_ui(tmp_path):
    verse = (
        "Hark! the herald angels sing,\n'Glory to the new-born King;\nPeace on earth, and mercy mild,\nGod and sinners"
    )
    text = write(tmp_path, [(0.0, verse)], size=(1080, 1920), style="band")
    assert "PlayResX: 1080\nPlayResY: 1920" in text
    for layer, *_, tags, _ in EVENT.findall(text):
        if layer == "1":
            (fs,), (x, y) = tag(tags, "fs"), re.search(r"\\pos\((\d+),(\d+)\)", tags).groups()
            assert fs >= 0.75 * PORTRAIT["verse"]
            assert x == "540" and int(y) - fs / 2 > 1920 * 0.12 and int(y) + fs / 2 < 1920 * 0.8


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
        ("0:00:00.00", "0:00:30.00"),
        ("0:00:30.00", "0:01:00.00"),
        ("0:01:00.00", "0:01:40.00"),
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
