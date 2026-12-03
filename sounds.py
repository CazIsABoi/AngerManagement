"""Alarm sounds: built-in synthesized sounds plus user audio files (mp3/wav/ogg/flac)."""

from __future__ import annotations

import shutil
from pathlib import Path

import numpy as np

REF_SR = 44100
AUDIO_EXTS = {".mp3", ".wav", ".ogg", ".flac"}
MAX_FILE_SECONDS = 60


# --------------------------------------------------------------------------- helpers
def _t(d: float) -> np.ndarray:
    return np.arange(int(d * REF_SR)) / REF_SR


def _silence(d: float) -> np.ndarray:
    return np.zeros(int(d * REF_SR))


def _fade(x: np.ndarray, ms: float = 5) -> np.ndarray:
    n = min(len(x) // 2, int(REF_SR * ms / 1000))
    if n:
        ramp = np.linspace(0, 1, n)
        x[:n] *= ramp
        x[-n:] *= ramp[::-1]
    return x


def _tone(f: float, d: float, harmonics=(1.0,)) -> np.ndarray:
    t = _t(d)
    return sum(a * np.sin(2 * np.pi * f * (k + 1) * t) for k, a in enumerate(harmonics))


def normalize(x: np.ndarray, peak: float = 0.8) -> np.ndarray:
    m = float(np.max(np.abs(x))) if len(x) else 0.0
    return (x / m * peak) if m > 0 else x


def resample(x: np.ndarray, src: float, dst: float) -> np.ndarray:
    if src == dst or len(x) == 0:
        return x
    n = max(1, int(round(len(x) * dst / src)))
    return np.interp(np.linspace(0, len(x) - 1, n), np.arange(len(x)), x)


# --------------------------------------------------------------------------- built-ins
# Each takes intensity 0-1 (how far over the threshold you are).
def _beep(i):
    return _fade(_tone(650 + 1000 * i, 0.11 + 0.06 * i, (1, 0.15)))


def _double(i):
    b = _fade(_tone(900 + 900 * i, 0.08, (1, 0.15)))
    return np.concatenate([b, _silence(0.06), b])


def _buzzer(i):
    t = _t(0.45)
    f = 150 + 80 * i
    saw = 2 * ((t * f) % 1) - 1
    return _fade(np.tanh(3 * saw) + 0.3 * np.sin(2 * np.pi * 2 * f * t), 10)


def _siren(i):
    d = 0.8
    t = _t(d)
    lo, hi = 550, 1100 + 600 * i
    f = lo + (hi - lo) * (0.5 - 0.5 * np.cos(2 * np.pi * t / d))
    ph = 2 * np.pi * np.cumsum(f) / REF_SR
    return _fade(np.sin(ph) + 0.2 * np.sin(2 * ph), 10)


def _alarm(i):
    p = _fade(_tone(2000 + 600 * i, 0.05))
    return np.concatenate([np.concatenate([p, _silence(0.05)]) for _ in range(4)])


def _chime(i):
    t = _t(1.2)
    f = 660 + 220 * i
    x = sum(a * np.sin(2 * np.pi * f * r * t) * np.exp(-t * dk) for r, a, dk in ((1, 1, 3), (2.76, 0.5, 5), (5.4, 0.25, 8)))
    return _fade(x, 3)


def _censor(i):
    return _fade(_tone(1000, 0.5), 3)


# name -> (generator, base gap between repeats in seconds)
BUILTINS = {
    "Censor bleep": (_censor, 0.3),
    "Beep": (_beep, 0.75),
    "Double beep": (_double, 0.8),
    "Buzzer": (_buzzer, 0.6),
    "Siren": (_siren, 0.15),
    "Alarm clock": (_alarm, 0.5),
    "Chime": (_chime, 1.0),
}
FILE_GAP = 0.4


def load_audio_file(path: Path) -> np.ndarray:
    import soundfile as sf

    with sf.SoundFile(str(path)) as f:
        frames = min(f.frames if f.frames > 0 else 10**9, int(MAX_FILE_SECONDS * f.samplerate))
        data = f.read(frames, dtype="float32", always_2d=True)
        sr = f.samplerate
    mono = data.mean(axis=1)
    return normalize(resample(mono, sr, REF_SR), 0.9).astype(np.float32)


class SoundLibrary:
    def __init__(self, folder: Path):
        self.folder = folder
        self.folder.mkdir(parents=True, exist_ok=True)
        self._cache: dict[str, tuple[float, np.ndarray]] = {}

    def file_names(self) -> list[str]:
        return sorted(p.name for p in self.folder.iterdir() if p.suffix.lower() in AUDIO_EXTS)

    def names(self) -> list[str]:
        return list(BUILTINS) + self.file_names()

    def is_builtin(self, name: str) -> bool:
        return name in BUILTINS

    def add_file(self, src: Path) -> str:
        """Copy an audio file into the sounds folder (so it survives moves and updates)."""
        load_audio_file(src)  # validate before copying
        dest = self.folder / src.name
        n = 1
        while dest.exists() and dest.resolve() != src.resolve():
            dest = self.folder / f"{src.stem} ({n}){src.suffix}"
            n += 1
        if dest.resolve() != src.resolve():
            shutil.copy2(src, dest)
        return dest.name

    def _file_clip(self, name: str) -> np.ndarray:
        path = self.folder / name
        mtime = path.stat().st_mtime
        hit = self._cache.get(name)
        if hit and hit[0] == mtime:
            return hit[1]
        clip = load_audio_file(path)
        self._cache[name] = (mtime, clip)
        return clip

    def render(self, name: str, intensity: float, escalate: bool = True) -> tuple[np.ndarray, float]:
        """Return (clip at REF_SR, gap before next repeat). Falls back to Beep."""
        i = max(0.0, min(1.0, intensity)) if escalate else 0.3
        if name not in BUILTINS:
            try:
                clip = self._file_clip(name)
                if escalate:
                    # Speed up / pitch up to 1.5x as anger rises.
                    clip = resample(clip, REF_SR * (1 + 0.5 * i), REF_SR)
                gap = FILE_GAP * (1 - 0.6 * i)
                return clip.astype(np.float32), gap
            except Exception:
                name = "Beep"
        fn, base_gap = BUILTINS[name]
        gap = base_gap * (1 - 0.55 * i)
        return normalize(fn(i)).astype(np.float32), gap
