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

# The speech engine's helper threads normally spin (burn CPU) for a while after each job, waiting for
# the next one. Measured: half the CPU time, no speed difference. Must be set before it loads.
os.environ.setdefault("KMP_BLOCKTIME", "0")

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
# With both languages, this small multilingual model decides each phrase's language (fast: ~0.25 s).
LANGID_REPO = "Systran/faster-whisper-base"
REPO_MB = {"KBLab/kb-whisper-base": 145, "KBLab/kb-whisper-small": 465,
           "Systran/faster-whisper-base": 145, "Systran/faster-whisper-small": 465}
SPEECH_SR = 16000

# Built-in lists, base64-encoded JSON so the source isn't a wall of slurs.
# "word" matches exactly, "root*" matches any word starting with root.
_BUILTIN = "eyJzbHVyc19lbiI6IFsibmlnZ2VyKiIsICJuaWdnYSoiLCAiZmFnZ290KiIsICJmYWciLCAiZmFncyIsICJmYWdneSIsICJyZXRhcmQqIiwgInRyYW5ueSIsICJ0cmFubmllcyIsICJjaGluayIsICJjaGlua3MiLCAic3BpYyIsICJzcGljcyIsICJraWtlIiwgImtpa2VzIiwgIndldGJhY2sqIiwgImJlYW5lcioiLCAiZ29vayIsICJnb29rcyIsICJwYWtpIiwgInBha2lzIiwgImR5a2UiLCAiZHlrZXMiLCAiY29vbiIsICJjb29ucyIsICJ0b3dlbGhlYWQqIiwgInJhZ2hlYWQqIiwgInNwYXoiLCAic3BhenoiLCAibmlnIiwgIm5pZ2xldCoiLCAiamlnYWJvbyoiLCAicG9yY2htb25rZXkqIiwgImRhcmtpZSoiLCAiZGFya3kiLCAiZ29sbGl3b2cqIiwgIndvZyIsICJ3b2dzIiwgInppcHBlcmhlYWQqIiwgInNsYW50ZXllKiIsICJzaGVtYWxlKiIsICJoZXNoZSIsICJsZXNibyoiLCAicG9vZnRlcioiLCAic3Bhc3RpYyoiLCAidGFyZCIsICJ0YXJkcyIsICJtb25nIiwgInJlZHNraW4qIiwgInNxdWF3KiIsICJpbmp1bioiLCAiZGFnbyIsICJkYWdvcyIsICJ3b3AiLCAid29wcyIsICJ5aWQiLCAieWlkcyIsICJoeW1pZSoiLCAiaGVlYiIsICJoZWVicyIsICJreWtlKiIsICJoYWxmYnJlZWQqIiwgInVuY2xldG9tKiIsICJob25reSoiXSwgInNsdXJzX3N2IjogWyJuZWdlcioiLCAibmVncmVyKiIsICJuZWdybyoiLCAic3ZhcnRpbmcqIiwgInN2YXJ0c2thbGwqIiwgImJsYXR0ZSoiLCAiYmxhdHRhcioiLCAiYsO2ZyoiLCAiZmpvbGwqIiwgIm1vbmdvIiwgIm1vbmdvbiIsICJtb25nb3QiLCAibW9uZ29zIiwgIm1vbmdvasOkdmVsIiwgIm1vbmdvbGlkKiIsICJlZnRlcmJsaXZlbiIsICJlZnRlcmJsaXZuYSIsICJlZnRlcmJsaXZldCIsICJjcHNrYWRhKiIsICJjcHNrYWRhZCoiLCAidGF0dGFyZSoiLCAiemlnZW5hcmrDpHZlbCoiLCAidHVya2rDpHZlbCoiLCAiaW52YW5kcmFyasOkdmVsKiIsICJsYXBwasOkdmVsKiIsICJob3J1bmdlKiIsICJzYW5kbmVnZXIqIiwgInN2YXJ0aXMqIiwgImJhYmJlIiwgImJhYmJlbiIsICJiYWJiYXIiLCAiYmFiYmFybmEiLCAiYmFiYmVqw6R2ZWwqIiwgImd1bGluZyoiLCAianVnZ2UqIiwgInRyYW5zYSIsICJ0cmFuc2FuIiwgInRyYW5zb3IiLCAidHJhbnNvcm5hIiwgInRyYW5zasOkdmVsKiIsICJob21vasOkdmVsKiIsICJqdWRlasOkdmVsKiIsICJtdXNsaW1qw6R2ZWwqIiwgImFyYWJlcmrDpHZlbCoiLCAiZmlubmrDpHZlbCoiLCAiemlnZ2UqIiwgInNwYXNzZSoiLCAic3Bhc3Rpc2sqIiwgImRhbXBpZyoiLCAiZGFtcGJhcm4qIl0sICJzd2VhcnNfZW4iOiBbImZ1Y2sqIiwgIm1vdGhlcmZ1Y2sqIiwgInNoaXQiLCAic2hpdHMiLCAic2hpdHR5IiwgInNoaXRoZWFkKiIsICJidWxsc2hpdCIsICJiaXRjaCoiLCAiY3VudCoiLCAiYXNzaG9sZSoiLCAiYmFzdGFyZCoiLCAiZGljayIsICJkaWNraGVhZCoiLCAicHVzc3kiLCAid2hvcmUqIiwgInNsdXQqIiwgInR3YXQqIiwgIndhbmtlcioiLCAicHJpY2siLCAicHJpY2tzIl0sICJzd2VhcnNfc3YiOiBbImrDpHZsYSIsICJqw6R2bGFyIiwgImrDpHZlbCIsICJqw6R2bGFzIiwgImhlbHZldGUqIiwgImZhbiIsICJmYWFuIiwgInNhdGFuIiwgImZpdHQqIiwgImt1ayIsICJrdWthciIsICJrdWtlbiIsICJrdWtodXZ1ZCoiLCAiaG9yYSIsICJob3JvciIsICJob3JhbiIsICJrbnVsbCoiLCAic2tpdCIsICJza2l0c3TDtnZlbCoiLCAiYXJzbGUqIiwgInLDtnZow6VsKiIsICJmaXR0asOkdmVsKiJdfQ=="


def builtin_lists() -> dict[str, list[str]]:
    return json.loads(base64.b64decode(_BUILTIN).decode("utf-8"))


# --------------------------------------------------------------------------- setup helpers
def models_for(languages: list[str], quality: str) -> list[tuple[str, str]]:
    return [(lang, MODELS[(lang, quality)]) for lang in languages if (lang, quality) in MODELS]


def required_repos(languages: list[str], quality: str) -> list[str]:
    repos = [r for _, r in models_for(languages, quality)]
    if len(languages) > 1 and LANGID_REPO not in repos:
        repos.append(LANGID_REPO)
    return repos


def download_size_mb(languages: list[str], quality: str, app_dir: Path | None = None) -> int:
    repos = required_repos(languages, quality)
    if app_dir is not None:
        repos = [r for r in repos if not model_present(app_dir, r)]
    return sum(REPO_MB.get(r, 145) for r in repos)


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


MODEL_FILES = ("config.json", "preprocessor_config.json", "model.bin", "tokenizer.json", "vocabulary.*")
HF = "https://huggingface.co"
_UA = {"User-Agent": "AngerManagement"}


def _fetch_json(url: str, timeout: float = 30) -> dict:
    import urllib.request
    with urllib.request.urlopen(urllib.request.Request(url, headers=_UA), timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def _download_file(url: str, dest: Path, tries: int = 6) -> None:
    """Stream url to dest (written as it arrives, so progress shows) and resume after a dropped connection."""
    import urllib.error
    import urllib.request
    part = dest.with_name(dest.name + ".part")
    for attempt in range(tries):
        have = part.stat().st_size if part.exists() else 0
        headers = dict(_UA, **({"Range": f"bytes={have}-"} if have else {}))
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=30) as r:
                if have and r.status != 206:      # server ignored the resume: start over
                    have = 0
                with part.open("ab" if have else "wb") as f:
                    while True:
                        chunk = r.read(1 << 20)
                        if not chunk:
                            break
                        f.write(chunk)
            part.replace(dest)
            return
        except urllib.error.HTTPError as e:
            if e.code == 416 and part.exists():   # already complete
                part.replace(dest)
                return
            if attempt == tries - 1 or (e.code < 500 and e.code not in (408, 429)):
                raise
        except (OSError, TimeoutError):
            if attempt == tries - 1:
                raise
        time.sleep(min(30, 2 * (attempt + 1)))


def _download_repo(app_dir: Path, repo: str) -> None:
    """Fetch the files faster-whisper needs into the usual cache layout (models--org--name/snapshots/<rev>)."""
    import fnmatch
    info = _fetch_json(f"{HF}/api/models/{repo}/revision/main")
    sha = info["sha"]
    names = [s["rfilename"] for s in info.get("siblings", [])
             if any(fnmatch.fnmatch(s["rfilename"], pat) for pat in MODEL_FILES)]
    if "model.bin" not in names:
        raise RuntimeError(f"{repo} has no model.bin")
    folder = _model_folder(app_dir, repo)
    snap = folder / "snapshots" / sha
    snap.mkdir(parents=True, exist_ok=True)
    # model.bin last: it's what marks the model as present
    for name in sorted(names, key=lambda n: n == "model.bin"):
        dest = snap / name
        if not dest.exists():
            _download_file(f"{HF}/{repo}/resolve/{sha}/{name}", dest)
    (folder / "refs").mkdir(exist_ok=True)
    (folder / "refs" / "main").write_text(sha)


def download_models(app_dir: Path, repos: list[str], log=None) -> None:
    for repo in repos:
        if model_present(app_dir, repo):
            continue
        try:
            _download_repo(app_dir, repo)
        except Exception as e:
            # Plan B: Hugging Face's own downloader (its fast "Xet" mode writes nothing until it's done,
            # so it's off: that way the progress shows).
            if log:
                log.warning("Model download of %s failed (%s), trying the Hugging Face downloader", repo, e)
            os.environ["HF_HUB_DISABLE_XET"] = "1"
            from faster_whisper.utils import download_model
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

    def find_spans(self, words: list[tuple[str, float, float]]) -> list[tuple[str, float, float]]:
        """Like find(), on Whisper's timed words: returns (hit, start_s, end_s)."""
        toks = []
        for text, a, b in words:
            for t in _TOKEN.findall(text.lower()):
                toks.append((t, a, b))
        hits = []
        for i, (w, a, b) in enumerate(toks):
            cands = [(w, b), (w.replace("-", ""), b), *[(x, b) for x in w.split("-")]]
            if i + 1 < len(toks):
                cands.append(((w + toks[i + 1][0]).replace("-", ""), toks[i + 1][2]))
            for c, end in cands:
                if c and self._match(c):
                    hits.append((c, a, end))
                    break
        return hits


# English swear words that are everyday words in Swedish ("sluta" = stop, "slutet" = the end,
# "prick" = dot, "fart" = speed). Ignored when the sentence is Swedish.
SV_FALSE_FRIENDS = ("slut", "prick", "fart")


def false_friend(word: str, lang: str) -> bool:
    return lang == "sv" and word.lower().startswith(SV_FALSE_FRIENDS)


_SWEARS: WordMatcher | None = None


def word_category(word: str) -> str:
    """'swear' for words from the swear-word lists, else 'slur' (built-in slurs and your own words)."""
    global _SWEARS
    if _SWEARS is None:
        lists = builtin_lists()
        _SWEARS = WordMatcher(lists.get("swears_sv", []) + lists.get("swears_en", []))
    return "swear" if _SWEARS._match(word.lower()) else "slur"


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
    """Feed it mic blocks; it calls on_hit(word, lang, span) from its own thread.

    Speed: while you talk, the phrase so far is transcribed every ~0.7 s ("partials"), so a word is
    usually caught about a second after you say it instead of after the sentence ends. Each hit
    comes with `span` = (first, last) mic sample index of the word, used to bleep it out of a
    delayed voice-chat stream, and to report a word only once across overlapping passes.
    """

    END_SILENCE = 0.35      # pause that ends a phrase
    MAX_PHRASE = 5.0        # longer phrases are cut (with 0.5 s overlap)
    PARTIAL_MIN = 0.8       # start partial passes once this much speech is buffered
    # CPU use: threads (peak cores at once) and how often to re-check a phrase while you're still talking
    # (each pass costs the same, however short the phrase; "low" only checks once you pause).
    CPU_MODES = {"low": (2, None), "balanced": (4, 1.5), "fast": (8, 0.6)}

    def __init__(self, app_dir: Path, languages: list[str], quality: str, matcher: WordMatcher, on_hit, log,
                 on_text=None, cpu: str = "balanced"):
        self.app_dir = app_dir
        self.languages = languages
        self.quality = quality
        self.matcher = matcher
        self.on_text = on_text      # callable(text, lang, hits, seconds) for the live transcript
        self.on_hit = on_hit        # callable(word, lang, span or None)
        self.log = log
        self.status = "loading"
        self.processed = 0
        self.avg_proc = 0.0
        self.cpu = cpu if cpu in self.CPU_MODES else "balanced"
        max_threads, self.partial_hop = self.CPU_MODES[self.cpu]
        self.threads = max(2, min(max_threads, (os.cpu_count() or 4) // 2))
        self._models: list[tuple[str, object]] = []
        self._q: queue.Queue = queue.Queue()
        self._stop = threading.Event()
        self._busy = False
        self.min_level_db = -100.0  # quieter sounds never start/continue a phrase (keyboard...)
        self._resampler: Resampler | None = None
        self._src_sr = 44100.0
        # segmenter state
        self._pre: deque[tuple[np.ndarray, int]] = deque()
        self._pre_len = 0
        self._buf: list[np.ndarray] = []
        self._buf_len = 0
        self._buf_idx = 0           # mic sample index where the buffer starts
        self._silence = 0.0
        self._voiced = 0.0
        self._since_partial = 0.0
        self.enqueued = 0
        # language choice with both languages on
        self._langid = None             # model that decides each phrase's language (both languages on)
        self._phrase_id = 0
        self._phrase_lang: dict[int, str] = {}
        self._last_lang: str | None = None
        # words already reported: (word, start_idx, end_idx, time)
        self._reported: deque[tuple[str, int, int, float]] = deque(maxlen=64)
        self._thread = threading.Thread(target=self._run, daemon=True, name="slur-detector")

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._q.put(None)

    @property
    def primary(self) -> str:
        return "sv" if "sv" in self.languages else self.languages[0]

    # ---- segmenter (called from the audio worker thread)
    def feed(self, block: np.ndarray, sr: float, level_db: float, noise_floor: float, gated: bool = False,
             idx: int | None = None) -> None:
        """gated=True: our own bleep/alarm is playing on the speakers. That audio is replaced by
        silence, or Whisper would "hear" words in the beep and set off another bleep (feedback loop).
        idx: mic sample index of the block's first sample (for word positions)."""
        if self.status != "ready":
            return
        if self._resampler is None or self._src_sr != sr:
            self._resampler, self._src_sr = Resampler(sr, SPEECH_SR), sr
        if idx is None:
            idx = getattr(self, "_auto_idx", 0)
        self._auto_idx = idx + len(block)
        x = self._resampler.process(block)
        if gated:
            x = np.zeros_like(x)
        dur = len(x) / SPEECH_SR
        speaking = not gated and level_db > noise_floor + 10 and level_db > -60 and level_db > self.min_level_db

        if not self._buf:
            self._pre.append((x, idx))
            self._pre_len += len(x)
            while self._pre_len > 0.3 * SPEECH_SR and len(self._pre) > 1:
                self._pre_len -= len(self._pre.popleft()[0])
            if speaking:
                self._buf = [a for a, _ in self._pre]
                self._buf_idx = self._pre[0][1]
                self._phrase_id += 1
                self._buf_len = self._pre_len
                self._pre.clear()
                self._pre_len = 0
                self._silence, self._voiced, self._since_partial = 0.0, dur, 0.0
            return

        self._buf.append(x)
        self._buf_len += len(x)
        self._since_partial += dur
        if speaking:
            self._silence = 0.0
            self._voiced += dur
        else:
            self._silence += dur
        length = self._buf_len / SPEECH_SR
        if self._silence >= self.END_SILENCE or length >= self.MAX_PHRASE:
            audio = np.concatenate(self._buf)
            start_idx = self._buf_idx
            keep_tail = length >= self.MAX_PHRASE and self._silence < self.END_SILENCE
            self._buf, self._buf_len = [], 0
            if keep_tail:  # cut mid-speech: carry 0.5 s over so a word on the boundary isn't lost
                tail = audio[-int(0.5 * SPEECH_SR):]
                self._buf, self._buf_len = [tail], len(tail)
                self._buf_idx = start_idx + int((len(audio) - len(tail)) * self._src_sr / SPEECH_SR)
            if self._voiced >= 0.25:
                self._q.put(("final", audio, start_idx, self._phrase_id))
                self.enqueued += 1
            self._voiced = 0.0
            self._since_partial = 0.0
            return
        # Partial pass on the phrase so far, only when the recognizer is idle (never queues up).
        if self.partial_hop is None:
            return
        hop = max(self.partial_hop, 1.3 * self.avg_proc)
        if (self._voiced >= self.PARTIAL_MIN and self._since_partial >= hop and not self._busy and self._q.empty()):
            self._since_partial = 0.0
            self._q.put(("partial", np.concatenate(self._buf), self._buf_idx, self._phrase_id))

    # ---- transcription thread
    def _pick_model(self, audio: np.ndarray, pid: int):
        """Which language is this phrase in? With both languages on, a small multilingual model decides
        once per phrase, leaning towards Swedish. (The English model on Swedish speech guesses English
        words: "jävla" -> "fucking".)"""
        if len(self._models) == 1:
            return self._models[0]
        models = dict(self._models)
        lang = self._phrase_lang.get(pid)
        if lang is None:
            if len(audio) < 0.6 * SPEECH_SR:     # too short to judge
                lang = self._last_lang or self.primary
            else:
                try:
                    _, _, probs = self._langid.detect_language(audio)
                    p = dict(probs)
                    p_sv = p.get("sv", 0) + p.get("no", 0) + p.get("nn", 0) + p.get("da", 0)
                    p_en = p.get("en", 0)
                    lang = "en" if (p_en > 0.6 and p_en > 2 * p_sv) else "sv"
                except Exception:
                    self.log.exception("Language detection failed")
                    lang = self.primary
                self._phrase_lang[pid] = lang
                for old in [k for k in self._phrase_lang if k < pid - 8]:
                    del self._phrase_lang[old]
            self._last_lang = lang
        if lang not in models:
            lang = self.primary
        return lang, models[lang]

    def _is_new(self, word: str, span: tuple[int, int] | None) -> bool:
        """Skip a word already reported from an overlapping pass (partial -> final, phrase overlap)."""
        now = time.monotonic()
        for w, a, b, t in self._reported:
            if w != word:
                continue
            if span is None or a < 0:
                if now - t < 2.0:
                    return False
            else:
                # The same word from another pass overlaps itself; the same word said again right after
                # ("fan fan fan") sits next to it and must count again.
                overlap = min(span[1], b) - max(span[0], a)
                shorter = max(1, min(span[1] - span[0], b - a))
                if overlap >= 0.4 * shorter:
                    return False
        self._reported.append((word, span[0] if span else -1, span[1] if span else -1, now))
        return True

    def _run(self) -> None:
        try:
            from faster_whisper import WhisperModel

            loaded = {}
            for lang, repo in models_for(self.languages, self.quality):
                m = WhisperModel(repo, device="cpu", compute_type="int8", cpu_threads=self.threads,
                                 download_root=str(models_dir(self.app_dir)), local_files_only=True)
                self._models.append((lang, m))
                loaded[repo] = m
            if len(self._models) > 1:
                self._langid = loaded.get(LANGID_REPO) or WhisperModel(
                    LANGID_REPO, device="cpu", compute_type="int8", cpu_threads=self.threads,
                    download_root=str(models_dir(self.app_dir)), local_files_only=True)
            self.status = "ready"
            self.log.info("Slur detector ready: %s, %s, %s CPU use, %d threads",
                          "+".join(self.languages), self.quality, self.cpu, self.threads)
        except Exception as e:
            self.status = f"error: {e}"
            self.log.exception("Slur detector failed to load")
            return

        while not self._stop.is_set():
            item = self._q.get()
            if item is None:
                break
            kind, audio, start_idx, pid = item
            if kind == "partial" and not self._q.empty():
                continue        # stale: newer audio is already waiting
            self._busy = True
            try:
                self._process(kind == "final", audio, start_idx, pid)
            finally:
                self._busy = False

    def _process(self, final: bool, audio: np.ndarray, start_idx: int, pid: int = 0) -> None:
        t0 = time.perf_counter()
        lang, model = self._pick_model(audio, pid)
        text, words = "", []
        try:
            segs, _ = model.transcribe(audio, language=lang, beam_size=1, condition_on_previous_text=False,
                                       word_timestamps=True, vad_filter=False)
            # Skip segments Whisper itself thinks are noise or made up (it invents words in hums and beeps).
            kept = [s for s in segs if s.no_speech_prob < 0.6 and s.avg_logprob > -1.2]
            text = re.sub(r"<\|[^|>]*\|>", "", " ".join(s.text.strip() for s in kept)).strip()
            for s in kept:
                words += [(w.word, w.start, w.end) for w in (s.words or [])]
        except Exception:
            self.log.exception("Transcription failed")
        ratio = self._src_sr
        if words:
            found = [(h, (start_idx + int(a * ratio), start_idx + int(b * ratio))) for h, a, b in self.matcher.find_spans(words)]
        else:
            found = [(h, None) for h in self.matcher.find(text)]
        found = [(h, sp) for h, sp in found if not false_friend(h, lang)]
        dt = time.perf_counter() - t0
        self.processed += 1
        self.avg_proc = dt if self.processed == 1 else 0.85 * self.avg_proc + 0.15 * dt
        if final and self.on_text is not None and text:
            try:
                self.on_text(text, lang, [w for w, _ in found], dt)
            except Exception:
                self.log.exception("on_text failed")
        for word, span in found:
            if not self._is_new(word, span):
                continue
            try:
                self.on_hit(word, lang, span)
            except Exception:
                self.log.exception("on_hit failed")
