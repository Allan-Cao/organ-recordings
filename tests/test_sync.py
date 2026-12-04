import wave

import numpy as np
import pytest

import sync

RATE = sync.RATE


def organ(t: np.ndarray, seed: int = 0) -> np.ndarray:
    """Organ-like test music evaluated at arbitrary times t: chords of harmonic tones changing every 0.25-1.2 s."""
    rng = np.random.default_rng(seed)
    bounds = np.cumsum(rng.uniform(0.25, 1.2, size=int(t.max() / 0.25) + 2))
    bounds = np.concatenate([[min(0.0, t.min()) - 1], bounds])
    out = np.zeros_like(t)
    seg = np.searchsorted(bounds, t) - 1
    for k in np.unique(seg):
        m = seg == k
        since = t[m] - bounds[k]
        for note in rng.integers(48, 76, size=3):
            f = 440 * 2 ** ((note - 69) / 12)
            out[m] += sum(np.sin(2 * np.pi * f * h * t[m]) / h for h in range(1, 5)) * (1 - np.exp(-since / 0.02))
    return out


def times(duration: float) -> np.ndarray:
    return np.arange(int(duration * RATE)) / RATE


def phone(x: np.ndarray, seed: int = 1) -> np.ndarray:
    """Make a recording sound like a phone: tinny filter, slow AGC-like gain swings, background noise."""
    rng = np.random.default_rng(seed)
    y = np.convolve(x, np.ones(4) / 4, "same") - np.convolve(x, np.ones(80) / 80, "same")  # crude band-pass
    y *= 0.3 * (1 + 0.5 * np.sin(2 * np.pi * np.arange(len(x)) / RATE / 7))
    return y + 0.15 * y.std() * rng.standard_normal(len(x))  # ~16 dB SNR


@pytest.mark.parametrize("offset", [3.217, -2.5])
def test_offset_either_sign(offset):
    audio = organ(times(40))
    video = organ(times(45) - offset)  # video_time = offset + audio_time
    r = sync.sync_arrays(audio, video)
    assert r.offset == pytest.approx(offset, abs=0.005)
    assert r.drift == 0.0
    assert r.confidence > 0.8


def test_offset_with_phone_degradation():
    offset = 1.234
    audio = organ(times(30))
    video = phone(organ(times(35) - offset))
    r = sync.sync_arrays(audio, video)
    # Noise masks the start of each (20 ms exponential) attack, so the noisy copy reads ~5 ms late.
    assert r.offset == pytest.approx(offset, abs=0.008)
    assert r.confidence > sync.MIN_CONFIDENCE


def test_drift():
    offset, drift = 0.75, 1e-4  # 100 ppm: 12 ms of drift over the 120 s recording
    audio = organ(times(120))
    video = 0.2 * organ((times(122) - offset) / (1 + drift))
    r = sync.sync_arrays(audio, video)
    assert r.drift == pytest.approx(drift, abs=2e-5)
    for audio_time in (0, 60, 120):
        assert r.video_time(audio_time) == pytest.approx(offset + audio_time * (1 + drift), abs=0.003)


def test_no_drift_reported_when_clocks_match():
    audio = organ(times(120))
    r = sync.sync_arrays(audio, phone(organ(times(121) - 0.4)))
    assert r.drift == 0.0
    assert r.offset == pytest.approx(0.4, abs=0.008)


def test_unrelated_audio_has_low_confidence():
    r = sync.sync_arrays(organ(times(30), seed=1), organ(times(30), seed=2))
    assert r.confidence < sync.MIN_CONFIDENCE


@pytest.mark.ffmpeg
def test_find_sync_end_to_end(tmp_path):
    def write(path, x, rate=16000):
        with wave.open(str(path), "wb") as f:
            f.setnchannels(1)
            f.setsampwidth(2)
            f.setframerate(rate)
            f.writeframes((x / np.abs(x).max() * 30000).astype("<i2").tobytes())

    t = np.arange(20 * 16000) / 16000
    write(tmp_path / "audio.wav", organ(t))
    write(tmp_path / "video.wav", organ(t + 1.5))  # video started 1.5 s after the recorder: offset = -1.5
    r = sync.find_sync(tmp_path / "video.wav", tmp_path / "audio.wav")
    assert r.offset == pytest.approx(-1.5, abs=0.005)
    assert r.video_time(10) == pytest.approx(8.5, abs=0.005)
