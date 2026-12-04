"""
Voice-based anger estimation using simple acoustic heuristics.

No recording, no network, no ML model. Each ~46 ms block of microphone audio is
reduced to a few numbers, then compared against a calibration of the user's
normal speaking voice:

  * loudness   - RMS level in dBFS              (shouting is louder)
  * pitch      - fundamental frequency          (angry speech is pitched up)
  * harshness  - share of energy in 1-5 kHz     (strained / shouted voices are brighter)
  * variation  - how much pitch is jumping      (agitated speech swings more)

Each is turned into a z-score against the baseline, combined with weights,
squashed to a 0-100 "anger score", and smoothed (fast attack, slow release).
"""

from __future__ import annotations

import math
import time
from collections import deque
from dataclasses import asdict, dataclass, field

import numpy as np

PITCH_MIN_HZ = 70.0
PITCH_MAX_HZ = 500.0
SEMITONE_REF_HZ = 100.0


def hz_to_semitones(hz: float) -> float:
    return 12.0 * math.log2(hz / SEMITONE_REF_HZ)


@dataclass
class Baseline:
    """Statistics of the user's calm voice. Defaults are a generic guess."""

    loud_mean: float = -32.0   # dBFS
    loud_std: float = 6.0
    pitch_mean: float = 6.0    # semitones above 100 Hz (~140 Hz)
    pitch_std: float = 2.5
    harsh_mean: float = 0.20
    harsh_std: float = 0.08
    var_mean: float = 2.0      # typical pitch std (semitones) over ~1.5 s
    calibrated: bool = False

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "Baseline":
        known = {k: d[k] for k in cls.__dataclass_fields__ if k in d}
        return cls(**known)


@dataclass
class Frame:
    t: float
    db: float
    voiced: bool
    pitch_hz: float | None
    harsh: float


@dataclass
class Reading:
    """What the UI shows after each block."""

    score: float = 0.0           # smoothed 0-100
    instant: float = 0.0         # unsmoothed 0-100 (voiced frames only)
    level_db: float = -100.0
    noise_floor_db: float = -60.0
    voiced: bool = False
    pitch_hz: float | None = None
    z: dict = field(default_factory=dict)


class AngerAnalyzer:
    def __init__(self, sample_rate: float, baseline: Baseline | None = None):
        self.sr = float(sample_rate)
        self.baseline = baseline or Baseline()

        self.noise_floor = -60.0
        self.min_level_db = -100.0    # sounds quieter than this are ignored (keyboard, fans...)
        self.score = 0.0
        self._last_t: float | None = None
        self._recent_pitch: deque[tuple[float, float]] = deque()  # (t, semitones)

        # Smoothing time constants (seconds)
        self.attack_tau = 0.35
        self.release_tau = 1.6

        # Calibration capture
        self._calib_frames: list[Frame] | None = None

        self._lag_min = int(self.sr / PITCH_MAX_HZ)
        self._lag_max = int(self.sr / PITCH_MIN_HZ)

    # ------------------------------------------------------------------ features
    def _pitch(self, x: np.ndarray) -> tuple[float | None, float]:
        """Autocorrelation pitch estimate. Returns (hz or None, clarity 0-1)."""
        n = len(x)
        if n < self._lag_max * 2:
            return None, 0.0
        x = x - x.mean()
        x = x * np.hanning(n)
        nfft = 1 << (2 * n - 1).bit_length()
        spec = np.fft.rfft(x, nfft)
        ac = np.fft.irfft(spec * np.conj(spec), nfft)[:n]
        if ac[0] <= 1e-12:
            return None, 0.0
        # Normalise for the window's own taper so long lags aren't penalised.
        w = np.hanning(n)
        wac = np.fft.irfft(np.abs(np.fft.rfft(w, nfft)) ** 2, nfft)[:n]
        ac = ac / np.maximum(wac / wac[0], 1e-3) / ac[0]

        seg = ac[self._lag_min : self._lag_max]
        if seg.size < 3:
            return None, 0.0
        best = float(seg.max())
        if best < 0.3:
            return None, best
        # Prefer the first strong peak to avoid octave-down errors.
        thresh = 0.85 * best
        idx = None
        for i in range(1, seg.size - 1):
            if seg[i] >= thresh and seg[i] >= seg[i - 1] and seg[i] >= seg[i + 1]:
                idx = i
                break
        if idx is None:
            # Maximum sits on the edge of the search range: not a real pitch peak.
            return None, best
        # Parabolic interpolation for sub-sample lag.
        a, b, c = seg[idx - 1], seg[idx], seg[idx + 1]
        denom = a - 2 * b + c
        shift = 0.5 * (a - c) / denom if denom != 0 else 0.0
        lag = self._lag_min + idx + shift
        return self.sr / lag, float(seg[idx])

    def _harshness(self, x: np.ndarray) -> float:
        spec = np.abs(np.fft.rfft(x * np.hanning(len(x)))) ** 2
        freqs = np.fft.rfftfreq(len(x), 1.0 / self.sr)
        band = (freqs >= 80) & (freqs <= 5000)
        hi = (freqs >= 1000) & (freqs <= 5000)
        total = spec[band].sum()
        return float(spec[hi].sum() / total) if total > 0 else 0.0

    def extract(self, x: np.ndarray, t: float) -> Frame:
        x = x.astype(np.float64, copy=False)
        rms = math.sqrt(float(np.mean(x * x)) + 1e-20)
        db = 20.0 * math.log10(rms + 1e-10)

        # Adaptive noise floor: drops instantly, creeps up slowly (~0.5 dB/s).
        dt = 0.05 if self._last_t is None else max(1e-3, t - self._last_t)
        if db < self.noise_floor:
            self.noise_floor = db
        else:
            self.noise_floor = min(self.noise_floor + 0.5 * dt, -20.0)

        pitch, clarity = (None, 0.0)
        loud_enough = db > self.noise_floor + 9.0 and db > -70.0 and db > self.min_level_db
        if loud_enough:
            pitch, clarity = self._pitch(x)
        voiced = loud_enough and pitch is not None and clarity >= 0.45
        harsh = self._harshness(x) if loud_enough else 0.0
        return Frame(t=t, db=db, voiced=voiced, pitch_hz=pitch if voiced else None, harsh=harsh)

    # ------------------------------------------------------------------ scoring
    def _pitch_variation(self, t: float) -> float | None:
        while self._recent_pitch and t - self._recent_pitch[0][0] > 1.5:
            self._recent_pitch.popleft()
        if len(self._recent_pitch) < 6:
            return None
        return float(np.std([p for _, p in self._recent_pitch]))

    def _instant_score(self, f: Frame) -> tuple[float, dict]:
        b = self.baseline
        st = hz_to_semitones(f.pitch_hz) if f.pitch_hz else b.pitch_mean
        z_loud = (f.db - b.loud_mean) / max(b.loud_std, 1.5)
        z_pitch = (st - b.pitch_mean) / max(b.pitch_std, 1.0)
        z_harsh = (f.harsh - b.harsh_mean) / max(b.harsh_std, 0.03)
        var = self._pitch_variation(f.t)
        z_var = 0.0 if var is None else (var - b.var_mean) / max(b.var_mean, 1.0)

        clip = lambda v: max(-3.0, min(4.0, v))
        z_loud, z_pitch, z_harsh, z_var = map(clip, (z_loud, z_pitch, z_harsh, z_var))

        raw = 0.45 * z_loud + 0.22 * z_pitch + 0.23 * z_harsh + 0.10 * z_var
        # Quiet speech shouldn't read as angry just because it's high/bright.
        if z_loud < 0:
            raw = min(raw, 0.6 * raw + 0.4 * z_loud)
        score = 100.0 / (1.0 + math.exp(-1.4 * (raw - 1.6)))
        return score, {"loud": z_loud, "pitch": z_pitch, "harsh": z_harsh, "var": z_var}

    def process(self, block: np.ndarray, t: float | None = None, hold: bool = False) -> Reading:
        """Feed one mono block. `hold=True` means the block is contaminated (e.g.
        our own beep is playing): it is not scored, and the score only drifts
        down slowly."""
        t = time.monotonic() if t is None else t
        dt = 0.05 if self._last_t is None else max(1e-3, min(0.5, t - self._last_t))

        f = self.extract(block, t)
        self._last_t = t

        if self._calib_frames is not None and not hold:
            self._calib_frames.append(f)

        reading = Reading(level_db=f.db, noise_floor_db=self.noise_floor, voiced=f.voiced, pitch_hz=f.pitch_hz)

        if hold:
            self.score -= self.score * (1 - math.exp(-dt / (self.release_tau * 2)))
        elif f.voiced:
            self._recent_pitch.append((t, hz_to_semitones(f.pitch_hz)))
            inst, z = self._instant_score(f)
            tau = self.attack_tau if inst > self.score else self.release_tau
            self.score += (inst - self.score) * (1 - math.exp(-dt / tau))
            reading.instant, reading.z = inst, z
        else:
            # Silence / noise: let the score decay toward zero.
            self.score -= self.score * (1 - math.exp(-dt / self.release_tau))

        reading.score = max(0.0, min(100.0, self.score))
        return reading

    def boost(self, score: float) -> None:
        """Push the score up to at least `score` (e.g. when a slur is detected)."""
        self.score = max(self.score, min(100.0, score))

    # -------------------------------------------------------------- calibration
    def start_calibration(self) -> None:
        self._calib_frames = []

    @property
    def calibrating(self) -> bool:
        return self._calib_frames is not None

    def finish_calibration(self) -> tuple[bool, str]:
        frames = self._calib_frames or []
        self._calib_frames = None
        voiced = [f for f in frames if f.voiced]
        if len(voiced) < 25:
            return False, (
                f"Only heard {len(voiced)} voiced frames. Talk continuously in your "
                "normal voice during calibration (and check the right mic is selected)."
            )
        db = np.array([f.db for f in voiced])
        st = np.array([hz_to_semitones(f.pitch_hz) for f in voiced])
        harsh = np.array([f.harsh for f in voiced])

        # Robust stats: trim the extremes so a cough doesn't skew things.
        def trimmed(a: np.ndarray) -> tuple[float, float]:
            lo, hi = np.percentile(a, [10, 90])
            core = a[(a >= lo) & (a <= hi)]
            core = core if core.size >= 5 else a
            return float(core.mean()), float(core.std())

        loud_mean, loud_std = trimmed(db)
        pitch_mean, pitch_std = trimmed(st)
        harsh_mean, harsh_std = trimmed(harsh)

        # Typical pitch variation over 1.5 s windows.
        variations = []
        ts = np.array([f.t for f in voiced])
        for i in range(len(voiced)):
            m = (ts >= ts[i]) & (ts < ts[i] + 1.5)
            if m.sum() >= 6:
                variations.append(float(st[m].std()))
        var_mean = float(np.median(variations)) if variations else 2.0

        self.baseline = Baseline(
            loud_mean=loud_mean,
            loud_std=max(loud_std, 2.0),
            pitch_mean=pitch_mean,
            pitch_std=max(pitch_std, 1.2),
            harsh_mean=harsh_mean,
            harsh_std=max(harsh_std, 0.04),
            var_mean=max(var_mean, 1.0),
            calibrated=True,
        )
        hz = SEMITONE_REF_HZ * 2 ** (pitch_mean / 12)
        return True, f"Calibrated: normal voice ~ {loud_mean:.0f} dBFS, pitch ~ {hz:.0f} Hz."
