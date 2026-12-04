import argparse
import os
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

import hymn
import sync
import video
from sync import SyncResult


def write_slides(folder, header="", body="[0:08]\nHark! the herald angels sing\n"):
    folder.mkdir(exist_ok=True)
    (folder / "slides.txt").write_text(f"title: Hark\nsubtitle: Mendelssohn\ntheme: night\n{header}\n{body}")


def touch(folder, *names):
    for name in names:
        (folder / name).write_bytes(b"")


def test_parse_reads_bom_and_requires_title(tmp_path):
    (tmp_path / "slides.txt").write_bytes("\ufefftitle: Café\n\n[0:05]\nVerse".encode())
    meta, slides, _ = hymn.parse(tmp_path)
    assert meta["title"] == "Café" and slides == [(5.0, "Verse")]
    (tmp_path / "slides.txt").write_text("subtitle: S\n\n[0:05]\nVerse", encoding="utf-8")
    with pytest.raises(SystemExit, match="needs a 'title:' line"):
        hymn.parse(tmp_path)


# --- slides.txt header -------------------------------------------------------------------------------------------


def test_template_keys_are_commented_out(tmp_path):
    (tmp_path / "slides.txt").write_text(hymn.TEMPLATE.format(title="T", subtitle="S"))
    meta, slides, refrains = hymn.parse(tmp_path)
    assert meta == {"title": "T", "subtitle": "S", "theme": "hymnal"}
    assert refrains is None
    assert hymn.video_options(meta) == {
        "blur": None,
        "dim": None,
        "crop": {"landscape": None, "portrait": None},
        "offset": None,
        "drift": None,
        "style": None,
    }
    assert [t for t, _ in slides] == [0.0, 0.0]


def test_video_options(tmp_path):
    header = "blur: 20\ndim: 0.35\ncrop: 960, 540,1920,1080\ncrop_portrait: 1312,0,1216,2160\n"
    header += "offset: -2.5\ndrift: 40\nstyle: band"
    write_slides(tmp_path, header)
    meta, *_ = hymn.parse(tmp_path)
    assert hymn.video_options(meta) == {
        "blur": 20.0,
        "dim": 0.35,
        "crop": {"landscape": (960, 540, 1920, 1080), "portrait": (1312, 0, 1216, 2160)},
        "offset": -2.5,
        "drift": pytest.approx(40e-6),
        "style": "band",
    }


@pytest.mark.parametrize(
    ("meta", "message"),
    [
        ({"blur": "lots"}, "'blur: lots' should be a number of at least 0"),
        ({"blur": "-1"}, "blur"),
        ({"dim": "1.5"}, "'dim: 1.5' should be a number from 0 to 1"),
        ({"dim": "nan"}, "dim"),
        ({"crop": "1,2,3"}, "'crop: 1,2,3' should be x,y,w,h"),
        ({"crop": "0,0,0,100"}, "crop"),
        ({"crop_portrait": "-1,0,100,100"}, "crop_portrait"),
        ({"crop": "1.5,0,100,100"}, "whole pixels"),
        ({"crop": "0,0,1920,63"}, "'crop: 0,0,1920,63' is 1920x63 pixels; it needs at least 64 on each side"),
        ({"offset": "1:02"}, "'offset: 1:02' should be a number"),
        ({"drift": "20"}, "only applies together with a manual 'offset:'"),
        ({"offset": "0", "drift": "0.5%"}, "drift"),
        ({"style": "Band"}, "'style: Band' should be one of: band, shadow"),
    ],
)
def test_video_options_invalid(meta, message):
    with pytest.raises(SystemExit, match=message):
        hymn.video_options(meta)


# --- file detection ----------------------------------------------------------------------------------------------


def test_media_detection(tmp_path):
    touch(tmp_path, "rec.wav", "clip.MP4", "Hark.mkv", "preview.mkv", "photo.jpg", "slides.txt")
    assert hymn.media(tmp_path) == (tmp_path / "rec.wav", tmp_path / "clip.MP4")  # outputs (.mkv) aren't inputs
    (tmp_path / "clip.MP4").unlink()
    touch(tmp_path, "voice.m4a")
    with pytest.raises(SystemExit, match="Several audio files.*rec.wav, voice.m4a"):
        hymn.media(tmp_path)
    (tmp_path / "voice.m4a").unlink()
    assert hymn.media(tmp_path) == (tmp_path / "rec.wav", None)  # slideshow


def test_media_errors(tmp_path):
    touch(tmp_path, "a.mov", "b.m4v", "rec.flac")
    with pytest.raises(SystemExit, match="Several video files.*a.mov, b.m4v"):
        hymn.media(tmp_path)
    (tmp_path / "rec.flac").unlink()
    (tmp_path / "b.m4v").unlink()
    with pytest.raises(SystemExit, match="No audio file"):
        hymn.media(tmp_path)


def test_built_ignores_previews(tmp_path):
    touch(tmp_path, "preview.mkv", "preview (portrait).mkv")
    assert not hymn.built(tmp_path)
    touch(tmp_path, "Hark (portrait).mkv")
    assert hymn.built(tmp_path)
    (tmp_path / "Hark (portrait).mkv").unlink()
    touch(tmp_path, "preview-old.mkv")  # only the exact --preview names are previews
    assert hymn.built(tmp_path)


# --- CLI arguments -----------------------------------------------------------------------------------------------


def test_preview_arg():
    assert hymn.preview_arg("60+15") == (60.0, 15.0)
    assert hymn.preview_arg("60") == (60.0, hymn.PREVIEW_LENGTH)
    assert hymn.preview_arg("1:30+0:20") == (90.0, 20.0)
    assert hymn.preview_arg("0+2.5") == (0.0, 2.5)
    for bad in ["", "abc", "-5", "10+0", "10+", "10+x", "inf"]:
        with pytest.raises(argparse.ArgumentTypeError):
            hymn.preview_arg(bad)


def test_height():
    assert hymn.height_arg("2160") == 2160
    for bad in ["1081", "abc", "100", "-1080"]:
        with pytest.raises(argparse.ArgumentTypeError):
            hymn.height_arg(bad)
    assert hymn.frame_height("landscape", 2160) == 2160
    assert video.output_size("portrait", hymn.frame_height("portrait", 2160)) == (2160, 3840)
    assert video.output_size("portrait", hymn.frame_height("portrait", 1080)) == (1080, 1920)
    assert hymn.frame_height("portrait", None) is None


def run_main(monkeypatch, *argv):
    calls = []
    monkeypatch.setattr(hymn, "create", lambda *a: calls.append(("create", *a)))
    monkeypatch.setattr(hymn, "generate", lambda folder, **kw: calls.append(("generate", folder, kw)))
    monkeypatch.setattr(sys, "argv", ["hymn.py", *map(str, argv)])
    monkeypatch.setattr(shutil, "which", lambda name: f"/usr/bin/{name}")  # main() wants ffmpeg on the PATH
    hymn.main()
    return calls


def test_main_routing(tmp_path, monkeypatch):
    fake_features(monkeypatch, ["ass", "xfade", "gblur", "tpad"], ["libx264"])
    folder = tmp_path / "Hark"
    write_slides(folder)
    assert run_main(monkeypatch, folder, "--preview", "60+5", "--no-portrait") == [
        ("generate", folder, {"portrait": False, "height": None, "preview": (60.0, 5.0)})
    ]
    assert run_main(monkeypatch, folder, "--height", "2160")[0][2]["portrait"] is True  # both by default
    clip, rec = tmp_path / "c.mp4", tmp_path / "r.wav"
    touch(tmp_path, "c.mp4", "r.wav", "notes.txt")
    assert run_main(monkeypatch, clip, rec) == [("create", rec, clip, None, None)]  # either order
    assert run_main(monkeypatch, rec) == [("create", rec, None, None, None)]
    assert run_main(monkeypatch, rec, "--title", "Hark", "--subtitle", "") == [("create", rec, None, "Hark", "")]
    for argv in [(rec, rec), (clip,), (rec, "--preview", "5"), (rec, tmp_path / "notes.txt"), (folder, "--title", "x")]:
        with pytest.raises(SystemExit):
            run_main(monkeypatch, *argv)
    with pytest.raises(SystemExit, match="No slides.txt"):
        run_main(monkeypatch, tmp_path)
    with pytest.raises(SystemExit, match="No such folder or file: '.*Hrak'"):
        run_main(monkeypatch, tmp_path / "Hrak")  # a mistyped folder isn't taken for a recording


def test_main_lists_unbuilt_folders(tmp_path, monkeypatch, capsys):
    fake_features(monkeypatch, ["ass", "xfade", "gblur", "tpad"], ["libx264"])
    for name in ["A", "B", "C"]:
        write_slides(tmp_path / name)
    touch(tmp_path / "A", "A.mkv")
    touch(tmp_path / "B", "preview.mkv")  # a preview doesn't make it built
    monkeypatch.setattr(hymn, "HYMNS", tmp_path)
    answers = iter(["0", "3", "x", "", "2"])  # bad answers are asked again
    monkeypatch.setattr("builtins.input", lambda _: next(answers))
    assert run_main(monkeypatch)[0][1].name == "C"
    assert str(tmp_path) not in capsys.readouterr().out


@pytest.mark.ffmpeg(filters=("xfade", "tpad"), encoders=("libx264",))
def test_main_reports_unreadable_media(tmp_path, monkeypatch):
    folder = tmp_path / "Hark"
    write_slides(folder)
    (folder / "rec.wav").write_bytes(b"RIFF not really a wav")
    monkeypatch.setattr(sys, "argv", ["hymn.py", str(folder)])
    with pytest.raises(SystemExit, match=r"ffprobe could not process '.*rec\.wav'.*isn't damaged"):
        hymn.main()
    error = subprocess.CalledProcessError(1, ["ffmpeg", "-ss", "3", "-i", "v.mp4", "-i", "a.wav", "out.mkv"])
    assert "'v.mp4' / 'a.wav'" in hymn.failed(error)


@pytest.fixture(autouse=True)
def fresh_ffmpeg_features():
    yield
    hymn.ffmpeg_features.cache_clear()


def fake_features(monkeypatch, filters, encoders):
    listing = {
        "-filters": "Filters:\n T.. = Timeline support\n ... " + "\n ... ".join(f"{f} V->V  x" for f in filters),
        "-encoders": "Encoders:\n V....D " + "\n V....D ".join(f"{e}  x" for e in encoders),
    }
    monkeypatch.setattr(subprocess, "check_output", lambda cmd, **kw: listing[cmd[-1]])
    hymn.ffmpeg_features.cache_clear()


def test_require_ffmpeg(monkeypatch):
    fake_features(monkeypatch, ["ass", "xfade", "gblur"], ["libx264", "aac"])
    hymn.require_ffmpeg(filters=("ass", "xfade"), encoders=("libx264",))
    with pytest.raises(SystemExit, match="lacks the 'tpad' filter, the 'libx265' encoder. Install"):
        hymn.require_ffmpeg(filters=("ass", "tpad"), encoders=("libx265", "aac"))
    hymn.ffmpeg_features.cache_clear()


def test_main_exits_when_ffmpeg_lacks_features(tmp_path, monkeypatch):
    write_slides(tmp_path / "Hark")
    fake_features(monkeypatch, ["gblur", "tpad"], ["aac"])
    with pytest.raises(SystemExit, match="lacks the 'xfade' filter, the 'libx264' encoder"):
        run_main(monkeypatch, tmp_path / "Hark")
    hymn.ffmpeg_features.cache_clear()


def test_hdr_needs_zscale_and_tonemap(fake_ffmpeg, monkeypatch):
    folder, _ = fake_ffmpeg
    fake_features(monkeypatch, ["ass", "gblur"], [])
    monkeypatch.setattr(hymn, "probe_color", lambda p: {"color_transfer": "arib-std-b67", "pix_fmt": "yuv420p10le"})
    with pytest.raises(SystemExit, match="lacks the 'zscale' filter, the 'tonemap' filter"):
        hymn.generate(folder)
    hymn.ffmpeg_features.cache_clear()


@pytest.mark.ffmpeg
def test_probe_duration_prefers_the_stream(tmp_path):
    clip = tmp_path / "c.mp4"
    lavfi = ["-f", "lavfi", "-i", "testsrc=s=64x64:d=1", "-f", "lavfi", "-i", "sine=d=3"]
    subprocess.run(["ffmpeg", "-v", "error", *lavfi, str(clip)], check=True)
    assert hymn.probe_duration(clip, "v:0") == pytest.approx(1.0, abs=0.05)  # the container lasts 3 s
    assert hymn.probe_duration(clip) == pytest.approx(3.0, abs=0.05)


# --- create ------------------------------------------------------------------------------------------------------


def test_create_links_video(tmp_path, monkeypatch):
    monkeypatch.setattr(hymn, "HYMNS", tmp_path / "hymns")
    (tmp_path / "rec.wav").write_bytes(b"RIFF")
    (tmp_path / "clip.mp4").write_bytes(b"video")
    answers = iter(["Hark! The Herald", "Mendelssohn"])
    monkeypatch.setattr("builtins.input", lambda _: next(answers))
    hymn.create(tmp_path / "rec.wav", tmp_path / "clip.mp4")
    folder = tmp_path / "hymns" / "Hark! The Herald"
    assert (tmp_path / "clip.mp4").exists() and (tmp_path / "rec.wav").exists()  # nothing moved
    assert os.path.samefile(folder / "clip.mp4", tmp_path / "clip.mp4")  # hardlinked, not copied
    assert (folder / "rec.wav").read_bytes() == b"RIFF"
    text = (folder / "slides.txt").read_text()
    assert "# crop_portrait: " in text and "\ntheme: hymnal\n" in text and "color" not in text


@pytest.mark.parametrize(
    ("title", "message"),
    [
        ("", "can't be empty"),
        ("Hark", "Hark/' already exists"),
        (".hidden", "can't start with '.'"),
        ("A\nB", "control characters"),
    ],
)
def test_create_bad_title(tmp_path, monkeypatch, title, message):
    monkeypatch.setattr(hymn, "HYMNS", tmp_path / "hymns")
    (tmp_path / "rec.wav").write_bytes(b"RIFF")
    (tmp_path / "hymns" / "Hark").mkdir(parents=True)
    monkeypatch.setattr("builtins.input", lambda _: title)
    with pytest.raises(SystemExit, match=message):
        hymn.create(tmp_path / "rec.wav")


def test_create_rejects_control_characters_in_subtitle(tmp_path, monkeypatch):
    monkeypatch.setattr(hymn, "HYMNS", tmp_path / "hymns")
    (tmp_path / "rec.wav").write_bytes(b"RIFF")
    with pytest.raises(SystemExit, match="control characters"):
        hymn.create(tmp_path / "rec.wav", title="Hark", subtitle="a\nb")
    assert not (tmp_path / "hymns" / "Hark").exists()


def test_ffmpeg_features_failure_exits(monkeypatch):
    def boom(cmd, **kw):
        raise subprocess.CalledProcessError(1, cmd)

    monkeypatch.setattr(subprocess, "check_output", boom)
    hymn.ffmpeg_features.cache_clear()
    with pytest.raises(SystemExit, match="ffmpeg -filters failed"):
        hymn.ffmpeg_features()


def test_create_preview_hint_is_shell_quoted(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(hymn, "HYMNS", tmp_path / "hymns")
    (tmp_path / "rec.wav").write_bytes(b"RIFF")
    (tmp_path / "clip.mp4").write_bytes(b"video")
    answers = iter(["Jesu, Joy of Man's Desiring", "Bach"])
    monkeypatch.setattr("builtins.input", lambda _: next(answers))
    hymn.create(tmp_path / "rec.wav", tmp_path / "clip.mp4")
    hint = capsys.readouterr().out.splitlines()[-1]
    command = hint.split(": ", 1)[1]
    assert Path(shlex.split(command)[3]) == tmp_path / "hymns" / "Jesu, Joy of Man's Desiring"


def test_create_title_and_subtitle_given(tmp_path, monkeypatch):
    monkeypatch.setattr(hymn, "HYMNS", tmp_path / "hymns")
    (tmp_path / "rec.wav").write_bytes(b"RIFF")
    monkeypatch.setattr("builtins.input", lambda p: pytest.fail(f"asked: {p}"))
    hymn.create(tmp_path / "rec.wav", title="Hark", subtitle="")  # an empty subtitle is an answer
    assert "title: Hark\nsubtitle: \n" in (tmp_path / "hymns" / "Hark" / "slides.txt").read_text()
    monkeypatch.setattr("builtins.input", lambda _: "Bach")  # only the missing one is asked
    hymn.create(tmp_path / "rec.wav", title="Jesu")
    assert "title: Jesu\nsubtitle: Bach\n" in (tmp_path / "hymns" / "Jesu" / "slides.txt").read_text()


def test_create_copies_when_linking_fails(tmp_path, monkeypatch):
    monkeypatch.setattr(hymn, "HYMNS", tmp_path / "hymns")
    (tmp_path / "rec.wav").write_bytes(b"RIFF")
    (tmp_path / "clip.mov").write_bytes(b"video")
    answers = iter(["Hark", ""])
    monkeypatch.setattr("builtins.input", lambda _: next(answers))

    def fail(*_):
        raise OSError("cross-device link")

    monkeypatch.setattr(os, "link", fail)
    hymn.create(tmp_path / "rec.wav", tmp_path / "clip.mov")
    assert (tmp_path / "hymns" / "Hark" / "clip.mov").read_bytes() == b"video"
    assert not os.path.samefile(tmp_path / "hymns" / "Hark" / "clip.mov", tmp_path / "clip.mov")


# --- the video build (ffmpeg mocked) -----------------------------------------------------------------------------


def test_coverage_guard():
    assert hymn.coverage(0, 100, 5.0, 0.0, 200) == (0, 100)
    assert hymn.coverage(0, 100, -10.0, 0.0, 50) == (10, 60)  # recorder started 10 s before the video
    assert hymn.coverage(0, 100, 0.0, 0.01, 50) == pytest.approx((0, 50 / 1.01))
    with pytest.raises(SystemExit, match="only 50.0s long: there is no picture"):
        hymn.coverage(60, 75, 0.0, 0.0, 50)  # section after the end of the video
    with pytest.raises(SystemExit, match="no picture"):
        hymn.coverage(0, 15, -20.0, 0.0, 300)  # section before the video starts


@pytest.fixture
def fake_ffmpeg(tmp_path, monkeypatch):
    """A hymn folder with a video, and the probes / sync / render mocked; returns (folder, render calls)."""
    folder = tmp_path / "Hark"
    write_slides(folder)
    touch(folder, "rec.wav", "clip.mp4")
    lengths = {".wav": 167.0, ".mp4": 166.8}
    monkeypatch.setattr(hymn, "probe_duration", lambda p, stream="a:0": lengths[p.suffix])
    monkeypatch.setattr(hymn, "probe_size", lambda p: (720, 1280))
    monkeypatch.setattr(hymn, "probe_color", lambda p: {"color_transfer": "bt709", "pix_fmt": "yuv420p"})
    monkeypatch.setattr(sync, "find_sync", lambda v, a: SyncResult(0.31, 0.0, 0.62))
    renders = []
    monkeypatch.setattr(hymn, "render", lambda *a, **kw: renders.append((a, kw)))
    return folder, renders


def test_build_both_orientations(fake_ffmpeg, capsys):
    folder, renders = fake_ffmpeg
    hymn.generate(folder)
    assert "offset +0.310s, drift +0.0 ppm, confidence 0.62" in capsys.readouterr().out
    assert [a[3].name for a, _ in renders] == ["Hark.mkv", "Hark (portrait).mkv"]
    (args, kw), (_, portrait) = renders
    assert args[4:] == (0.31, 0.0, 167.0)  # offset, drift, full audio duration
    assert kw["start"] == 0.0 and kw["length"] is None
    assert kw["blur"] == video.BLUR and kw["dim"] == video.DIM and kw["crop"] is None
    assert (kw["orientation"], kw["height"], portrait["height"]) == ("landscape", 1080, 1920)
    assert "PlayResX: 1080\nPlayResY: 1920" in (folder / "subtitles" / "portrait.ass").read_text()
    assert (folder / "youtube.txt").read_text().startswith("Hark - Organ Accompaniment")


def test_build_options(fake_ffmpeg, monkeypatch):
    folder, renders = fake_ffmpeg
    write_slides(folder, "blur: 0\ndim: 0\noffset: -1.5\ndrift: 20\ncrop: 0,0,720,405")
    monkeypatch.setattr(sync, "find_sync", lambda v, a: pytest.fail("manual offset must skip auto-sync"))
    hymn.generate(folder, portrait=False, height=2160)
    ((args, kw),) = renders
    assert args[4] == -1.5 and args[5] == pytest.approx(2e-5)
    assert (kw["blur"], kw["dim"], kw["crop"], kw["height"]) == (0.0, 0.0, (0, 0, 720, 405), 2160)


def test_bad_crop_for_video(fake_ffmpeg):
    folder, renders = fake_ffmpeg
    write_slides(folder, "crop_portrait: 0,0,720,2000")
    with pytest.raises(SystemExit, match="crop_portrait.*outside the 720x1280 video"):
        hymn.generate(folder)


def test_preview(fake_ffmpeg):
    folder, renders = fake_ffmpeg
    hymn.generate(folder, preview=(60.0, 15.0))
    assert [a[3].name for a, _ in renders] == ["preview.mkv", "preview (portrait).mkv"]
    assert renders[0][1]["start"] == 60.0 and renders[0][1]["length"] == 15.0
    assert not (folder / "youtube.txt").exists()
    with pytest.raises(SystemExit, match="after the end of the recording"):
        hymn.generate(folder, preview=(170.0, 15.0))


def test_preview_outside_video(fake_ffmpeg):
    folder, renders = fake_ffmpeg
    write_slides(folder, "offset: -100")  # the video starts 100 s into the recording and is 166.8 s long
    with pytest.raises(SystemExit, match="no picture to show"):
        hymn.generate(folder, preview=(30.0, 15.0))
    assert renders == []
    hymn.generate(folder, preview=(95.0, 15.0))  # partly covered: fine, the first frame is held
    assert len(renders) == 2


def test_low_confidence_aborts(fake_ffmpeg, monkeypatch):
    folder, renders = fake_ffmpeg
    monkeypatch.setattr(sync, "find_sync", lambda v, a: SyncResult(3.0, 0.0, 0.1))
    with pytest.raises(SystemExit, match="Auto-sync failed.*'offset: <seconds>'"):
        hymn.generate(folder)
    assert renders == []


def test_video_without_sound_asks_for_manual_offset(fake_ffmpeg, monkeypatch):
    folder, renders = fake_ffmpeg

    def no_audio_stream(v, a):
        raise subprocess.CalledProcessError(234, ["ffmpeg"])  # what sync.load_mono raises for a silent clip

    monkeypatch.setattr(sync, "find_sync", no_audio_stream)
    with pytest.raises(SystemExit, match="could not read the sound of 'clip.mp4'.*'offset: <seconds>'"):
        hymn.generate(folder)
    assert renders == []


def test_preview_needs_video(fake_ffmpeg):
    folder, _ = fake_ffmpeg
    (folder / "clip.mp4").unlink()
    with pytest.raises(SystemExit, match="--preview needs a video"):
        hymn.generate(folder, preview=(0.0, 15.0))


def test_video_flags_ignored_for_slideshow(fake_ffmpeg, monkeypatch, capsys):
    folder, _ = fake_ffmpeg
    (folder / "clip.mp4").unlink()
    monkeypatch.setattr(hymn, "slideshow", lambda folder, *a: folder / "Hark.mkv")
    hymn.generate(folder)
    assert "Note:" not in capsys.readouterr().out
    hymn.generate(folder, portrait=False, height=2160)
    assert "Note: --height and --no-portrait are for videos" in capsys.readouterr().out


def test_hdr_video_is_tone_mapped(fake_ffmpeg, monkeypatch, capsys):
    folder, renders = fake_ffmpeg
    hlg = {"color_transfer": "arib-std-b67", "pix_fmt": "yuv420p10le"}
    fake_features(monkeypatch, ["ass", "gblur", "zscale", "tonemap"], [])
    monkeypatch.setattr(hymn, "probe_color", lambda p: hlg)
    hymn.generate(folder, portrait=False)
    assert "HDR video (HLG, yuv420p10le): tone-mapping it to SDR" in capsys.readouterr().out
    assert renders[0][1]["color"] == hlg


def test_lyrics_style(fake_ffmpeg, monkeypatch):
    folder, _ = fake_ffmpeg
    styles = []
    real = hymn.write_ass
    monkeypatch.setattr(hymn, "write_ass", lambda *a, **kw: styles.append(kw.get("style")) or real(*a, **kw))
    hymn.generate(folder, portrait=False)
    assert styles == [None]  # lyrics.py's own default: band
    assert "Band,,0,0,0," in (folder / "subtitles" / "landscape.ass").read_text()  # the box is drawn
    write_slides(folder, "style: shadow")
    hymn.generate(folder, portrait=False)
    assert styles[-1] == "shadow"
    assert "Band,,0,0,0," not in (folder / "subtitles" / "landscape.ass").read_text()


# --- themes, refrains and the slideshow ------------------------------------------------------------------------


def test_theme_key(capsys):
    assert hymn.theme_name({}) == "hymnal"
    assert hymn.theme_name({"theme": "frost"}) == "frost"
    assert capsys.readouterr().out == ""
    with pytest.raises(SystemExit, match="'theme: Night' should be one of: hymnal, night, frost"):
        hymn.theme_name({"theme": "Night"})


def test_fonts_are_static_regular_and_italic():
    from PIL import ImageFont

    from themes import THEMES, ass_scale, font_path

    for theme in THEMES.values():
        for italic in (False, True):
            path = font_path(theme, italic)
            family, style = ImageFont.truetype(path, 20).getname()
            assert (family, style) == (theme.family, "Italic" if italic else "Regular")
            assert 1.1 < ass_scale(path) < 1.4
    assert ass_scale(font_path(THEMES["hymnal"])) == pytest.approx((1940 + 520) / 2000)


def test_refrain_markers(tmp_path):
    write_slides(tmp_path, body="[0:10]\nOne\n\n[0:20] Refrain\nGloria\n\n[0:30]  refrain \nGloria\n")
    _, slides, refrains = hymn.parse(tmp_path)
    assert [t for t, _ in slides] == [10, 20, 30] and refrains == [False, True, True]
    write_slides(tmp_path, body="[0:10]\nOne\n\n[1:09] refrian\nGloria\n")
    with pytest.raises(SystemExit, match=r"'\[1:09\] refrian': after a time only 'refrain' is allowed"):
        hymn.parse(tmp_path)


def test_labels():
    from themes import labels

    slides = [(1, "Intro?"), (2, "Gloria\n"), (3, ""), (4, "Two"), (5, " Gloria"), (6, "Three")]
    assert labels(slides) == [
        ("VERSE 1", False),
        ("REFRAIN", True),  # its text occurs more than once
        (None, False),  # the intro again
        ("VERSE 2", False),
        ("REFRAIN", True),
        ("VERSE 3", False),
    ]
    marked = [False, False, False, False, True, False]  # explicit markers win: only slide 5 is a refrain
    assert [label for label, _ in labels(slides, marked)] == [
        "VERSE 1",
        "VERSE 2",
        None,
        "VERSE 3",
        "REFRAIN",
        "VERSE 4",
    ]


def test_refrain_joins_the_verse_page_in_the_slideshow():
    from themes import THEMES, Page, labels

    theme = THEMES["hymnal"]
    slides = [(10.0, "One\nline"), (20.0, "Gloria"), (30.0, "Gloria"), (40.0, "Two"), (50.0, "Gloria")]
    result = hymn.slideshow_pages(slides, labels(slides), 60.0, theme)
    assert result == [
        Page(0.0, 10.0, [], [], None),
        Page(10.0, 20.0 + 10.0, ["One", "line"], ["Gloria"], "VERSE 1"),  # no change at the refrain's marker
        Page(30.0, 40.0, [], ["Gloria"], "REFRAIN"),  # no verse before it: its own page
        Page(40.0, 60.0, ["Two"], ["Gloria"], "VERSE 2"),
    ]
    long = "\n".join(
        ["A long line of a verse that needs most of the width of the slide"] * 9
    )  # 9 + 1 + 2 rows: too small
    slides = [(10.0, long), (20.0, "Gloria\nGloria"), (30.0, "Gloria\nGloria")]
    result = hymn.slideshow_pages(slides, labels(slides), 40.0, theme)
    assert [(p.start, p.label) for p in result] == [(0.0, None), (10.0, "VERSE 1"), (20.0, "REFRAIN")]
    assert hymn.verse_size(["x"] * 9, ["y"] * 2, theme) < theme.size * hymn.MIN_FIT  # why it didn't fit


def test_identical_consecutive_slides_merge():
    from themes import THEMES, labels

    slides = [(5.0, ""), (10.0, "One"), (20.0, "Two")]  # an empty marker right away: the intro continues
    result = hymn.slideshow_pages(slides, labels(slides), 30.0, THEMES["night"])
    assert [(p.start, p.end, p.label) for p in result] == [
        (0.0, 10.0, None),
        (10.0, 20.0, "VERSE 1"),
        (20.0, 30.0, "VERSE 2"),
    ]


def test_crossfades_end_at_the_markers():
    spans = [(0.0, 10.0), (10.0, 10.6), (10.6, 30.0)]
    assert hymn.crossfades(spans) == pytest.approx([0.5, 0.3])  # fading out of a short slide: shorter
    assert hymn.crossfades([(0.0, 0.4), (0.4, 30.0)]) == pytest.approx([0.2])  # a marker near 0: not before 0
    assert hymn.crossfades([(0.0, 10.0), (10.0, 30.0)]) == [hymn.FADE]
    cmd = hymn.slideshow_command(["a.png", "b.png", "c.png"], spans, "rec.wav", 30.0, "out.mkv")
    lengths = [float(cmd[i + 1]) for i, a in enumerate(cmd) if a == "-t"]
    assert lengths[:3] == pytest.approx([10.0, 1.1, 19.7]) and lengths[3] == 30.0
    graph = cmd[cmd.index("-filter_complex") + 1]
    assert "xfade=transition=fade:duration=0.500000:offset=9.500000" in graph  # 9.5-10.0: done at the marker
    assert "xfade=transition=fade:duration=0.300000:offset=10.300000" in graph  # starts as the previous one ends
    assert cmd[cmd.index("-c:a") + 1] == "copy"


@pytest.mark.ffmpeg(filters=("xfade", "tpad"), encoders=("libx264",))
def test_slideshow_render(tmp_path, capsys):
    """A real (short) slideshow: one image per distinct page, as long as the audio, audio copied."""
    folder = tmp_path / "Hark"
    write_slides(folder, body="[0:01]\nOne\n\n[0:02] refrain\nGloria\n\n[0:03]\n\n[0:04]\nTwo\n")
    audio = folder / "rec.wav"
    subprocess.run(
        ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=d=5.5:r=48000", "-c:a", "pcm_s24le", str(audio)],
        check=True,
    )
    hymn.generate(folder)
    out = folder / "Hark.mkv"
    probe = ["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", str(out)]
    import json

    info = json.loads(subprocess.check_output(probe))
    assert float(info["format"]["duration"]) == pytest.approx(5.5, abs=0.04)
    assert [s["codec_name"] for s in info["streams"]] == ["h264", "pcm_s24le"]
    assert sorted(p.name for p in (folder / "slides").iterdir()) == ["00.png", "01.png", "02.png"]  # intro reused


def test_video_uses_theme_and_refrain_markers(fake_ffmpeg):
    folder, _ = fake_ffmpeg
    write_slides(folder, "theme: frost", "[0:08]\nHark! the herald\n\n[0:20] refrain\nGlory to the new-born King\n")
    hymn.generate(folder, portrait=False)
    ass = (folder / "subtitles" / "landscape.ass").read_text()
    assert "Style: Verse,Crimson Pro," in ass
    assert "Refrain,,0,0,0," in ass and ",Label,,0,0,0,,{" in ass and "}VERSE 1\n" in ass
