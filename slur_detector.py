"""
Optional slur detection (Swedish and/or English) using Whisper via faster-whisper.

Runs on the CPU only (never the graphics card) and only does work while you're
talking: speech is cut into phrases at pauses, and each phrase is transcribed
once. Transcripts are checked against word lists and then thrown away - they
are never logged or saved.

Swedish uses KBLab's kb-whisper (National Library of Sweden), English uses
OpenAI Whisper. "Both" runs one of each per phrase.
"""

from __future__ import annotations

import base64
import importlib.util
import json
import os
import queue
import re
import subprocess
import sys
import threading
import time
from collections import deque
from pathlib import Path

import numpy as np

from audio_io import Resampler

os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")
os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")
import logging as _logging

_logging.getLogger("faster_whisper").setLevel(_logging.WARNING)

LANGUAGES = {"sv": "Swedish", "en": "English"}
MODELS = {
    ("sv", "light"): "KBLab/kb-whisper-base",
    ("sv", "accurate"): "KBLab/kb-whisper-small",
    ("en", "light"): "Systran/faster-whisper-base",
    ("en", "accurate"): "Systran/faster-whisper-small",
}
MODEL_MB = {"light": 145, "accurate": 465}
SPEECH_SR = 16000

# Built-in lists, base64-encoded JSON so the source isn't a wall of slurs.
# "word" matches exactly, "root*" matches any word starting with root.
_BUILTIN = "eyJzbHVyc19lbiI6IFsibmlnZ2VyKiIsICJuaWdnYSoiLCAiZmFnZ290KiIsICJmYWciLCAiZmFncyIsICJmYWdneSIsICJyZXRhcmQqIiwgInRyYW5ueSIsICJ0cmFubmllcyIsICJjaGluayIsICJjaGlua3MiLCAic3BpYyIsICJzcGljcyIsICJraWtlIiwgImtpa2VzIiwgIndldGJhY2sqIiwgImJlYW5lcioiLCAiZ29vayIsICJnb29rcyIsICJwYWtpIiwgInBha2lzIiwgImR5a2UiLCAiZHlrZXMiLCAiY29vbiIsICJjb29ucyIsICJ0b3dlbGhlYWQqIiwgInJhZ2hlYWQqIiwgInNwYXoiLCAic3BhenoiLCAibmlnIiwgIm5pZ2xldCoiLCAiamlnYWJvbyoiLCAicG9yY2htb25rZXkqIiwgImRhcmtpZSoiLCAiZGFya3kiLCAiZ29sbGl3b2cqIiwgIndvZyIsICJ3b2dzIiwgInppcHBlcmhlYWQqIiwgInNsYW50ZXllKiIsICJzaGVtYWxlKiIsICJoZXNoZSIsICJsZXNibyoiLCAicG9vZnRlcioiLCAic3Bhc3RpYyoiLCAidGFyZCIsICJ0YXJkcyIsICJtb25nIiwgInJlZHNraW4qIiwgInNxdWF3KiIsICJpbmp1bioiLCAiZGFnbyIsICJkYWdvcyIsICJ3b3AiLCAid29wcyIsICJ5aWQiLCAieWlkcyIsICJoeW1pZSoiLCAiaGVlYiIsICJoZWVicyIsICJreWtlKiIsICJoYWxmYnJlZWQqIiwgInVuY2xldG9tKiIsICJob25reSoiXSwgInNsdXJzX3N2IjogWyJuZWdlcioiLCAibmVncmVyKiIsICJuZWdybyoiLCAic3ZhcnRpbmcqIiwgInN2YXJ0c2thbGwqIiwgImJsYXR0ZSoiLCAiYmxhdHRhcioiLCAiYsO2ZyoiLCAiZmpvbGwqIiwgIm1vbmdvIiwgIm1vbmdvbiIsICJtb25nb3QiLCAibW9uZ29zIiwgIm1vbmdvasOkdmVsIiwgIm1vbmdvbGlkKiIsICJlZnRlcmJsaXZlbiIsICJlZnRlcmJsaXZuYSIsICJlZnRlcmJsaXZldCIsICJjcHNrYWRhKiIsICJjcHNrYWRhZCoiLCAidGF0dGFyZSoiLCAiemlnZW5hcmrDpHZlbCoiLCAidHVya2rDpHZlbCoiLCAiaW52YW5kcmFyasOkdmVsKiIsICJsYXBwasOkdmVsKiIsICJob3J1bmdlKiIsICJzYW5kbmVnZXIqIiwgInN2YXJ0aXMqIiwgImJhYmJlIiwgImJhYmJlbiIsICJiYWJiYXIiLCAiYmFiYmFybmEiLCAiYmFiYmVqw6R2ZWwqIiwgImd1bGluZyoiLCAianVnZ2UqIiwgInRyYW5zYSIsICJ0cmFuc2FuIiwgInRyYW5zb3IiLCAidHJhbnNvcm5hIiwgInRyYW5zasOkdmVsKiIsICJob21vasOkdmVsKiIsICJqdWRlasOkdmVsKiIsICJtdXNsaW1qw6R2ZWwqIiwgImFyYWJlcmrDpHZlbCoiLCAiZmlubmrDpHZlbCoiLCAiemlnZ2UqIiwgInNwYXNzZSoiLCAic3Bhc3Rpc2sqIiwgImRhbXBpZyoiLCAiZGFtcGJhcm4qIl0sICJzd2VhcnNfZW4iOiBbImZ1Y2sqIiwgIm1vdGhlcmZ1Y2sqIiwgInNoaXQiLCAic2hpdHMiLCAic2hpdHR5IiwgInNoaXRoZWFkKiIsICJidWxsc2hpdCIsICJiaXRjaCoiLCAiY3VudCoiLCAiYXNzaG9sZSoiLCAiYmFzdGFyZCoiLCAiZGljayIsICJkaWNraGVhZCoiLCAicHVzc3kiLCAid2hvcmUqIiwgInNsdXQqIiwgInR3YXQqIiwgIndhbmtlcioiLCAicHJpY2siLCAicHJpY2tzIl0sICJzd2VhcnNfc3YiOiBbImrDpHZsYSIsICJqw6R2bGFyIiwgImrDpHZlbCIsICJqw6R2bGFzIiwgImhlbHZldGUqIiwgImZhbiIsICJmYWFuIiwgInNhdGFuIiwgImZpdHQqIiwgImt1ayIsICJrdWthciIsICJrdWtlbiIsICJrdWtodXZ1ZCoiLCAiaG9yYSIsICJob3JvciIsICJob3JhbiIsICJrbnVsbCoiLCAic2tpdCIsICJza2l0c3TDtnZlbCoiLCAiYXJzbGUqIiwgInLDtnZow6VsKiIsICJmaXR0asOkdmVsKiJdfQ=="


def builtin_lists() -> dict[str, list[str]]:
    return json.loads(base64.b64decode(_BUILTIN).decode("utf-8"))


# --------------------------------------------------------------------------- setup helpers
def models_for(languages: list[str], quality: str) -> list[tuple[str, str]]:
    return [(lang, MODELS[(lang, quality)]) for lang in languages if (lang, quality) in MODELS]


def download_size_mb(languages: list[str], quality: str) -> int:
    return MODEL_MB.get(quality, 145) * len(languages)


def speech_deps_installed() -> bool:
    return importlib.util.find_spec("faster_whisper") is not None


def install_speech_deps(app_dir: Path) -> tuple[bool, str]:
    """pip-install the speech packages into this app's environment (~150 MB)."""
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    py = Path(sys.executable)
    if py.name.lower() == "pythonw.exe" and (py.parent / "python.exe").exists():
        py = py.parent / "python.exe"
    r = subprocess.run(
        [str(py), "-m", "pip", "install", "--disable-pip-version-check", "-q", "-r",
         str(app_dir / "requirements-speech.txt")],
        capture_output=True, text=True, creationflags=flags,
    )
    importlib.invalidate_caches()
    if r.returncode == 0:
        # Tells run.bat to keep these packages installed/updated after app updates.
        venv = Path(sys.prefix)
        try:
            (venv / "speech.enabled").write_text("1")
            (venv / "speech.installed").write_bytes((app_dir / "requirements-speech.txt").read_bytes())
        except OSError:
            pass
    return r.returncode == 0, (r.stdout + r.stderr)[-2000:]


def models_dir(app_dir: Path) -> Path:
    return app_dir / "models"


def _model_folder(app_dir: Path, repo: str) -> Path:
    return models_dir(app_dir) / ("models--" + repo.replace("/", "--"))


def model_present(app_dir: Path, repo: str) -> bool:
    return any(_model_folder(app_dir, repo).glob("snapshots/*/model.bin"))


def folder_size_mb(path: Path) -> float:
    total = 0
    for root, _, files in os.walk(path):
        for f in files:
            try:
                total += os.path.getsize(os.path.join(root, f))
            except OSError:
                pass
    return total / 1e6


def download_models(app_dir: Path, repos: list[str]) -> None:
    from faster_whisper.utils import download_model

    for repo in repos:
        if not model_present(app_dir, repo):
            download_model(repo, cache_dir=str(models_dir(app_dir)))


# --------------------------------------------------------------------------- word matching
_TOKEN = re.compile(r"[^\W_]+(?:-[^\W_]+)*", re.UNICODE)


def mask(word: str) -> str:
    return word if len(word) <= 2 else word[0] + "*" * (len(word) - 2) + word[-1]


class WordMatcher:
    def __init__(self, entries: list[str]):
        self.exact: set[str] = set()
        prefixes = set()
        for e in entries:
            e = e.strip().lower()
            if not e:
                continue
            if e.endswith("*"):
                prefixes.add(e[:-1])
            else:
                self.exact.add(e)
        self.prefixes = tuple(sorted(prefixes))

    def _match(self, tok: str) -> bool:
        return tok in self.exact or (bool(self.prefixes) and tok.startswith(self.prefixes))

    def find(self, text: str) -> list[str]:
        words = [w.lower() for w in _TOKEN.findall(text)]
        hits = []
        for i, w in enumerate(words):
            cands = [w, w.replace("-", ""), *w.split("-")]
            if i + 1 < len(words):  # "svart skalle" -> "svartskalle" (checked last)
                cands.append((w + words[i + 1]).replace("-", ""))
            for c in cands:
                if c and self._match(c):
                    hits.append(c)
                    break
        return hits


# --------------------------------------------------------------------------- word pools
POOLS = [
    ("slurs_sv", "Slurs - Swedish"),
    ("slurs_en", "Slurs - English"),
    ("swears_sv", "Swear words - Swedish"),
    ("swears_en", "Swear words - English"),
    ("custom", "My words"),
]
POOL_NAMES = dict(POOLS)
WORD_FILE = "blocked_words.txt"
WORD_FILE_HEADER = (
    "# Extra words for the slur filter, one per line. (Slurs tab -> Word list edits this for you.)\n"
    "#   word     matches that exact word\n"
    "#   root*    matches any word starting with root (e.g. idiot* matches idioten)\n"
    "#   -word    turns a word off (built-in or your own), use the exact spelling\n"
)


def default_pools(languages: list[str], include_swears: bool) -> dict[str, bool]:
    """Pools that are on unless the user says otherwise: the recognized languages' slurs (+ swears)."""
    return {
        "slurs_sv": "sv" in languages,
        "slurs_en": "en" in languages,
        "swears_sv": include_swears and "sv" in languages,
        "swears_en": include_swears and "en" in languages,
        "custom": True,
    }


def effective_pools(languages: list[str], include_swears: bool, overrides: dict | None = None) -> dict[str, bool]:
    pools = default_pools(languages, include_swears)
    for k, v in (overrides or {}).items():
        if k in pools:
            pools[k] = bool(v)
    return pools


def read_word_file(app_dir: Path) -> tuple[list[str], set[str]]:
    """Return (custom words, words turned off). Creates the file if missing."""
    path = app_dir / WORD_FILE
    if not path.exists():
        path.write_text(WORD_FILE_HEADER, encoding="utf-8")
    custom: list[str] = []
    removed: set[str] = set()
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.split("#", 1)[0].strip().lower()
        if line.startswith("-"):
            if line[1:].strip():
                removed.add(line[1:].strip())
        elif line and line not in custom:
            custom.append(line)
    return custom, removed


def write_word_file(app_dir: Path, custom: list[str], removed: set[str]) -> None:
    lines = [WORD_FILE_HEADER.rstrip("\n"), ""]
    lines += list(custom)
    if removed:
        lines += ["", "# Turned off:"] + [f"-{w}" for w in sorted(removed)]
    path = app_dir / WORD_FILE
    tmp = path.with_name(path.name + ".new")
    tmp.write_text("\n".join(lines) + "\n", encoding="utf-8")
    tmp.replace(path)


def all_words(app_dir: Path) -> list[tuple[str, str]]:
    """Every known word as (pool, entry), built-in pools first."""
    out = [(pool, w) for pool, words in builtin_lists().items() for w in words]
    custom, _ = read_word_file(app_dir)
    return out + [("custom", w) for w in custom]


def active_entries(app_dir: Path, pools: dict[str, bool]) -> list[str]:
    _, removed = read_word_file(app_dir)
    return [w for pool, w in all_words(app_dir) if pools.get(pool) and w.lower() not in removed]


def build_matcher(app_dir: Path, languages: list[str], include_swears: bool, overrides: dict | None = None) -> WordMatcher:
    return WordMatcher(active_entries(app_dir, effective_pools(languages, include_swears, overrides)))


# --------------------------------------------------------------------------- detector
class SlurDetector:
    """Feed it mic blocks; it calls on_hit(word, lang) from its own thread."""

    def __init__(self, app_dir: Path, languages: list[str], quality: str, matcher: WordMatcher, on_hit, log,
                 on_text=None):
        self.app_dir = app_dir
        self.languages = languages
        self.quality = quality
        self.matcher = matcher
        self.on_text = on_text      # callable(text, lang, hits, seconds) for the live transcript
        self.on_hit = on_hit
        self.log = log
        self.status = "loading"
        self.processed = 0
        self.avg_proc = 0.0
        self.threads = max(2, min(4, (os.cpu_count() or 4) // 4))
        self._models: list[tuple[str, object]] = []
        self._q: queue.Queue = queue.Queue()
        self._stop = threading.Event()
        self._resampler: Resampler | None = None
        self._src_sr = None
        # segmenter state
        self._pre: deque[np.ndarray] = deque()
        self._pre_len = 0
        self._buf: list[np.ndarray] = []
        self._buf_len = 0
        self._silence = 0.0
        self._voiced = 0.0
        self._last_hits: set[str] = set()
        self.enqueued = 0
        self._prev_continued = False
        self._thread = threading.Thread(target=self._run, daemon=True, name="slur-detector")

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._q.put(None)

    # ---- segmenter (called from the audio worker thread)
    def feed(self, block: np.ndarray, sr: float, level_db: float, noise_floor: float, gated: bool = False) -> None:
        """gated=True: our own bleep/alarm is playing on the speakers. That audio is replaced by
        silence, or Whisper would "hear" words in the beep and set off another bleep (feedback loop)."""
        if self.status != "ready":
            return
        if self._resampler is None or self._src_sr != sr:
            self._resampler, self._src_sr = Resampler(sr, SPEECH_SR), sr
        x = self._resampler.process(block)
        if gated:
            x = np.zeros_like(x)
        dur = len(x) / SPEECH_SR
        speaking = not gated and level_db > noise_floor + 10 and level_db > -60

        if not self._buf:
            self._pre.append(x)
            self._pre_len += len(x)
            while self._pre_len > 0.3 * SPEECH_SR and len(self._pre) > 1:
                self._pre_len -= len(self._pre.popleft())
            if speaking:
                self._buf = list(self._pre)
                self._buf_len = self._pre_len
                self._pre.clear()
                self._pre_len = 0
                self._silence, self._voiced = 0.0, dur
            return

        self._buf.append(x)
        self._buf_len += len(x)
        if speaking:
            self._silence = 0.0
            self._voiced += dur
        else:
            self._silence += dur
        length = self._buf_len / SPEECH_SR
        if self._silence >= 0.5 or length >= 6.0:
            audio = np.concatenate(self._buf)
            keep_tail = length >= 6.0 and self._silence < 0.5
            self._buf, self._buf_len = [], 0
            if keep_tail:  # cut mid-speech: carry 0.5 s over so a word on the boundary isn't lost
                tail = audio[-int(0.5 * SPEECH_SR):]
                self._buf, self._buf_len = [tail], len(tail)
            if self._voiced < 0.25:
                keep_tail = False
            if self._voiced >= 0.25:
                if self._q.qsize() >= 3:
                    try:
                        self._q.get_nowait()
                        self.log.warning("Slur detector falling behind; skipped a phrase")
                    except queue.Empty:
                        pass
                self._q.put((audio, keep_tail))
                self.enqueued += 1
            self._voiced = 0.0

    # ---- transcription thread
    def _pick_model(self, audio: np.ndarray):
        """With both languages on, ask the multilingual (English) model which language the phrase is in
        and transcribe it only with that language's model. Running the English model on Swedish
        speech makes it guess English words ("jävla" -> "fucking")."""
        if len(self._models) == 1:
            return self._models[0]
        models = dict(self._models)
        try:
            _, _, probs = models["en"].detect_language(audio)
            p = dict(probs)
            p_sv = p.get("sv", 0) + p.get("no", 0) + p.get("nn", 0) + p.get("da", 0)
            p_en = p.get("en", 0)
            lang = "sv" if p_sv >= p_en else "en"
        except Exception:
            self.log.exception("Language detection failed")
            lang = self.languages[0]
        return lang, models[lang]

    def _run(self) -> None:
        try:
            from faster_whisper import WhisperModel

            for lang, repo in models_for(self.languages, self.quality):
                m = WhisperModel(repo, device="cpu", compute_type="int8", cpu_threads=self.threads,
                                 download_root=str(models_dir(self.app_dir)), local_files_only=True)
                self._models.append((lang, m))
            self.status = "ready"
            self.log.info("Slur detector ready: %s, %s, %d CPU threads",
                          "+".join(self.languages), self.quality, self.threads)
        except Exception as e:
            self.status = f"error: {e}"
            self.log.exception("Slur detector failed to load")
            return

        while not self._stop.is_set():
            item = self._q.get()
            if item is None:
                break
            audio, continues = item
            t0 = time.perf_counter()
            found: list[tuple[str, str]] = []
            lang, model = self._pick_model(audio)
            text = ""
            try:
                segs, _ = model.transcribe(audio, language=lang, beam_size=1, condition_on_previous_text=False,
                                           without_timestamps=True, vad_filter=False)
                # Skip segments Whisper itself thinks are noise or made up (it invents words in hums and beeps).
                text = " ".join(s.text.strip() for s in segs if s.no_speech_prob < 0.6 and s.avg_logprob > -1.2)
                text = re.sub(r"<\|[^|>]*\|>", "", text).strip()   # e.g. "<|nospeech|>" from kb-whisper
            except Exception:
                self.log.exception("Transcription failed")
            found = [(w, lang) for w in self.matcher.find(text)]
            dt = time.perf_counter() - t0
            if self.on_text is not None and text.strip():
                try:
                    self.on_text(text.strip(), lang, [w for w, _ in found], dt)
                except Exception:
                    self.log.exception("on_text failed")
            self.processed += 1
            self.avg_proc = dt if self.processed == 1 else 0.9 * self.avg_proc + 0.1 * dt

            reported = set()
            for word, lang in found:
                # Same word from both models, or repeated by the 0.5 s overlap
                # with the previous phrase: report once.
                if word in reported or (self._prev_continued and word in self._last_hits):
                    continue
                reported.add(word)
                try:
                    self.on_hit(word, lang)
                except Exception:
                    self.log.exception("on_hit failed")
            self._last_hits = {w for w, _ in found}
            self._prev_continued = continues
