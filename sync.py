"""Find the time offset (and clock drift) between a phone video's audio and a separate recorder WAV.

Convention: the moment at `audio_time` seconds in the recorder file appears at
`video_time = offset + audio_time * (1 + drift)` seconds in the video. offset > 0 means the phone started first.

Method: both signals are reduced to an onset envelope (positive spectral flux of the log spectrum, i.e. "how much
new sound starts now"), which ignores gain, AGC and mic frequency response, and doesn't lock onto the periodic
waveform of sustained organ tones the way waveform correlation does. The envelopes are FFT cross-correlated over
all lags of either sign, and the peak is refined by parabolic interpolation. Drift is the least-squares slope of
the offset measured in consecutive WINDOW-second windows across the overlap, kept only if clearly significant.

Usage: uv run sync.py VIDEO AUDIO
"""

import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

import numpy as np

RATE = 8000  # Hz; decode rate
NFFT, HOP = 1024, 32  # STFT size and hop at RATE: 128 ms frames, 4 ms envelope resolution (sub-frame via parabola)
BAND = (150.0, 3500.0)  # Hz; ignore rumble/handling noise and the top of the band near Nyquist
DETREND = 0.2  # s; subtract the envelope's moving average over this span so only sharp onsets remain
WINDOW = 15.0  # s; window length for drift measurement (so a MIN_DRIFT_OVERLAP overlap gives 4 windows)
SEARCH = 0.25  # s; how far a window's offset may deviate from the global offset
MIN_DRIFT_OVERLAP = 60.0  # s; shorter overlaps can't resolve drift meaningfully
MIN_DRIFT_SHIFT = 0.002  # s; drift that moves the offset less than this across the overlap is treated as zero
MIN_DRIFT = 5e-6  # 5 ppm; smaller drift is treated as zero
DRIFT_SIGMAS = 3.0  # drift slope must exceed this many standard errors to be used
FLOOR = 0.01  # spectral floor relative to the loud level (-40 dB): rises from below it are ignored
CLIP = 99.5  # percentile; clip onset outliers (e.g. sound starting after digital silence) so they can't dominate
# confidence = normalised correlation (Pearson r) of the two onset envelopes over their overlap at the chosen lag.
# Phone vs recorder of the same performance: ~0.6 (real files) to ~0.9 (synthetic); unrelated recordings: < 0.1.
# Callers should treat results below MIN_CONFIDENCE as failed.
MIN_CONFIDENCE = 0.25


@dataclass(frozen=True)
class SyncResult:
    offset: float  # s; video time of audio time 0
    drift: float  # fractional clock-rate difference (2e-5 = 20 ppm); 0.0 when not significant
    confidence: float  # 0..1, see MIN_CONFIDENCE

    def video_time(self, audio_time: float) -> float:
        return self.offset + audio_time * (1 + self.drift)


def load_mono(path: Path, rate: int = RATE) -> np.ndarray:
    """Decode the first audio stream of any ffmpeg-readable file to mono float32 at `rate` Hz."""
    cmd = ["ffmpeg", "-v", "error", "-i", str(path), "-vn", "-ac", "1", "-ar", str(rate), "-f", "f32le", "-"]
    return np.frombuffer(subprocess.run(cmd, check=True, capture_output=True).stdout, dtype=np.float32)


def audio_start(path: Path) -> float:
    """Start of the first audio stream on the file's timeline (players/ffmpeg put the file's start at 0)."""
    cmd = ["ffprobe", "-v", "error", "-select_streams", "a:0", "-show_entries", "stream=start_time:format=start_time"]
    out = subprocess.run([*cmd, "-of", "default=nw=1:nk=1", str(path)], check=True, capture_output=True, text=True)
    times = [float(x) for x in out.stdout.split() if x != "N/A"]
    return times[0] - times[-1] if len(times) == 2 else 0.0


def onset_envelope(x: np.ndarray, rate: int = RATE) -> np.ndarray:
    """Onset strength sampled at rate / HOP: mean positive frame-to-frame rise of the in-band log spectrum."""
    x = np.asarray(x, dtype=np.float32)
    frames = np.lib.stride_tricks.sliding_window_view(x, NFFT)[::HOP]
    freqs = np.fft.rfftfreq(NFFT, 1 / rate)
    band = (freqs >= BAND[0]) & (freqs <= BAND[1])
    window = np.hanning(NFFT).astype(np.float32)
    loud = np.percentile(np.abs(np.fft.rfft(frames[::50] * window, axis=1))[:, band], 99)  # cheap level estimate
    floor = FLOOR * max(float(loud), 1e-9)  # same dynamic range for both signals, whatever their noise floors
    flux = [np.zeros(1)]
    for i in range(0, len(frames), 2048):  # chunked to bound memory; chunks overlap by one frame
        spec = np.log(np.abs(np.fft.rfft(frames[max(i - 1, 0) : i + 2048] * window, axis=1))[:, band] + floor)
        flux.append(np.maximum(np.diff(spec, axis=0), 0).mean(axis=1))
    env = np.concatenate(flux)
    span = int(DETREND * rate / HOP) | 1
    env = np.maximum(env - np.convolve(env, np.ones(span) / span, "same"), 0)
    return np.minimum(env, np.percentile(env, CLIP))


def correlate(a: np.ndarray, v: np.ndarray, rate: float, lo: float, hi: float) -> tuple[float, float]:
    """Lag L in [lo, hi] seconds maximising the correlation of v[t + L] with a[t], and its confidence (see top)."""
    a, v = a - a.mean(), v - v.mean()
    n = 1 << (len(a) + len(v)).bit_length()  # zero-pad so lags of either sign don't wrap
    corr = np.fft.irfft(np.fft.rfft(v, n) * np.conj(np.fft.rfft(a, n)), n)
    lags = np.arange(max(int(np.ceil(lo * rate)), 1 - len(a)), min(int(np.floor(hi * rate)), len(v) - 1) + 1)
    if len(lags) < 3:
        raise ValueError("signals too short or lag range empty")
    values = corr[lags % n]
    i = int(np.argmax(values))
    peak, lag = values[i], int(lags[i])
    a0, a1 = max(0, -lag), min(len(a), len(v) - lag)  # overlap, in a's samples
    energy = np.sqrt(np.sum(a[a0:a1] ** 2) * np.sum(v[a0 + lag : a1 + lag] ** 2))
    confidence = float(max(peak, 0.0) / energy) if energy > 0 else 0.0
    frac = 0.0
    if 0 < i < len(values) - 1:  # parabolic interpolation for sub-frame precision
        y0, y2 = values[i - 1], values[i + 1]
        if (denom := y0 - 2 * peak + y2) < 0:
            frac = 0.5 * (y0 - y2) / denom
    return float((lag + frac) / rate), confidence


def window_lag(a: np.ndarray, v: np.ndarray, rate: float, start: float, lag: float) -> tuple[float, float]:
    """Lag measured on the WINDOW seconds of `a` from `start`, searching ±SEARCH around `lag`."""
    i0, j0 = round(start * rate), max(round((start + lag - SEARCH) * rate), 0)
    base = (j0 - i0) / rate  # lag of the v segment's start relative to the a segment's start
    seg_a, seg_v = a[i0 : i0 + round(WINDOW * rate)], v[j0 : round((start + lag + WINDOW + SEARCH) * rate)]
    local, confidence = correlate(seg_a, seg_v, rate, lag - SEARCH - base, lag + SEARCH - base)
    return base + local, confidence


def fit_drift(a: np.ndarray, v: np.ndarray, rate: float, lag: float) -> tuple[float, float] | None:
    """(offset, drift) from a line fit to per-window lags, or None if drift isn't measurable/significant."""
    begin = max(0.0, -lag) + SEARCH  # overlap in a's time, shrunk so every window's search stays inside both
    end = min(len(a) / rate, len(v) / rate - lag) - SEARCH
    if end - begin < MIN_DRIFT_OVERLAP:
        return None
    starts = np.linspace(begin, end - WINDOW, int((end - begin) // WINDOW))
    found = [window_lag(a, v, rate, s, lag) for s in starts]
    keep = [(s + WINDOW / 2, w) for s, (w, c) in zip(starts, found, strict=True) if c >= MIN_CONFIDENCE]
    if len(keep) < 4:  # polyfit's covariance needs > 3 points
        return None
    centres, lags = np.array(keep).T  # a window's lag is its average, i.e. the lag at its centre
    (drift, offset), cov = np.polyfit(centres, lags, 1, cov=True)
    if abs(drift) < max(MIN_DRIFT, DRIFT_SIGMAS * np.sqrt(cov[0, 0]), MIN_DRIFT_SHIFT / (end - begin)):
        return None
    return float(offset), float(drift)


def sync_arrays(a: np.ndarray, v: np.ndarray, rate: int = RATE) -> SyncResult:
    """Sync recorder signal `a` to video signal `v` (mono, both at `rate` Hz). Offset is relative to v's start."""
    env_a, env_v = onset_envelope(a, rate), onset_envelope(v, rate)
    env_rate = rate / HOP
    lag, confidence = correlate(env_a, env_v, env_rate, -len(env_a) / env_rate, len(env_v) / env_rate)
    fit = fit_drift(env_a, env_v, env_rate, lag)
    return SyncResult(*fit, confidence) if fit else SyncResult(lag, 0.0, confidence)


def find_sync(video_path: Path, audio_path: Path) -> SyncResult:
    r = sync_arrays(load_mono(audio_path), load_mono(video_path))
    shift = audio_start(video_path) - audio_start(audio_path)
    return SyncResult(r.offset + shift, r.drift, r.confidence)


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    r = find_sync(Path(sys.argv[1]), Path(sys.argv[2]))
    verdict = "OK" if r.confidence >= MIN_CONFIDENCE else "LOW CONFIDENCE"
    print(f"offset={r.offset:+.4f}s drift={r.drift * 1e6:+.1f}ppm confidence={r.confidence:.3f} ({verdict})")
