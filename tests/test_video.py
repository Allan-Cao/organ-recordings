import json
import subprocess

import pytest

from lyrics import write_ass
from themes import FONTS
from video import BT709, build_command, darken, filter_escape, framing, output_size, probe_color, probe_size

UHD, PHONE = (3840, 2160), (720, 1280)
SDR = {"color_transfer": "bt709", "color_primaries": "bt709", "color_space": "bt709", "pix_fmt": "yuv420p"}
HLG = {
    "color_transfer": "arib-std-b67",
    "color_primaries": "bt2020",
    "color_space": "bt2020nc",
    "pix_fmt": "yuv420p10le",
}


def graph(cmd):
    return cmd[cmd.index("-filter_complex") + 1]


def args(**kw):
    kw = {"offset": 0.0, "drift": 0.0, "duration": 100.0, "source_size": PHONE, "color": SDR} | kw
    return build_command("in.mp4", "in.wav", None, "out.mkv", **kw)


def test_output_size():
    assert output_size() == (1920, 1080)
    assert output_size("portrait") == (1080, 1920)
    assert output_size("landscape", 2160) == (3840, 2160)


def test_framing():
    assert framing(UHD, (1920, 1080)) == ("cover", (0, 0, 3840, 2160))
    assert framing(UHD, (1920, 1080), (1000, 500, 1920, 1080)) == ("crop", (1000, 500, 1920, 1080))
    assert framing(UHD, (1920, 1080), (0, 0, 2000, 1080)) == ("crop", (40, 0, 1920, 1080))  # cover, centred
    assert framing(UHD, (1080, 1920), (1500, 0, 1300, 2160)) == ("crop", (1542, 0, 1216, 2160))
    assert framing(UHD, (1080, 1920)) == ("fill", (0, 0, 3840, 2160))  # letterbox
    assert framing(PHONE, (1920, 1080)) == ("fill", (0, 0, 720, 1280))  # pillarbox
    assert framing(PHONE, (1080, 1920)) == ("cover", (0, 0, 720, 1280))
    assert framing((1920, 1088), (1920, 1080)) == ("cover", (0, 4, 1920, 1080))  # close enough to fill
    with pytest.raises(ValueError):
        framing(UHD, (1920, 1080), (3000, 0, 1920, 1080))
    assert framing(UHD, (1920, 1080), (0, 0, 114, 64)) == ("crop", (0, 0, 114, 64))  # the smallest allowed
    with pytest.raises(ValueError, match="only 64x36 pixels once trimmed.*at least 64"):
        framing(UHD, (1920, 1080), (0, 0, 64, 1000))  # too small once trimmed to 16:9


def test_positive_offset_seeks_video():
    cmd = args(offset=5.0)
    assert cmd[cmd.index("-ss") + 1] == "3.000000" and cmd.index("-ss") < cmd.index("in.mp4")
    assert "setpts=PTS/1.000000000+-2.000000/TB" in graph(cmd)
    assert "fps=30:start_time=0" in graph(cmd) and "trim=end=100.000000" in graph(cmd)
    assert cmd[-3:] == ["-t", "100.000000", "out.mkv"]


def test_negative_offset_pads_start():
    cmd = args(offset=-2.5)
    assert cmd.count("-ss") == 0
    assert "setpts=PTS/1.000000000+2.500000/TB" in graph(cmd)  # video starts 2.5 s in; fps pads with frame 1


def test_drift_and_preview():
    cmd = args(offset=1.0, drift=0.001, start=50.0, length=10.0)
    seek = 1.0 + 50.0 * 1.001 - 2
    assert cmd[cmd.index("in.mp4") - 2] == f"{seek:.6f}"
    assert cmd[cmd.index("in.wav") - 5 : cmd.index("in.wav") - 1] == ["-ss", "50.000000", "-t", "10.000000"]
    assert f"setpts=PTS/1.001000000+{(seek - 1) / 1.001 - 50:.6f}/TB" in graph(cmd)
    assert args(start=95.0, length=10.0)[-2] == "5.000000"  # clipped to the audio


def test_graph_modes():
    assert "overlay=(W-w)/2:(H-h)/2" in graph(args())  # portrait phone -> landscape pillarbox
    g = graph(args(orientation="portrait"))
    assert "overlay" not in g and "crop=720:1280:0:0,scale=540:960" in g and "scale=1080:1920" in g
    g = graph(args(source_size=UHD, height=2160, crop=(100, 100, 1920, 1080)))
    assert "crop=1920:1080:100:100,scale=960:540,gblur=sigma=7,scale=3840:2160" in g


def test_ass_path_escaping(tmp_path):
    ass = "/x/Allein Gott in der Höh, [1] it's.ass"
    assert filter_escape(ass) == "/x/Allein Gott in der Höh\\, \\[1\\] it\\\\\\'s.ass"
    g = graph(build_command("v", "a", ass, "o", 0, 0, 10, start=3, source_size=PHONE, color=SDR))
    fonts = filter_escape(str(FONTS))
    assert g.endswith(
        f",setpts=PTS+3.000000/TB,ass=filename={filter_escape(ass)}:fontsdir={fonts},setpts=PTS-3.000000/TB[v]"
    )


def test_dim():
    assert darken(0.2) == "lutyuv=y=16+(val-16)*0.8:u=128+(val-128)*0.8:v=128+(val-128)*0.8"
    assert graph(args()).endswith(f"[pic]format=yuv420p,{BT709},{darken(0.2)}[v]")  # default, after framing
    assert "lutyuv" not in graph(args(dim=0))
    g = graph(build_command("v", "a", "l.ass", "o", 0, 0, 10, dim=0.5, source_size=PHONE, color=SDR))
    assert g.index("lutyuv") < g.index("ass=")  # lyrics are drawn on top, undimmed
    assert "eq=brightness=-0.12" in g  # the fill background keeps its own extra darkening
    with pytest.raises(ValueError):
        args(dim=1.5)


def test_hdr_to_sdr():
    """HLG / PQ sources are tone-mapped to BT.709 before framing; SDR (tagged or not) is left alone."""
    for color in [SDR, {}, {"color_transfer": "", "pix_fmt": "yuv420p10le"}]:
        assert "tonemap" not in graph(args(color=color))
    hlg = "setparams=color_trc=arib-std-b67:color_primaries=bt2020:colorspace=bt2020nc,zscale=t=linear:npl=100,"
    tonemap = "format=gbrpf32le,zscale=p=bt709,tonemap=hable:desat=0,zscale=t=bt709:m=bt709:r=tv,format=yuv420p,gblur"
    g = graph(args(color=HLG, orientation="portrait"))  # cover: tone-mapped once downscaled, before the blur
    assert f"crop=720:1280:0:0,scale=540:960,{hlg}{tonemap}" in g
    g = graph(args(color=HLG))  # fill: the background and the picture copies
    assert f"crop=480:270,{hlg}{tonemap}" in g and f"force_divisible_by=2,{hlg}{tonemap}" in g
    g = graph(args(color={"color_transfer": "smpte2084", "pix_fmt": "yuv420p10le"}))  # untagged primaries: bt2020
    assert "setparams=color_trc=smpte2084:color_primaries=bt2020:colorspace=bt2020nc," in g and "tonemap" in g
    for color in [SDR, HLG]:
        cmd = args(color=color)
        assert [cmd[cmd.index(k) + 1] for k in ["-color_primaries", "-color_trc", "-colorspace"]] == ["bt709"] * 3
        assert f"format=yuv420p,{BT709}" in graph(cmd)  # the frames' tags, which ffmpeg writes over the flags


@pytest.mark.ffmpeg
def test_dim_is_multiplicative(tmp_path):
    """A mid-grey frame comes out at (1 - dim) times its RGB value."""
    src, out = tmp_path / "g.png", tmp_path / "d.png"
    ffmpeg("-f", "lavfi", "-i", "color=c=0xC8C8C8:s=64x64:d=0.04", "-frames:v", "1", str(src))
    ffmpeg("-i", str(src), "-vf", f"format=yuv420p,{darken(0.25)},format=rgb24", "-f", "rawvideo", str(out))
    pixels = out.read_bytes()
    assert abs(pixels[0] - 0xC8 * 0.75) <= 2 and pixels[0] == pixels[1] == pixels[2]


def ffmpeg(*a):
    subprocess.run(["ffmpeg", "-v", "error", "-y", *a], check=True)


@pytest.mark.ffmpeg(filters=("ass", "gblur"), encoders=("libx264",))
@pytest.mark.parametrize(
    ("source", "orientation", "crop", "size"),
    [((360, 640), "landscape", None, (1920, 1080)), ((640, 360), "portrait", (300, 0, 200, 360), (1080, 1920))],
)
def test_render(tmp_path, source, orientation, crop, size):
    d = tmp_path / "Höh's: sei [Ehr]"
    d.mkdir()
    video, audio, ass, out = d / "v.mp4", d / "a.wav", d / "l y.ass", d / "out.mkv"
    w, h = source
    ffmpeg("-f", "lavfi", "-i", f"testsrc=s={w}x{h}:r=25:d=3", "-pix_fmt", "yuv420p", str(video))
    ffmpeg("-f", "lavfi", "-i", "sine=d=5:r=48000", "-ac", "2", "-c:a", "pcm_s32le", str(audio))
    write_ass(ass, {"title": "Grüß Gott"}, [(1.0, "Höh {sei} Ehr")], 5.0, output_size(orientation))
    assert probe_size(video) == source
    cmd = build_command(
        video, audio, ass, out, -0.5, 0.0, 5.0, start=1.0, length=2.0, orientation=orientation, crop=crop
    )
    subprocess.run(cmd, check=True)
    probe = ["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", str(out)]
    info = json.loads(subprocess.check_output(probe))
    v, a = info["streams"]
    assert (v["width"], v["height"]) == size and v["avg_frame_rate"] == "30/1"
    assert a["codec_name"] == "pcm_s32le"
    assert float(info["format"]["duration"]) == pytest.approx(2.0, abs=0.06)
    assert v["codec_name"] == "h264"


@pytest.mark.ffmpeg(filters=("zscale", "tonemap", "gblur"), encoders=("libx264", "libx265"))
def test_render_hdr(tmp_path):
    """A 10-bit HLG HEVC clip renders to 8-bit BT.709, tagged so."""
    video, audio, out = tmp_path / "hlg.mp4", tmp_path / "a.wav", tmp_path / "out.mkv"
    tags = ["-color_trc", "arib-std-b67", "-color_primaries", "bt2020", "-colorspace", "bt2020nc"]
    x265 = "log-level=error:transfer=arib-std-b67:colorprim=bt2020:colormatrix=bt2020nc"
    ffmpeg(
        "-f",
        "lavfi",
        "-i",
        "testsrc2=s=320x180:d=2",
        "-pix_fmt",
        "yuv420p10le",
        "-c:v",
        "libx265",
        "-x265-params",
        x265,
        *tags,
        str(video),
    )
    ffmpeg("-f", "lavfi", "-i", "sine=d=2", "-c:a", "pcm_s16le", str(audio))
    assert probe_color(video) == HLG
    subprocess.run(build_command(video, audio, None, out, 0.0, 0.0, 2.0, height=360), check=True)
    cmd = ["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_streams", "-of", "json", str(out)]
    v = json.loads(subprocess.check_output(cmd))["streams"][0]
    assert (v["pix_fmt"], v["color_transfer"], v["color_primaries"], v["color_space"]) == ("yuv420p", *["bt709"] * 3)


@pytest.mark.ffmpeg
def test_probe_rotated(tmp_path):
    ffmpeg("-f", "lavfi", "-i", "testsrc=s=320x240:d=1", str(tmp_path / "v.mp4"))
    ffmpeg("-display_rotation", "90", "-i", str(tmp_path / "v.mp4"), "-c", "copy", str(tmp_path / "r.mp4"))
    assert probe_size(tmp_path / "v.mp4") == (320, 240)
    assert probe_size(tmp_path / "r.mp4") == (240, 320)
