"""Alarm sounds: built-in synthesized sounds, funny sounds, voice clips, and user audio files."""

from __future__ import annotations

import random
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


# --------------------------------------------------------------------------- funny sounds
_rng = np.random.default_rng(7)   # fixed seed: the same sound every time


def _harmonics(f: np.ndarray, weight, n: int = 40) -> np.ndarray:
    """Sum of harmonics of a gliding fundamental f (Hz per sample); weight(freq) shapes the timbre."""
    ph = 2 * np.pi * np.cumsum(f) / REF_SR
    fm = float(np.mean(f))
    out = np.zeros_like(f)
    for k in range(1, n + 1):
        if k * fm > 9000:
            break
        out += weight(k * fm) / k * np.sin(k * ph)
    return out


def _env(n: int, attack: float, release: float) -> np.ndarray:
    e = np.ones(n)
    a, r = min(n, int(attack * REF_SR)), min(n, int(release * REF_SR))
    if a:
        e[:a] = np.linspace(0, 1, a)
    if r:
        e[-r:] *= np.linspace(1, 0, r)
    return e


def _smooth(x: np.ndarray, k: int) -> np.ndarray:
    return np.convolve(x, np.ones(k) / k, mode="same")


def _quack_one(f0: float) -> np.ndarray:
    d = 0.17
    t = _t(d)
    f = f0 * (1 - 0.3 * t / d) * (1 + 0.04 * np.sin(2 * np.pi * 30 * t))
    formant = lambda x: 0.15 + np.exp(-((x - 950) / 330) ** 2) + 0.7 * np.exp(-((x - 2500) / 500) ** 2)
    x = _harmonics(f, formant) * np.exp(-t * 6) * _env(len(t), 0.008, 0.03)
    return np.tanh(2.5 * normalize(x))


def _duck(i):
    return np.concatenate([_quack_one(560), _silence(0.07), _quack_one(500)])


def _airhorn(i):
    def blast(d):
        t = _t(d)
        x = np.zeros_like(t)
        for f0 in (440, 442.5, 554.4, 659.3):
            f = f0 * (1 - 0.08 * np.exp(-t / 0.03))
            ph = np.cumsum(f) / REF_SR
            x += 2 * (ph % 1) - 1
        return _smooth(np.tanh(1.8 * x), 4) * _env(len(t), 0.01, 0.04)
    return np.concatenate([blast(0.13), _silence(0.05), blast(0.13), _silence(0.05), blast(0.75)])


def _sad_trombone(i):
    notes = ((293.66, 0.42), (277.18, 0.42), (261.63, 0.42), (246.94, 1.3))
    parts = []
    for n, (f0, d) in enumerate(notes):
        t = _t(d)
        last = n == len(notes) - 1
        vib = 1 + (0.025 * np.sin(2 * np.pi * 5.5 * t) * np.clip(t / 0.3, 0, 1) if last else 0)
        f = f0 * vib * (1 - 0.03 * np.exp(-t / 0.04))
        ph = 2 * np.pi * np.cumsum(f) / REF_SR
        env = _env(len(t), 0.05, 0.12 if not last else 0.5)
        wah = np.sin(np.pi * np.clip(t / d, 0, 1)) ** 0.7    # "wah": opens then closes
        x = np.zeros_like(t)
        for k in range(1, 22):
            x += np.sin(k * ph) / k ** 0.7 * np.exp(-k / (1.2 + 7 * wah))
        parts += [x * env, _silence(0.04)]
    return np.concatenate(parts)


def _bonk(i):
    t = _t(0.3)
    body = np.sin(2 * np.pi * np.cumsum(170 * np.exp(-t * 14) + 85) / REF_SR) * np.exp(-t * 16)
    wood = 0.5 * np.sin(2 * np.pi * 780 * t) * np.exp(-t * 45)
    click = 0.7 * _rng.standard_normal(len(t)) * np.exp(-t * 400)
    return _fade(body + wood + click, 2)


def _boing(i):
    t = _t(0.75)
    f = 170 * (1 + 0.9 * t) * (1 + 0.28 * np.exp(-3.5 * t) * np.sin(2 * np.pi * 15 * t))
    ph = 2 * np.pi * np.cumsum(f) / REF_SR
    return (np.sin(ph) + 0.3 * np.sin(2 * ph) + 0.1 * np.sin(3 * ph)) * np.exp(-2.8 * t) * _env(len(t), 0.005, 0.05)


def _raspberry(i):
    d = 0.8
    t = _t(d)
    f = 80 + 20 * np.sin(2 * np.pi * 3.3 * t) + 12 * _smooth(_rng.standard_normal(len(t)), 400) * 20
    ph = np.cumsum(f) / REF_SR
    pulses = np.exp(-(ph % 1) * 9)
    rough = 1 + 0.6 * _smooth(_rng.standard_normal(len(t)), 60) * 8
    x = _smooth(pulses * rough - np.mean(pulses), 12)
    return x * _env(len(t), 0.03, 0.15)


def _slide_whistle(i):
    t = _t(0.65)
    f = 500 + 1400 * (1 - t / 0.65) ** 1.4
    f *= 1 + 0.006 * np.sin(2 * np.pi * 7 * t)
    tone = np.sin(2 * np.pi * np.cumsum(f) / REF_SR)
    breath = 0.08 * _smooth(_rng.standard_normal(len(t)), 3)
    return (tone + breath) * _env(len(t), 0.03, 0.08)


def _fanfare(i):
    parts = []
    for f0, d in ((523.25, 0.09), (659.25, 0.09), (783.99, 0.09), (1046.5, 0.5)):
        t = _t(d)
        x = sum(a * np.sin(2 * np.pi * f0 * r * t) for r, a in ((1, 1), (2, 0.35), (3, 0.15)))
        parts.append(x * np.exp(-t * (3 if d > 0.2 else 8)) * _env(len(t), 0.004, 0.02))
    return np.concatenate(parts)


def _clap(seed: int) -> np.ndarray:
    r = np.random.default_rng(seed)
    t = _t(0.09)
    n = r.standard_normal(len(t))
    band = _smooth(n, 6) - _smooth(n, 24)                  # rough band-pass ~1-3 kHz
    return band * np.exp(-t / (0.010 + 0.006 * r.random())) * (0.7 + 0.3 * r.random())


def _place(total: float, hits: list[tuple[float, np.ndarray, float]]) -> np.ndarray:
    out = np.zeros(int(total * REF_SR))
    for at, x, g in hits:
        a = int(at * REF_SR)
        b = min(len(out), a + len(x))
        if a < len(out):
            out[a:b] += g * x[: b - a]
    return out


def _room(x: np.ndarray, seconds: float = 0.25, level: float = 0.25) -> np.ndarray:
    """Cheap room echo: convolve with decaying noise (FFT)."""
    t = _t(seconds)
    ir = _rng.standard_normal(len(t)) * np.exp(-t / (seconds / 4)) * level
    ir[0] = 1.0
    n = len(x) + len(ir)
    y = np.fft.irfft(np.fft.rfft(x, n) * np.fft.rfft(ir, n), n)[: len(x) + len(ir) // 2]
    return y


def _slow_clap(i):
    times = [0.0, 1.0, 1.95, 2.85, 3.7]
    return _room(_place(4.0, [(at, _clap(k), 1.0) for k, at in enumerate(times)]), 0.5, 0.35)


def _applause(i):
    r = np.random.default_rng(11)
    total = 3.6
    variants = [_clap(100 + k) for k in range(12)]
    hits = []
    for person in range(28):
        rate = 3.2 + 2.0 * r.random()
        at = r.random() * 0.35
        while at < total - 0.1:
            env = min(1.0, at / 0.4) * min(1.0, (total - at) / 1.2)
            hits.append((at, variants[r.integers(len(variants))], 0.35 * env))
            at += (1 / rate) * (0.85 + 0.3 * r.random())
    return _room(_place(total, hits), 0.4, 0.3)


def _mute_blip(i):
    a = _fade(_tone(880, 0.09, (1, 0.2)))
    b = _fade(_tone(587, 0.14, (1, 0.2)))
    return np.concatenate([a, _silence(0.03), b])


def _unmute_blip(i):
    a = _fade(_tone(587, 0.09, (1, 0.2)))
    b = _fade(_tone(880, 0.14, (1, 0.2)))
    return np.concatenate([a, _silence(0.03), b])


def _midi(n: float) -> float:
    return 440.0 * 2 ** ((n - 69) / 12)


def _hold_music(i):
    """A cheesy, seamless 8-bar bossa loop for "please hold" (~18 s)."""
    bpm = 104
    beat = 60 / bpm
    bar = 4 * beat
    total = 8 * bar
    out = np.zeros(int(total * REF_SR))

    def add(at: float, x: np.ndarray, g: float) -> None:     # wraps around: seamless loop
        a = int(at * REF_SR) % len(out)
        k = min(len(x), len(out) - a)
        out[a:a + k] += g * x[:k]
        if k < len(x):
            out[: len(x) - k] += g * x[k:]

    def rhodes(f: float, d: float) -> np.ndarray:
        t = _t(d)
        x = (np.sin(2 * np.pi * f * t) * np.exp(-t * 2.2) + 0.3 * np.sin(2 * np.pi * 2 * f * t) * np.exp(-t * 4)
             + 0.12 * np.sin(2 * np.pi * 7.1 * f * t) * np.exp(-t * 18))
        return x * _env(len(t), 0.004, 0.08)

    def bass(f: float, d: float) -> np.ndarray:
        t = _t(d)
        return (np.sin(2 * np.pi * f * t) + 0.25 * np.sin(4 * np.pi * f * t)) * np.exp(-t * 1.8) * _env(len(t), 0.01, 0.06)

    def flute(f: float, d: float) -> np.ndarray:
        t = _t(d)
        vib = 1 + 0.006 * np.sin(2 * np.pi * 5.2 * t) * np.clip(t / 0.25, 0, 1)
        ph = 2 * np.pi * np.cumsum(f * vib) / REF_SR
        breath = 0.04 * _smooth(_rng.standard_normal(len(t)), 4)
        return (np.sin(ph) + 0.12 * np.sin(2 * ph) + breath) * _env(len(t), 0.06, 0.12)

    #          root, chord tones (MIDI)
    chords = [(48, [64, 67, 71, 74]),   # Cmaj9
              (45, [64, 67, 72, 76]),   # Am7
              (50, [65, 69, 72, 76]),   # Dm9
              (43, [65, 69, 71, 74]),   # G13
              (52, [62, 67, 71, 74]),   # Em7
              (45, [61, 67, 69, 76]),   # A7
              (50, [65, 69, 72, 77]),   # Dm7
              (43, [65, 67, 71, 74])]   # G7
    melody = [76, 74, 72, 71, 72, 74, 76, 79, 77, 76, 74, 72, 74, 71, 72, 74,
              71, 72, 74, 76, 73, 76, 77, 76, 74, 72, 74, 77, 76, 74, 71, 67]
    for b, (root, tones) in enumerate(chords):
        t0 = b * bar
        add(t0, bass(_midi(root - 12), beat * 1.4), 0.55)
        add(t0 + 2.5 * beat, bass(_midi(root - 12 + 7), beat * 1.3), 0.45)
        for e in (0, 3, 6):                                   # bossa comping on 8ths 1, 4, 7
            for k, n in enumerate(tones):
                add(t0 + e * beat / 2 + 0.006 * k, rhodes(_midi(n), beat * 1.2), 0.16)
        for e in range(8):                                    # soft shaker
            sh = _smooth(_rng.standard_normal(int(0.05 * REF_SR)), 2) - _smooth(_rng.standard_normal(int(0.05 * REF_SR)), 9)
            add(t0 + e * beat / 2, sh * np.exp(-_t(0.05) * 70), 0.05 if e % 2 else 0.08)
        for q in range(4):
            n = melody[b * 4 + q]
            add(t0 + q * beat + 0.02, flute(_midi(n), beat * 0.95), 0.22)
    return out


# name -> (generator, base gap between repeats in seconds)
BUILTINS = {
    "Censor bleep": (_censor, 0.3),
    "Beep": (_beep, 0.75),
    "Double beep": (_double, 0.8),
    "Buzzer": (_buzzer, 0.6),
    "Siren": (_siren, 0.15),
    "Alarm clock": (_alarm, 0.5),
    "Chime": (_chime, 1.0),
    "Duck quack": (_duck, 0.5),
    "Airhorn": (_airhorn, 0.4),
    "Sad trombone": (_sad_trombone, 0.8),
    "Bonk": (_bonk, 0.5),
    "Boing": (_boing, 0.5),
    "Raspberry": (_raspberry, 0.6),
    "Slide whistle": (_slide_whistle, 0.5),
    "Slow clap": (_slow_clap, 1.0),
    "Applause": (_applause, 1.0),
    "Achievement": (_fanfare, 1.0),
    "Mute": (_mute_blip, 0.5),
    "Unmute": (_unmute_blip, 0.5),
    "Hold music": (_hold_music, 0.0),
}
# Funny sounds are rendered once and pitched up as anger rises (like files), instead of re-synthesized.
# Sound effects from Kenney's free packs (CC0, kenney.nl): sounds/_sfx-<slug>-<n>.ogg, a random variant each time.
SFX = {
    "Ding": "ding",
    "Glass ding": "glass-ding",
    "Bell hit": "bell",
    "Error buzz": "error",
    "Power up": "power-up",
    "Power down": "power-down",
    "Laser": "laser",
    "Zap": "zap",
    "Alert tones": "alert",
    "Metal clang": "clang",
    "Glass smash": "smash",
    "Punch": "punch",
    "Wood thud": "thud",
    "Tin can": "tin",
    "Fail jingle (8-bit)": "fail-8bit",
    "Fail jingle (sax)": "fail-sax",
    "Fail jingle (steel drum)": "fail-steel",
    "Fail jingle (pizzicato)": "fail-pizzi",
    "Win jingle (8-bit)": "win-8bit",
    "Win jingle (sax)": "win-sax",
}
SFX_FUNNY = ["Metal clang", "Glass smash", "Tin can", "Wood thud", "Fail jingle (8-bit)", "Fail jingle (sax)",
             "Fail jingle (steel drum)", "Fail jingle (pizzicato)"]
SFX_GAP = 0.4
FUNNY = ["Duck quack", "Airhorn", "Sad trombone", "Bonk", "Boing", "Raspberry", "Slide whistle", "Slow clap", "Applause"]
RANDOM_FUNNY = "Random funny"
HIDDEN = {"Achievement", "Mute", "Unmute", "Hold music"}
FILE_GAP = 0.4

# Spoken clips ship as sounds/_voice-<character>-<lang>-<group>-<n>.mp3. Groups: a0..a3 = alarm levels
# (calm -> desperate), rslur/rswear = reactions to a bad word, and situations: again, streak, night, calm,
# muted, hold. Files starting with "_" belong to the app and aren't listed as user sounds.
PERSONAS = [("std", "Standard"), ("mum", "Disappointed mum"), ("sport", "Sports commentator"),
            ("drill", "Drill sergeant"), ("zen", "Zen guide"), ("news", "News anchor"), ("robot", "Robot")]
PERSONA_NAMES = dict(PERSONAS)
RANDOM_PERSONA = "random"
VOICES = {
    "Voice: Swedish": ("sv", "a"),
    "Voice: English": ("en", "a"),
    "Voice reaction: Swedish": ("sv", "r"),
    "Voice reaction: English": ("en", "r"),
}
VOICE_GAP = 0.7


def _trim(x: np.ndarray, thresh: float = 0.02) -> np.ndarray:
    """Cut leading/trailing near-silence (TTS clips have some)."""
    idx = np.flatnonzero(np.abs(x) > thresh)
    if not len(idx):
        return x
    a = max(0, idx[0] - int(0.01 * REF_SR))
    b = min(len(x), idx[-1] + int(0.05 * REF_SR))
    return x[a:b]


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
        self._synth: dict[str, np.ndarray] = {}
        self._last_pick: dict[str, str] = {}
        self.persona = "std"       # voice character for spoken clips (or "random")

    def is_speech(self, name) -> bool:
        """Could this sound contain talking? (Whisper would transcribe it.) Built-in effects can't;
        voice lines, ready clips (instant replays) and your own sound files might."""
        if not isinstance(name, str):
            return True
        if name.startswith("@") or name in VOICES:
            return True
        return not (name in BUILTINS or name == RANDOM_FUNNY or name in SFX)

    def sfx_files(self, name: str) -> list[str]:
        prefix = f"_sfx-{SFX[name]}-"
        return sorted(p.name for p in self.folder.iterdir() if p.name.startswith(prefix) and p.suffix.lower() in AUDIO_EXTS)

    def sfx_names(self) -> list[str]:
        return [n for n in SFX if self.sfx_files(n)]

    def file_names(self) -> list[str]:
        return sorted(p.name for p in self.folder.iterdir()
                      if p.suffix.lower() in AUDIO_EXTS and not p.name.startswith("_"))

    def voice_files(self, lang: str, group: str, persona: str | None = None) -> list[str]:
        prefix = f"_voice-{persona or self.persona}-{lang}-{group}-"
        return sorted(p.name for p in self.folder.iterdir() if p.name.startswith(prefix) and p.suffix.lower() in AUDIO_EXTS)

    def personas(self) -> list[str]:
        """Characters whose clips are installed."""
        return [p for p, _ in PERSONAS if self.voice_files("sv", "a0", p) or self.voice_files("en", "a0", p)]

    def _voice_pick(self, lang: str, groups: list[str]) -> str | None:
        """A clip for the first group that has one; tries the chosen character, then Standard."""
        persona = self.persona
        if persona == RANDOM_PERSONA:
            have = self.personas()
            persona = self._pick("persona", have) if have else "std"
        for who in (persona, "std"):
            for g in groups:
                files = self.voice_files(lang, g, who)
                if files:
                    return self._pick(f"{who}-{lang}-{g}", files)
        return None

    def names(self) -> list[str]:
        voices = [n for n, (lang, g) in VOICES.items() if self.voice_files(lang, "a0", "std")]
        return ([n for n in BUILTINS if n not in HIDDEN] + self.sfx_names() + [RANDOM_FUNNY] + voices
                + self.file_names())

    def is_builtin(self, name: str) -> bool:
        return name in BUILTINS or name == RANDOM_FUNNY or name in VOICES or name in SFX

    def _pick(self, key: str, options: list[str]) -> str:
        """Random choice that avoids repeating the previous pick."""
        last = self._last_pick.get(key)
        choices = [o for o in options if o != last] or options
        pick = random.choice(choices)
        self._last_pick[key] = pick
        return pick

    def _voice(self, name: str, i: float, variant: str = "") -> tuple[np.ndarray, float] | None:
        lang, group = VOICES[name]
        if group == "a":
            level = min(3, int(i * 4))
            groups = [f"a{lv}" for lv in [level] + [l for l in (2, 1, 3, 0) if l != level]]   # nearby levels as fallback
        else:
            groups = ["rswear", "rslur"] if variant == "swear" else ["rslur"]
        f = self._voice_pick(lang, groups)
        if not f:
            return None
        return _trim(self._file_clip(f)), VOICE_GAP * (1 - 0.5 * i)

    def situation(self, group: str, lang: str) -> np.ndarray | None:
        """A spoken line for a situation (again, streak, night, calm, muted, hold) in the chosen character."""
        f = self._voice_pick(lang, [group])
        return _trim(self._file_clip(f)).astype(np.float32) if f else None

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

    def render(self, name: str, intensity: float, escalate: bool = True, variant: str = "") -> tuple[np.ndarray, float]:
        """Return (clip at REF_SR, gap before next repeat). Falls back to Beep."""
        i = max(0.0, min(1.0, intensity)) if escalate else 0.3
        if name == RANDOM_FUNNY:
            name = self._pick(RANDOM_FUNNY, FUNNY + [n for n in SFX_FUNNY if n in SFX and self.sfx_files(n)])
        if name in SFX:
            files = self.sfx_files(name)
            if files:
                try:
                    clip = self._file_clip(self._pick(f"sfx-{name}", files))
                    if escalate:
                        clip = resample(clip, REF_SR * (1 + 0.3 * i), REF_SR)
                    return clip.astype(np.float32), SFX_GAP * (1 - 0.5 * i)
                except Exception:
                    pass
            name = "Beep"
        if name.startswith("@"):                      # "@group:lang" = a spoken situation line
            group, _, lang = name[1:].partition(":")
            try:
                clip = self.situation(group, lang or "sv")
            except Exception:
                clip = None
            return (clip if clip is not None else np.zeros(1, np.float32)), 0.3
        if name in VOICES:
            try:
                got = self._voice(name, i, variant)
                if got:
                    return got[0].astype(np.float32), got[1]
            except Exception:
                pass
            name = "Beep"
        if name in FUNNY or name in ("Hold music", "Achievement", "Mute", "Unmute"):
            clip = self._synth.get(name)
            if clip is None:
                clip = self._synth[name] = normalize(BUILTINS[name][0](0)).astype(np.float32)
            if escalate and name in FUNNY:
                clip = resample(clip, REF_SR * (1 + 0.3 * i), REF_SR)
            return clip.astype(np.float32), BUILTINS[name][1] * (1 - 0.5 * i)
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
