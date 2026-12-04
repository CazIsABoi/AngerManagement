"""
Anger Management - listens to your microphone and beeps at you when you sound angry.
Optionally catches slurs (Swedish/English) and bleeps them into a virtual mic.

Run:  run.bat   (or  .venv\\Scripts\\python app.py)
"""

from __future__ import annotations

import copy
import json
import math
import os
import queue
import random
import re
import shutil
import tempfile
import zipfile
import subprocess
import sys
import threading
import time
import tkinter as tk
import webbrowser
from collections import deque
from datetime import datetime
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

import numpy as np

from anger_detector import AngerAnalyzer, Baseline, Reading
from audio_io import DEFAULT_DEVICE, AudioEngine, find_device, guess_virtual_cable, list_devices
from logbook import EventLog, fmt_duration, setup_logging
import sounds as snd
from sounds import PERSONAS, RANDOM_PERSONA, REF_SR, SoundLibrary, resample
import challenges as ch_mod
import fun
import hotkeys
import overlay as ov_mod
import wrapped
import slur_detector as sd_mod
import updater
from word_editor import WordListWindow
from version import UPDATE_BRANCH, UPDATE_REPO, VERSION

APP_DIR = Path(__file__).resolve().parent
SETTINGS_PATH = APP_DIR / "settings.json"
LOG_DIR = APP_DIR / "logs"
CALIBRATION_SECONDS = 8
GATE_OFF = -74.5        # minimum-loudness slider at (or below) this = off
TYPING_SECONDS = 6
HISTORY_SECONDS = 30
HYSTERESIS = 8.0
GATE_TAIL = 0.30
OFF = "Off"
VB_CABLE_URL = "https://vb-audio.com/Cable/"
FLASH_RED = "#5a1a1e"
GOLD = "#e0b341"
# Settings that belong to this computer or person and are never replaced by an imported settings file.
LOCAL_KEYS = {"device", "speaker_device", "vmic_device", "vmic_enabled", "geometry", "setup_done",
              "last_update_check", "settings_version", "baseline", "fun", "overlay_pos"}

DEFAULTS = {
    "setup_done": False,
    "threshold": 65.0,
    "calm_seconds": 2.0,
    "min_level_db": -75.0,
    "device": DEFAULT_DEVICE,
    "speaker_device": DEFAULT_DEVICE,
    "sound": "Beep",
    "volume": 60,
    "escalate": True,
    "gate": True,
    "anger_to_speakers": True,
    "anger_to_vmic": False,
    "vmic_enabled": False,
    "vmic_device": "",
    "slur_enabled": False,
    "slur_languages": ["sv"],
    "slur_quality": "light",
    "slur_swears": False,
    "slur_bleep": True,
    "slur_to_vmic": True,
    "slur_to_speakers": True,
    "slur_sound": "Censor bleep",
    "slur_triggers_alarm": False,
    "always_on_top": False,
    "geometry": "",
    "baseline": {},
    "last_update_check": 0,
    "word_pools": {},
    "anger_effect": "off",
    "slur_effect": "off",
    "slur_effect_seconds": 5.0,
    "voice_persona": "std",
    "voice_lang": "sv",
    "situational": True,
    "calm_reaction": "off",
    "timeout_enabled": False,
    "timeout_seconds": 6.0,
    "timeout_swears": False,
    "hold_music": False,
    "censor_delay": 0.0,
    "soundboard_enabled": False,
    "soundboard_mod": "ctrl+alt",
    "soundboard": [""] * 9,
    "soundboard_to_vmic": True,
    "soundboard_to_speakers": True,
    "replay_enabled": False,
    "replay_style": "slowmo",
    "replay_censor": True,
    "replay_intro": "voice",
    "replay_when": "always",
    "cpu_use": "balanced",
    "replay_censor_sound": "Tone (fits the word)",
    "apology": False,
    "chaos_enabled": False,
    "chaos_freq": "some",
    "overlay_enabled": False,
    "overlay_locked": False,
    "overlay_pos": "",
    "shake_window": True,
    "flash_window": True,
    "jar_enabled": True,
    "jar_fine_word": 5.0,
    "jar_fine_anger": 0.0,
    "jar_currency": "kr",
    "achievement_sound": True,
    "achievement_to_vmic": False,
    "fun": {},
    "settings_version": 3,
}
EFFECTS = [("off", "Off"), ("chipmunk", "Chipmunk"), ("demon", "Demon"), ("robot", "Robot"), ("echo", "Echo"),
           ("random", "Random")]
CALM_REACTIONS = [("off", "Nothing"), ("praise", "Praise"), ("slowclap", "Slow clap"), ("applause", "Applause"),
                  ("praise_clap", "Praise + slow clap")]
CENSOR_DELAYS = [(0.0, "Off"), (1.0, "1 s"), (1.5, "1.5 s"), (2.0, "2 s"), (3.0, "3 s")]
TIMEOUTS = [(3.0, "3 s"), (5.0, "5 s"), (6.0, "6 s"), (8.0, "8 s"), (10.0, "10 s"), (15.0, "15 s")]
REPLAY_INTROS = [("voice", "Voice line"), ("ding", "Ding"), ("none", "Nothing")]
CPU_USES = [("low", "Low (games)"), ("balanced", "Balanced"), ("fast", "Fast bleeps")]
REPLAY_STYLES = [("slowmo", "Slow motion"), ("chipmunk", "Chipmunk"), ("normal", "Normal speed"), ("random", "Random")]
CHAOS_FREQS = [("rare", "Rarely (~20 min)"), ("some", "Sometimes (~8 min)"), ("often", "Often (~3 min)")]
CHAOS_MEAN = {"rare": 1200, "some": 480, "often": 180}
REPLAY_SECONDS = 4.0          # length of the instant replay (before slow motion)
REPLAY_BUFFER = 15.0          # seconds of mic audio kept in memory for it (never saved)
SOUND_FOLDER_MAX_MB = 15        # bigger files are probably songs: skipped by Add folder
SOUND_FOLDER_ASK = 60          # ask first when a folder has more sounds than this
REPLAY_COOLDOWN = 10          # seconds between replays (so they don't pile up)
REPLAY_WHENS = [("always", "Every time"), ("often", "Often (1 in 2)"), ("sometimes", "Sometimes (1 in 4)"),
                ("rarely", "Rarely (1 in 10)")]
REPLAY_CHANCE = {"always": 1.0, "often": 0.5, "sometimes": 0.25, "rarely": 0.1}
REPLAY_TONE = "Tone (fits the word)"   # replay censor choice: a 1 kHz tone exactly over the word
REPLAY_WORD_BEFORE, REPLAY_WORD_AFTER = 1.8, 0.9   # seconds around a bad word in its replay
APOLOGY_COOLDOWN = 20
EFFECT_SECONDS = [(3.0, "3 s"), (5.0, "5 s"), (8.0, "8 s"), (10.0, "10 s"), (15.0, "15 s")]
# Settings that must be one of a few values (checked when loading or importing).
ENUMS = {"anger_effect": [v for v, _ in EFFECTS], "slur_effect": [v for v, _ in EFFECTS],
         "calm_reaction": [v for v, _ in CALM_REACTIONS], "voice_lang": ["sv", "en"],
         "voice_persona": [p for p, _ in PERSONAS] + [RANDOM_PERSONA], "soundboard_mod": list(hotkeys.MODIFIERS),
         "slur_quality": ["light", "accurate"], "replay_style": [v for v, _ in REPLAY_STYLES],
         "replay_intro": [v for v, _ in REPLAY_INTROS], "replay_when": [v for v, _ in REPLAY_WHENS], "cpu_use": [v for v, _ in CPU_USES],
         "chaos_freq": [v for v, _ in CHAOS_FREQS]}
SITUATION_COOLDOWN = 300      # seconds before the same situational line can come again

BG, PANEL, FG, DIM = "#1e1f24", "#2a2c33", "#e8e8ea", "#9a9ca5"
GREEN, YELLOW, RED, BLUE = "#3ecf6e", "#f2c94c", "#eb5757", "#5aa9e6"


def lerp_color(a: str, b: str, t: float) -> str:
    t = max(0.0, min(1.0, t))
    ca = [int(a[i : i + 2], 16) for i in (1, 3, 5)]
    cb = [int(b[i : i + 2], 16) for i in (1, 3, 5)]
    return "#" + "".join(f"{round(x + (y - x) * t):02x}" for x, y in zip(ca, cb))


def score_color(s: float) -> str:
    return lerp_color(GREEN, YELLOW, s / 50) if s < 50 else lerp_color(YELLOW, RED, (s - 50) / 40)


def open_path(p: Path) -> None:
    try:
        os.startfile(str(p))  # type: ignore[attr-defined]
    except Exception:
        pass


# --------------------------------------------------------------------------- start with Windows
def _startup_shortcut() -> Path:
    return Path(os.environ.get("APPDATA", "")) / "Microsoft/Windows/Start Menu/Programs/Startup/Anger Management.lnk"


def startup_enabled() -> bool:
    return _startup_shortcut().exists()


def set_startup(enabled: bool) -> None:
    link = _startup_shortcut()
    if not enabled:
        link.unlink(missing_ok=True)
        return
    if updater.is_exe():
        target, args = sys.executable, "--minimized"
    else:
        target, args = str(APP_DIR / ".venv" / "Scripts" / "pythonw.exe"), f'"{APP_DIR / "app.py"}" --minimized'
    env = dict(os.environ, AM_LINK=str(link), AM_TARGET=target, AM_ARGS=args, AM_DIR=str(APP_DIR))
    ps = ("$s=(New-Object -ComObject WScript.Shell).CreateShortcut($env:AM_LINK);"
          "$s.TargetPath=$env:AM_TARGET;$s.Arguments=$env:AM_ARGS;$s.WorkingDirectory=$env:AM_DIR;$s.Save()")
    subprocess.run(["powershell", "-NoProfile", "-Command", ps], env=env, check=True,
                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


# --------------------------------------------------------------------------- alarm
REPLAY_RMS_DB = -16.0   # same loudness as the voice lines


def level_speech(audio: np.ndarray, sr: float, target_db: float = REPLAY_RMS_DB) -> np.ndarray:
    """Bring speech to target_db average loudness (silent gaps don't count), soft-limiting the peaks so
    it gets loud without distorting. Peak-normalizing leaves speech quiet: its loudest spike sets the level."""
    win = max(1, int(0.03 * sr))
    n = len(audio) // win
    if n < 1:
        return audio
    frames = audio[: n * win].reshape(n, win)
    rms = np.sqrt((frames ** 2).mean(axis=1))
    voiced = rms[rms > 0.15 * rms.max()]
    level = float(np.sqrt((voiced ** 2).mean())) if len(voiced) else float(rms.max())
    if level < 1e-5:
        return audio
    y = audio * min(40.0, 10 ** (target_db / 20) / level)
    knee = 0.6                                   # untouched below this, smoothly squashed above (max 0.95)
    over = np.abs(y) > knee
    y[over] = np.sign(y[over]) * (knee + (0.95 - knee) * np.tanh((np.abs(y[over]) - knee) / (0.95 - knee)))
    return y


class AlarmController(threading.Thread):
    """Plays the anger alarm (repeating, escalating) and one-shot sounds (slur bleeps, previews)."""

    def __init__(self, engine: AudioEngine, library: SoundLibrary):
        super().__init__(daemon=True, name="alarm")
        self.engine, self.library = engine, library
        self.active = False
        self.intensity = 0.0
        self.muted = False
        self.sound = "Beep"
        self.escalate = True
        self.volume = 0.6
        self.to_speakers = True
        self.to_vmic = False
        self.gate = True
        self.gate_until = 0.0          # anger meter ignores the mic until then (any of our sounds on speakers)
        self.word_gate_until = 0.0     # word detector ignores the mic until then (our sounds with talking in them)
        self.echo_windows: deque = deque(maxlen=64)   # (from, to) monotonic: our sound effects in the mic
        self._shots: queue.Queue = queue.Queue()
        self._stop = threading.Event()
        self._skip = threading.Event()      # cut the current one-shot short (soundboard)

    def play_once(self, name, speakers: bool = True, vmic: bool = False, intensity: float = 0.5,
                  variant: str = "") -> None:
        self._shots.put((name, speakers, vmic, intensity, variant))

    def stop_all(self) -> None:
        """Drop queued one-shots and silence what's playing (soundboard stop key)."""
        try:
            while True:
                self._shots.get_nowait()
        except queue.Empty:
            pass
        self._skip.set()
        self._stop_clips()

    def echo_lag(self, sp) -> float:
        """How long our sound takes to come back into the mic: measured if possible, else a guess."""
        echo = self.engine.echo
        return echo.lag if echo.measured else max(echo.lag, sp.latency + 0.15)

    def echo_at(self, t0: float, t1: float) -> bool:
        """Was one of our sound effects coming back into the mic during t0..t1 (monotonic)?"""
        return any(a < t1 and b > t0 for a, b in list(self.echo_windows))

    def _play(self, clip: np.ndarray, speakers: bool, vmic: bool, speech: bool = True) -> float:
        sp, vm = self.engine.sinks()
        dur = len(clip) / REF_SR
        if speakers and sp is not None:
            now = time.monotonic()
            sp.play(clip, self.volume)
            self.engine.echo.played(now, clip)
            if self.gate:
                end = now + dur + self.echo_lag(sp) + GATE_TAIL
                self.gate_until = max(self.gate_until, end)
                if speech:
                    self.word_gate_until = max(self.word_gate_until, end)
                else:   # the word detector keeps listening (so words said over a bleep still count)
                    self.echo_windows.append((now, end))
        if vmic and vm is not None:
            vm.play(clip, self.volume)
        return dur

    def _stop_clips(self) -> None:
        for s in self.engine.sinks():
            if s is not None:
                s.stop()

    def run(self) -> None:
        was_active = False
        while not self._stop.is_set():
            try:
                name, sp, vm, i, variant = self._shots.get_nowait()
                if isinstance(name, np.ndarray):
                    clip = name                     # a ready clip (instant replay)
                else:
                    clip, _ = self.library.render(name, i, escalate=False, variant=variant)
                self._skip.clear()
                dur = self._play(clip, sp, vm, self.library.is_speech(name))
                pt = getattr(self.engine, "passthrough", None) if isinstance(name, np.ndarray) and vm else None
                if pt is not None:
                    # Instant replay: mute the live mic in voice chat meanwhile, so friends hear just the replay
                    # (two voices at once also confuse Discord's noise suppression).
                    pt.mute_until = max(pt.mute_until, time.monotonic() + dur + 0.15)
                deadline = time.monotonic() + dur
                while time.monotonic() < deadline and not self._stop.is_set() and not self._skip.is_set():
                    self._stop.wait(0.02)
                continue
            except queue.Empty:
                pass
            if self.active and not self.muted:
                was_active = True
                clip, gap = self.library.render(self.sound, self.intensity, self.escalate)
                deadline = time.monotonic() + self._play(clip, self.to_speakers, self.to_vmic,
                                                         self.library.is_speech(self.sound)) + gap
                while time.monotonic() < deadline and not self._stop.is_set():
                    if not self.active or self.muted:
                        self._stop_clips()
                        was_active = False
                        break
                    if not self._shots.empty():
                        break
                    self._stop.wait(0.02)
            else:
                if was_active:
                    self._stop_clips()
                    was_active = False
                self._stop.wait(0.03)

    def stop(self) -> None:
        self._stop.set()


# --------------------------------------------------------------------------- settings import check
def _compatible(key: str, value) -> bool:
    """Is an imported value the right kind for this setting?"""
    d = DEFAULTS[key]
    if key == "slur_languages":
        return isinstance(value, list) and bool(value) and all(v in ("sv", "en") for v in value)
    if key == "soundboard":
        return isinstance(value, list) and len(value) == 9 and all(isinstance(v, str) for v in value)
    if key in ENUMS:
        return value in ENUMS[key]
    if isinstance(d, bool):
        return isinstance(value, bool)
    if isinstance(d, (int, float)):
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    return isinstance(value, type(d))


# --------------------------------------------------------------------------- VB-Cable download
def download_vb_cable(log) -> Path:
    """Download the official VB-Cable driver pack, check its signature, return the setup exe."""
    import platform
    import urllib.request

    def get(url: str, timeout: float = 20) -> bytes:
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (AngerManagement)"})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.read()

    page = get(VB_CABLE_URL + "index.htm").decode("latin-1")
    links = re.findall(r"https://download\.vb-audio\.com/Download_CABLE/VBCABLE_Driver_Pack(\d+)\.zip", page)
    if not links:
        raise RuntimeError("couldn't find the download link on vb-audio.com")
    pack = max(links, key=int)
    url = f"https://download.vb-audio.com/Download_CABLE/VBCABLE_Driver_Pack{pack}.zip"
    log.info("Downloading %s", url)
    folder = Path(tempfile.mkdtemp(prefix="vbcable_"))
    zpath = folder / "pack.zip"
    zpath.write_bytes(get(url, 60))
    with zipfile.ZipFile(zpath) as z:
        for n in z.namelist():
            base = n.rsplit("/", 1)[-1]
            if base and ".." not in n and ":" not in n:
                (folder / base).write_bytes(z.read(n))
    setups = sorted(folder.glob("VBCABLE_Setup*.exe"))
    machine = platform.machine().lower()
    pick = ([p for p in setups if "arm64" in p.name.lower()] if "arm" in machine else []) or \
           [p for p in setups if "x64" in p.name.lower()] or [p for p in setups if "arm" not in p.name.lower()]
    if not pick:
        raise RuntimeError("the driver pack has no setup program")
    exe = pick[0]
    ps = "$s=Get-AuthenticodeSignature -LiteralPath $env:AM_FILE; $s.Status.ToString() + '|' + $s.SignerCertificate.Subject"
    out = subprocess.run(["powershell", "-NoProfile", "-Command", ps], env=dict(os.environ, AM_FILE=str(exe)),
                         capture_output=True, text=True, timeout=60,
                         creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout.strip()
    status, _, subject = out.partition("|")
    # VB-Audio signs as "BUREL VINCENT" (the developer); compare case-insensitively.
    if status != "Valid" or not any(k in subject.lower() for k in ("burel", "vb-audio")):
        raise RuntimeError(f"the installer's signature didn't check out ({out or 'unknown'})")
    log.info("VB-Cable setup verified: %s (%s)", exe.name, subject)
    return exe


# --------------------------------------------------------------------------- UI helpers
def style_setup(root: tk.Misc) -> None:
    style = ttk.Style(root)
    style.theme_use("clam")
    style.configure(".", background=BG, foreground=FG, fieldbackground=PANEL, bordercolor=PANEL, lightcolor=PANEL, darkcolor=PANEL)
    style.configure("TFrame", background=BG)
    style.configure("Panel.TFrame", background=PANEL)
    style.configure("TLabel", background=BG, foreground=FG)
    style.configure("Dim.TLabel", foreground=DIM)
    style.configure("Head.TLabel", font=("Segoe UI", 15, "bold"))
    for w in ("TCheckbutton", "TRadiobutton"):
        style.configure(w, background=BG, foreground=FG, indicatorbackground=PANEL, indicatorforeground=FG, upperbordercolor=DIM, lowerbordercolor=DIM)
        style.map(w, background=[("active", BG)],
                  indicatorbackground=[("disabled", BG), ("selected", BLUE), ("active", "#3a3d46")],
                  indicatorforeground=[("selected", "#ffffff")], foreground=[("disabled", DIM)])
    style.configure("TButton", background=PANEL, foreground=FG, padding=(10, 5), borderwidth=0)
    style.map("TButton", background=[("active", "#3a3d46"), ("disabled", BG)], foreground=[("disabled", DIM)])
    style.configure("Accent.TButton", background="#3d6fd1")
    style.map("Accent.TButton", background=[("active", "#4b7fe0")])
    style.configure("Horizontal.TScale", background=BG, troughcolor=PANEL)
    style.configure("TCombobox", fieldbackground=PANEL, background=PANEL, foreground=FG, arrowcolor=FG)
    style.map("TCombobox", fieldbackground=[("readonly", PANEL)], foreground=[("readonly", FG)])
    style.configure("TNotebook", background=BG, borderwidth=0)
    style.configure("TNotebook.Tab", background=PANEL, foreground=DIM, padding=(12, 5))
    style.map("TNotebook.Tab", background=[("selected", "#3a3d46")], foreground=[("selected", FG)])
    style.configure("Treeview", background=PANEL, fieldbackground=PANEL, foreground=FG, rowheight=22)
    style.configure("Treeview.Heading", background="#3a3d46", foreground=FG)
    root.option_add("*TCombobox*Listbox.background", PANEL)
    root.option_add("*TCombobox*Listbox.foreground", FG)


def wrap_label(parent, text: str, style: str = "Dim.TLabel", width: int = 560) -> ttk.Label:
    return ttk.Label(parent, text=text, style=style, wraplength=width, justify="left")


def device_names(kind: str, extra_first: list[str]) -> list[str]:
    try:
        return extra_first + [n for _, n in list_devices(kind)]
    except Exception:
        return extra_first


# --------------------------------------------------------------------------- setup guide
class SetupWizard(tk.Toplevel):
    """First-run guide. Nothing heavy (speech models) is installed unless chosen here."""

    def __init__(self, app: "App"):
        super().__init__(app.root)
        self.app = app
        s = app.settings
        self.title("Anger Management - Setup")
        self.configure(bg=BG)
        self.geometry("640x540")
        self.resizable(False, False)
        self.transient(app.root)
        self.protocol("WM_DELETE_WINDOW", self._cancel)

        self.v_device = tk.StringVar(value=s["device"])
        self.v_slur = tk.StringVar(value="yes" if s["slur_enabled"] else "no")
        langs = s["slur_languages"]
        self.v_lang = tk.StringVar(value="both" if len(langs) > 1 else (langs[0] if langs else "sv"))
        self.v_quality = tk.StringVar(value=s["slur_quality"])
        self.v_swears = tk.BooleanVar(value=s["slur_swears"])
        self.v_slur_spk = tk.BooleanVar(value=s["slur_to_speakers"])
        self.v_sound = tk.StringVar(value=s["sound"])
        self.v_vmic = tk.StringVar(value="yes" if s["vmic_enabled"] else "no")
        self.v_vmic_dev = tk.StringVar(value=s["vmic_device"] or guess_virtual_cable() or "")
        self.v_anger_vmic = tk.BooleanVar(value=s["anger_to_vmic"])
        self.v_slur_vmic = tk.BooleanVar(value=s["slur_to_vmic"])
        self.v_calibrate = tk.BooleanVar(value=not app.baseline.calibrated)

        self.body = ttk.Frame(self, padding=(24, 20, 24, 0))
        self.body.pack(fill="both", expand=True)
        nav = ttk.Frame(self, padding=(24, 12))
        nav.pack(fill="x", side="bottom")
        self.step_label = ttk.Label(nav, style="Dim.TLabel")
        self.step_label.pack(side="left")
        self.next_btn = ttk.Button(nav, text="Next", style="Accent.TButton", command=self._next)
        self.next_btn.pack(side="right")
        self.back_btn = ttk.Button(nav, text="Back", command=self._back)
        self.back_btn.pack(side="right", padx=8)

        self.pages = [self._page_welcome, self._page_slurs, self._page_sound, self._page_done]
        self.page = 0
        self._show()
        self.grab_set()

    def _clear(self):
        for w in self.body.winfo_children():
            w.destroy()

    def _show(self):
        self._clear()
        self.pages[self.page]()
        self.step_label.configure(text=f"Step {self.page + 1} of {len(self.pages)}")
        self.back_btn.state(["!disabled"] if self.page else ["disabled"])
        self.next_btn.configure(text="Finish" if self.page == len(self.pages) - 1 else "Next")

    def _next(self):
        if self.page == len(self.pages) - 1:
            self._finish()
        else:
            self.page += 1
            self._show()

    def _back(self):
        self.page = max(0, self.page - 1)
        self._show()

    # ---- pages
    def _page_welcome(self):
        b = self.body
        ttk.Label(b, text="Welcome to Anger Management", style="Head.TLabel").pack(anchor="w")
        wrap_label(b, "This app listens to your microphone and beeps at you when you start sounding angry. "
                      "The beeping gets faster the angrier you sound and stops once you calm down.\n\n"
                      "Everything happens on this computer. Audio is never recorded, saved or uploaded.").pack(anchor="w", pady=(8, 18))
        ttk.Label(b, text="Which microphone do you use?").pack(anchor="w")
        cb = ttk.Combobox(b, textvariable=self.v_device, state="readonly", width=60,
                          values=device_names("input", [DEFAULT_DEVICE]))
        cb.pack(anchor="w", pady=6)

    def _page_slurs(self):
        b = self.body
        ttk.Label(b, text="Slur recognition", style="Head.TLabel").pack(anchor="w")
        wrap_label(b, "Optionally, the app can recognise slurs in what you say and bleep when you use one. "
                      "Speech is turned into text, checked against a word list and immediately thrown away. "
                      "Nothing you say is saved.").pack(anchor="w", pady=(8, 12))
        ttk.Label(b, text="Do you want slur recognition?").pack(anchor="w")
        row = ttk.Frame(b)
        row.pack(anchor="w", pady=(4, 10))
        opts = ttk.Frame(b)
        for val, txt in (("no", "No (lightest)"), ("yes", "Yes")):
            ttk.Radiobutton(row, text=txt, value=val, variable=self.v_slur, command=lambda: self._toggle(opts)).pack(side="left", padx=(0, 16))
        opts.pack(anchor="w", fill="x")

        ttk.Label(opts, text="Language spoken").pack(anchor="w")
        r1 = ttk.Frame(opts)
        r1.pack(anchor="w", pady=(2, 8))
        for val, txt in (("sv", "Swedish"), ("en", "English"), ("both", "Both")):
            ttk.Radiobutton(r1, text=txt, value=val, variable=self.v_lang, command=self._update_info).pack(side="left", padx=(0, 16))
        ttk.Label(opts, text="Accuracy").pack(anchor="w")
        r2 = ttk.Frame(opts)
        r2.pack(anchor="w", pady=(2, 8))
        for val, txt in (("light", "Light (fastest, recommended)"), ("accurate", "Accurate (slower: words get bleeped later)")):
            ttk.Radiobutton(r2, text=txt, value=val, variable=self.v_quality, command=self._update_info).pack(side="left", padx=(0, 16))
        ttk.Checkbutton(opts, text="Bleep on my speakers when I say one", variable=self.v_slur_spk).pack(anchor="w")
        ttk.Checkbutton(opts, text="Also catch swear words", variable=self.v_swears).pack(anchor="w", pady=(0, 8))
        self.info = wrap_label(opts, "")
        self.info.pack(anchor="w")
        self._update_info()
        self._toggle(opts)

    def _toggle(self, frame):
        state = ["!disabled"] if self.v_slur.get() == "yes" else ["disabled"]

        def walk(w):
            for c in w.winfo_children():
                try:
                    c.state(state)
                except Exception:
                    pass
                walk(c)
        walk(frame)

    def _langs(self) -> list[str]:
        v = self.v_lang.get()
        return ["sv", "en"] if v == "both" else [v]

    def _update_info(self):
        quality = self.v_quality.get()
        mb = sd_mod.download_size_mb(self._langs(), quality, APP_DIR)
        per = {"light": 0.5, "accurate": 1.8}[quality]
        extra = "" if sd_mod.speech_deps_installed() else " plus ~150 MB of speech software"
        if mb or extra:
            dl = f"One-time download: about {mb} MB{extra}." if mb else f"One-time download:{extra}."
        else:
            dl = "Already downloaded."
        self.info.configure(text=f"Runs on the processor only and never uses the graphics card. It only works while "
                                 f"you're talking (about {per:.1f} s of CPU per sentence) and is idle the rest of the time.\n{dl}")

    def _page_sound(self):
        b = self.body
        ttk.Label(b, text="Bleeps and voice chat", style="Head.TLabel").pack(anchor="w")
        ttk.Label(b, text="Alarm sound when you get angry").pack(anchor="w", pady=(10, 0))
        row = ttk.Frame(b)
        row.pack(anchor="w", pady=4)
        ttk.Combobox(row, textvariable=self.v_sound, state="readonly", width=24, values=self.app.library.names()).pack(side="left")
        ttk.Button(row, text="Preview", command=lambda: self.app.preview_sound(self.v_sound.get())).pack(side="left", padx=8)
        wrap_label(b, "You can add your own MP3s later on the Sound tab.").pack(anchor="w")

        ttk.Label(b, text="Should people in voice chat (Discord, Teams...) hear the bleeps too?").pack(anchor="w", pady=(18, 0))
        r = ttk.Frame(b)
        r.pack(anchor="w", pady=4)
        opts = ttk.Frame(b)
        for val, txt in (("no", "No, only me"), ("yes", "Yes")):
            ttk.Radiobutton(r, text=txt, value=val, variable=self.v_vmic, command=lambda: self._toggle(opts)).pack(side="left", padx=(0, 16))
        opts.pack(anchor="w", fill="x")
        wrap_label(opts, "This needs a free virtual audio cable such as VB-Cable. The app sends your voice plus the "
                         "bleeps into it, and you pick the cable (\"CABLE Output\") as your microphone in the chat app.").pack(anchor="w")
        rr = ttk.Frame(opts)
        rr.pack(anchor="w", pady=6)
        ttk.Label(rr, text="Virtual cable:").pack(side="left")
        ttk.Combobox(rr, textvariable=self.v_vmic_dev, state="readonly", width=40,
                     values=device_names("output", [])).pack(side="left", padx=6)
        ttk.Button(rr, text="Install VB-Cable", command=self.app.install_vb_cable).pack(side="left")
        ttk.Label(opts, text="Send to voice chat:").pack(anchor="w", pady=(6, 0))
        ttk.Checkbutton(opts, text="Anger alarm", variable=self.v_anger_vmic).pack(anchor="w")
        cb = ttk.Checkbutton(opts, text="Slur bleeps", variable=self.v_slur_vmic)
        cb.pack(anchor="w")
        self._toggle(opts)
        if self.v_slur.get() != "yes":
            cb.state(["disabled"])

    def _page_done(self):
        b = self.body
        ttk.Label(b, text="All set", style="Head.TLabel").pack(anchor="w")
        lines = ["Microphone: " + self.v_device.get()]
        if self.v_slur.get() == "yes":
            lang = {"sv": "Swedish", "en": "English", "both": "Swedish + English"}[self.v_lang.get()]
            lines.append(f"Slur recognition: on ({lang}, {self.v_quality.get()})")
            if not self._models_ready():
                lines.append(f"    The speech model (~{sd_mod.download_size_mb(self._langs(), self.v_quality.get(), APP_DIR)} MB) "
                             "downloads in the background after you click Finish.")
        else:
            lines.append("Slur recognition: off")
        lines.append("Voice chat bleeps: " + ("on, via " + self.v_vmic_dev.get() if self.v_vmic.get() == "yes" else "off"))
        wrap_label(b, "\n".join(lines), style="TLabel").pack(anchor="w", pady=(10, 18))
        ttk.Checkbutton(b, text=f"Calibrate my voice after setup ({CALIBRATION_SECONDS} s of reading aloud in a normal voice)",
                        variable=self.v_calibrate).pack(anchor="w")
        wrap_label(b, "Calibration teaches the app what your calm voice sounds like. It makes detection much more accurate.").pack(anchor="w", pady=4)
        wrap_label(b, "You can change all of this later, or run this guide again from the App tab.").pack(anchor="w", pady=(18, 0))

    def _models_ready(self) -> bool:
        return sd_mod.speech_deps_installed() and all(
            sd_mod.model_present(APP_DIR, r) for r in sd_mod.required_repos(self._langs(), self.v_quality.get()))

    def _finish(self):
        s = self.app.settings
        if self.v_vmic.get() == "yes" and not self.v_vmic_dev.get():
            messagebox.showwarning("Setup", "Pick the virtual cable device, or choose \"No, only me\".", parent=self)
            return
        s.update(
            setup_done=True,
            device=self.v_device.get(),
            slur_enabled=self.v_slur.get() == "yes",
            slur_languages=self._langs(),
            slur_quality=self.v_quality.get(),
            slur_swears=self.v_swears.get(),
            slur_to_speakers=self.v_slur_spk.get(),
            sound=self.v_sound.get(),
            vmic_enabled=self.v_vmic.get() == "yes",
            vmic_device=self.v_vmic_dev.get(),
            anger_to_vmic=self.v_anger_vmic.get(),
            slur_to_vmic=self.v_slur_vmic.get(),
        )
        # The swear-word answer here decides the swear pools again.
        s["word_pools"] = {k: v for k, v in (s.get("word_pools") or {}).items() if not k.startswith("swears_")}
        self.app.log.info("Setup finished: slurs=%s %s %s, vmic=%s", s["slur_enabled"], s["slur_languages"], s["slur_quality"], s["vmic_enabled"])
        calibrate = self.v_calibrate.get()
        self.grab_release()
        self.destroy()
        self.app.apply_settings(restart_audio=True)
        if calibrate:
            self.app.root.after(600, self.app.calibrate)

    def _cancel(self):
        if not self.app.settings["setup_done"]:
            if not messagebox.askyesno("Setup", "Skip setup and use the defaults (no slur recognition)?", parent=self):
                return
            self.app.settings["setup_done"] = True
            self.app.save_settings()
        self.grab_release()
        self.destroy()
        if not self.app.engine.running:
            self.app.apply_settings(restart_audio=True)


# --------------------------------------------------------------------------- history window
class HistoryWindow(tk.Toplevel):
    def __init__(self, app: "App"):
        super().__init__(app.root)
        self.title("Anger Management - History")
        self.configure(bg=BG)
        self.geometry("620x520")
        f = ttk.Frame(self, padding=14)
        f.pack(fill="both", expand=True)
        ttk.Label(f, text="Last 14 days", style="Head.TLabel").pack(anchor="w")
        days = ttk.Treeview(f, columns=("eps", "time", "peak", "slurs", "jar"), show="tree headings", height=7)
        days.heading("#0", text="Date")
        for c, t, w in (("eps", "Anger episodes", 100), ("time", "Time beeping", 100), ("peak", "Peak", 50),
                        ("slurs", "Words", 55), ("jar", "Swear jar", 80)):
            days.heading(c, text=t)
            days.column(c, width=w, anchor="center")
        days.column("#0", width=110)
        days.pack(fill="x", pady=(6, 14))
        s = app.settings
        for d in app.events.daily_summary():
            fine = d["slurs"] * s["jar_fine_word"] + d["episodes"] * s["jar_fine_anger"]
            days.insert("", "end", text=d["date"], values=(d["episodes"], fmt_duration(d["anger_seconds"]), f"{d['peak']:.0f}",
                                                           d["slurs"], fun.fmt_money(fine, s["jar_currency"]) if s["jar_enabled"] else "-"))

        ttk.Label(f, text="Recent events", style="Head.TLabel").pack(anchor="w")
        ev = ttk.Treeview(f, columns=("type", "dur", "peak", "detail"), show="tree headings")
        ev.heading("#0", text="When")
        for c, t, w in (("type", "Type", 70), ("dur", "Duration", 80), ("peak", "Peak", 60), ("detail", "Detail", 200)):
            ev.heading(c, text=t)
            ev.column(c, width=w, anchor="center" if c != "detail" else "w")
        ev.column("#0", width=140)
        bar = ttk.Frame(f)
        bar.pack(side="bottom", fill="x", pady=(8, 0))   # packed before the list so it's never squeezed out
        ev.pack(fill="both", expand=True, pady=6)
        self.ev, self.rows = ev, list(reversed(app.events.rows()[-300:]))
        self.v_show = tk.BooleanVar(value=False)
        self._fill()
        ttk.Checkbutton(bar, text="Show words", variable=self.v_show, command=self._fill).pack(side="left", padx=(0, 10))
        ttk.Button(bar, text="Open logs folder", command=lambda: open_path(LOG_DIR)).pack(side="left")
        ttk.Button(bar, text="Achievements", command=lambda: AchievementsWindow(app)).pack(side="left", padx=6)
        wb = ttk.Button(bar, text="Rage Wrapped...")
        wb.configure(command=lambda: app.wrapped_menu(wb, self.v_show.get()))
        wb.pack(side="left")
        ttk.Button(bar, text="Close", command=self.destroy).pack(side="right")

    def _fill(self) -> None:
        self.ev.delete(*self.ev.get_children())
        show = self.v_show.get()
        for r in self.rows:
            dur = fmt_duration(float(r["duration_s"])) if r.get("duration_s") else ""
            detail = r.get("detail") or ""
            if show and r.get("type") == "slur" and r.get("word"):
                lang = detail.rsplit("(", 1)[-1] if "(" in detail else ""
                detail = f"{r['word']} ({lang}" if lang else r["word"]
            self.ev.insert("", "end", text=f"{r['date']} {r['time']}", values=(r["type"], dur, r.get("peak", ""), detail))


class TranscriptWindow(tk.Toplevel):
    """Live list of every sentence the speech recognition heard. Kept in memory only, never saved."""

    def __init__(self, app: "App"):
        super().__init__(app.root)
        self.app = app
        self.title("Anger Management - Live transcript")
        self.configure(bg=BG)
        self.geometry("640x460")
        f = ttk.Frame(self, padding=12)
        f.pack(fill="both", expand=True)
        ttk.Label(f, text="Live transcript", style="Head.TLabel").pack(anchor="w")
        self.info = ttk.Label(f, style="Dim.TLabel")
        self.info.pack(anchor="w")
        # Bottom rows are packed first so the text box can't push them out of a small window.
        ttk.Label(f, style="Dim.TLabel", wraplength=600,
                  text="Shows what the speech recognition heard, so you can see why something was "
                       "(or wasn't) caught. Not saved anywhere.").pack(side="bottom", anchor="w", pady=(6, 0))
        bar = ttk.Frame(f)
        bar.pack(side="bottom", fill="x")
        self.v_mask = tk.BooleanVar(value=False)
        ttk.Checkbutton(bar, text="Hide caught words", variable=self.v_mask, command=self._redraw).pack(side="left")
        ttk.Button(bar, text="Clear", command=self._clear).pack(side="left", padx=10)
        ttk.Button(bar, text="Close", command=self.destroy).pack(side="right")
        tf = ttk.Frame(f)
        tf.pack(fill="both", expand=True, pady=6)
        self.text = tk.Text(tf, bg=PANEL, fg=FG, insertbackground=FG, relief="flat", wrap="word",
                            font=("Segoe UI", 10), padx=8, pady=6, state="disabled")
        sb = ttk.Scrollbar(tf, orient="vertical", command=self.text.yview)
        self.text.configure(yscrollcommand=sb.set)
        self.text.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        self.text.tag_configure("meta", foreground=DIM, font=("Consolas", 9))
        self.text.tag_configure("hit", foreground=RED, font=("Segoe UI", 10, "bold"))
        self.shown = 0
        self._redraw()
        self._poll()

    def _line(self, entry) -> None:
        when, lang, text, hits, secs = entry
        t = self.text
        t.insert("end", f"{when}  {lang.upper()}  ", "meta")
        words = {h.lower() for h in hits}
        mask = self.v_mask.get()
        for tok in re.split(r"(\w[\w'-]*)", text):
            low = tok.lower()
            parts = [low, low.replace("-", "")] + low.split("-")
            if tok and any(p in words for p in parts):
                t.insert("end", sd_mod.mask(tok) if mask else tok, "hit")
            else:
                t.insert("end", tok)
        t.insert("end", "\n")

    def _redraw(self) -> None:
        t = self.text
        t.configure(state="normal")
        t.delete("1.0", "end")
        for e in list(self.app.transcript):
            self._line(e)
        t.configure(state="disabled")
        self.shown = self.app.transcript_count
        t.see("end")

    def _clear(self) -> None:
        self.app.transcript.clear()
        self._redraw()

    def _poll(self) -> None:
        if not self.winfo_exists():
            return
        app = self.app
        new = app.transcript_count - self.shown
        if new > 0:
            t = self.text
            at_end = t.yview()[1] > 0.98
            t.configure(state="normal")
            for e in list(app.transcript)[-min(new, len(app.transcript)):]:
                self._line(e)
            t.configure(state="disabled")
            self.shown = app.transcript_count
            if at_end:
                t.see("end")
        st = app.slur_status
        det = app.detector
        speed = f", about {det.avg_proc:.1f} s per sentence" if det is not None and det.processed else ""
        self.info.configure(text=f"Slur recognition: {st}{speed}" if app.settings["slur_enabled"]
                            else "Slur recognition is off (Slurs tab). Turn it on to see what's being said.")
        self.after(300, self._poll)


class AchievementsWindow(tk.Toplevel):
    def __init__(self, app: "App"):
        super().__init__(app.root)
        self.title("Anger Management - Achievements")
        self.configure(bg=BG)
        self.geometry("560x520")
        f = ttk.Frame(self, padding=14)
        f.pack(fill="both", expand=True)
        st = app.fun.state
        got = st["unlocked"]
        ttk.Label(f, text=f"Achievements  {len(got)}/{len(fun.ACHIEVEMENTS)}", style="Head.TLabel").pack(anchor="w")
        cur = app.settings["jar_currency"]
        ttk.Label(f, style="Dim.TLabel", text=(
            f"Best calm streak: {fmt_duration(st['best_streak'])}    Words caught: {st.get('words_total') or 0}    "
            f"Swear jar: {fun.fmt_money(st['jar'], cur)} owed, {fun.fmt_money(st['jar_paid'], cur)} paid")).pack(anchor="w", pady=(2, 8))
        tv = ttk.Treeview(f, columns=("desc", "when"), show="tree headings")
        tv.heading("#0", text="Achievement")
        tv.heading("desc", text="How")
        tv.heading("when", text="Unlocked")
        tv.column("#0", width=150)
        tv.column("desc", width=270)
        tv.column("when", width=90, anchor="center")
        tv.tag_configure("locked", foreground=DIM)
        tv.tag_configure("got", foreground=GOLD)
        for aid, title, desc in fun.ACHIEVEMENTS:
            when = got.get(aid)
            tv.insert("", "end", text=("\u2605 " if when else "   ") + title, values=(desc, when or "locked"),
                      tags=("got" if when else "locked",))
        tv.pack(fill="both", expand=True)
        ttk.Button(f, text="Close", command=self.destroy).pack(anchor="e", pady=(8, 0))


class ChallengesWindow(tk.Toplevel):
    """Today's challenges and this week's rage bingo card."""

    def __init__(self, app: "App"):
        super().__init__(app.root)
        self.app = app
        self.title("Anger Management - Challenges")
        self.configure(bg=BG)
        self.geometry("640x600")
        f = ttk.Frame(self, padding=14)
        f.pack(fill="both", expand=True)
        ttk.Label(f, text="Today's challenges", style="Head.TLabel").pack(anchor="w")
        ttk.Label(f, style="Dim.TLabel", text="New ones every day. Each one you finish takes one fine off the swear jar."
                  ).pack(anchor="w", pady=(0, 6))
        self.rows = []
        for _ in range(ch_mod.DAILY):
            r = ttk.Frame(f)
            r.pack(fill="x", pady=3)
            name = ttk.Label(r, width=52)
            name.pack(side="left")
            bar = ttk.Progressbar(r, length=120, maximum=1.0)
            bar.pack(side="left", padx=8)
            txt = ttk.Label(r, width=12, style="Dim.TLabel")
            txt.pack(side="left")
            self.rows.append((name, bar, txt))
        head = ttk.Frame(f)
        head.pack(fill="x", pady=(16, 4))
        self.bingo_title = ttk.Label(head, style="Head.TLabel")
        self.bingo_title.pack(side="left")
        ttk.Button(head, text="New card", command=self._new_card).pack(side="right")
        ttk.Label(f, style="Dim.TLabel", text="Squares fill themselves in as things happen. Get a whole row, column or "
                  "diagonal. A new card comes every Monday.").pack(anchor="w")
        self.grid_frame = tk.Frame(f, bg=BG)
        self.grid_frame.pack(fill="both", expand=True, pady=8)
        self.cells: list[tk.Label] = []
        self._card_sig = None
        ttk.Button(f, text="Close", command=self.destroy).pack(anchor="e")
        self._refresh()

    def _new_card(self) -> None:
        if messagebox.askyesno("Rage bingo", "Throw away this card and get a new one? Marked squares are lost.", parent=self):
            self.app.challenges.new_card(self.app.settings)
            self.app._save_soon()
            self._refresh()

    def _build_grid(self, card: dict) -> None:
        for w in self.cells:
            w.destroy()
        self.cells = []
        n = card["size"]
        for i, cell in enumerate(card["cells"]):
            text = "FREE" if cell == ch_mod.FREE else ch_mod.BINGO[cell][0]
            lab = tk.Label(self.grid_frame, text=text, wraplength=105, justify="center", font=("Segoe UI", 9),
                           bg=PANEL, fg=FG, relief="flat", padx=4, pady=4)
            lab.grid(row=i // n, column=i % n, sticky="nsew", padx=2, pady=2)
            self.cells.append(lab)
        for k in range(n):
            self.grid_frame.columnconfigure(k, weight=1, uniform="c")
            self.grid_frame.rowconfigure(k, weight=1, uniform="r")

    def _refresh(self) -> None:
        if not self.winfo_exists():
            return
        ch = self.app.challenges
        for (name, bar, txt), (cid, text, frac, st) in zip(self.rows, ch.progress()):
            mark = {"done": "\u2714 ", "failed": "\u2718 "}.get(st, "")
            name.configure(text=mark + text, foreground=GREEN if st == "done" else (DIM if st == "failed" else FG))
            bar.configure(value=frac)
            txt.configure(text="done!" if st == "done" else "failed" if st == "failed" else ch.progress_text(cid))
        card = ch.state["bingo"]
        sig = (card["week"], tuple(card["cells"]))
        if sig != self._card_sig:
            self._card_sig = sig
            self._build_grid(card)
        marked = set(card["marked"])
        for lab, cell in zip(self.cells, card["cells"]):
            on = cell in marked
            lab.configure(bg=GOLD if on else PANEL, fg="#1e1f24" if on else FG)
        lines = ch.lines()
        self.bingo_title.configure(text=f"Rage bingo  ({card['week']})" + (f"   BINGO x{lines}!" if lines else ""))
        self.after(1000, self._refresh)


# --------------------------------------------------------------------------- main app
class App:
    def __init__(self, root: tk.Tk, minimized: bool = False):
        self.root = root
        self.log = setup_logging(LOG_DIR)
        self.log.info("Starting Anger Management %s", VERSION)
        self.events = EventLog(LOG_DIR, self.log)
        self.settings = self._load_settings()
        self.baseline = Baseline.from_dict(self.settings.get("baseline") or {})
        self.library = SoundLibrary(APP_DIR / "sounds")
        self.engine = AudioEngine(self.log)
        self.engine.on_block = self._on_block
        self.alarm = AlarmController(self.engine, self.library)
        self.alarm.start()
        if self.settings["fun"].get("words_total") is None:   # first run of 1.3: count past words from the log
            self.settings["fun"]["words_total"] = sum(1 for r in self.events.rows() if r.get("type") == "slur")
        self.fun = fun.FunTracker(self.settings["fun"])
        self._ui_q: queue.Queue = queue.Queue()      # work handed from other threads to the Tk thread
        self._last_tick = time.monotonic()
        self._alarm_started = 0.0
        self._shake_base: tuple[int, int] | None = None
        self._flash_on = False
        self._toast_job = None
        self.transcript: deque = deque(maxlen=300)   # (time, lang, text, hits, seconds) - memory only
        self.transcript_count = 0
        self.choices: dict[str, tuple[tk.StringVar, dict]] = {}   # settings shown as labelled comboboxes
        self._timeout_until = 0.0         # voice muted in voice chat until then (time-out)
        self._fx_until = 0.0              # slur voice effect active until then
        self._fx_mode = "off"
        self._fx_pending: tuple[str, float] | None = None   # slur effect waiting for the time-out to end
        self._episode_fx = "off"          # anger effect for this episode ("Random" picks one per episode)
        self._hold_sink = None            # the sink hold music is looping on
        self._last_situation: dict[str, float] = {}
        self._hotkeys: hotkeys.HotkeyThread | None = None
        self._hotkey_sig = None
        self.soundboard_status = ""
        self._gate_db = -100.0            # effective minimum loudness (read by the audio thread)
        self._replay_buf: deque = deque()   # (mic block, score) for the instant replay - memory only
        self._replay_len = 0
        self._replay_on = False
        self._idx_ref = (0, 0.0, 44100.0)   # (mic sample index, monotonic time, rate) of the latest block
        self._last_clean_word = -1e9        # last bad word heard while none of our sounds played
        self._last_echo_word = ("", -1e9)   # last bad word heard over one of our sound effects
        self._last_replay = -1e9
        self._last_apology = -1e9
        self._chaos_next = 0.0
        self._chaos_hold_until = 0.0
        self._last_fx = "off"
        self.overlay: ov_mod.Overlay | None = None
        self.challenges = ch_mod.Challenges(self.settings["fun"].setdefault("ch", {}))
        self.challenges.roll(self.settings)
        self._typing: list[float] | None = None   # levels collected while measuring the keyboard
        self._typing_end = 0.0

        self.analyzer: AngerAnalyzer | None = None
        self.detector: sd_mod.SlurDetector | None = None
        self.slur_status = "off"
        self._slur_job = 0
        self._latest: tuple[Reading, bool] | None = None
        self._lock = threading.Lock()
        self.history: deque[tuple[float, float]] = deque()
        self.alarming = False
        self._calm_since: float | None = None
        self._calib_end: float | None = None
        self._slur_flash: tuple[float, str] | None = None
        self._restart_at = 0.0
        self._save_job = None
        self._update_info: tuple[str, str] | None = None   # (version, source)
        self._applying = False

        root.title("Anger Management")
        root.configure(bg=BG)
        root.minsize(660, 680)
        if self.settings["geometry"]:
            try:
                root.geometry(self.settings["geometry"])
            except Exception:
                pass
        style_setup(root)
        try:
            ico = APP_DIR / "icon.ico"
            root.iconbitmap(default=str(ico) if ico.exists() else (sys.executable if updater.is_exe() else ""))
        except Exception:
            pass
        self._build_ui()
        root.protocol("WM_DELETE_WINDOW", self._quit)
        root.bind("<Configure>", lambda e: self._layout_meter() if e.widget is self.meter else None, add="+")
        if minimized:
            root.iconify()

        self.root.after(80, self._tick)
        if self.settings["setup_done"]:
            self.root.after(150, lambda: self.apply_settings(restart_audio=True))
        else:
            self.root.after(250, lambda: SetupWizard(self))
        self.root.after(3000, self._auto_check_update)

    # ---------------------------------------------------------------- settings
    def _load_settings(self) -> dict:
        s = copy.deepcopy(DEFAULTS)
        try:
            saved = json.loads(SETTINGS_PATH.read_text(encoding="utf-8"))
            s.update({k: v for k, v in saved.items() if k in DEFAULTS})
            if saved and saved.get("settings_version", 1) < 2:
                s["slur_to_speakers"] = True   # 1.1/1.2 defaulted to voice-chat-only slur bleeps
            if saved.get("chipmunk") and "anger_effect" not in saved:
                s["anger_effect"] = "chipmunk"  # 1.3 had a chipmunk checkbox
            for k in list(s):
                if k in saved and not _compatible(k, s[k]):
                    s[k] = copy.deepcopy(DEFAULTS[k])
            s["settings_version"] = DEFAULTS["settings_version"]
        except Exception:
            pass
        # Saved device names may be truncated (MME) or from an older version: map to current names.
        for key, kind in (("device", "input"), ("speaker_device", "output"), ("vmic_device", "output")):
            name = s[key]
            if name and name not in (DEFAULT_DEVICE, OFF):
                try:
                    idx = find_device(name, kind)
                    match = [n for i, n in list_devices(kind) if i == idx]
                    if match:
                        s[key] = match[0]
                except Exception:
                    pass
        return s

    def save_settings(self) -> None:
        self._save_job = None
        self.settings["baseline"] = (self.analyzer.baseline if self.analyzer else self.baseline).to_dict()
        if self.root.state() == "normal" and self._shake_base is None:
            self.settings["geometry"] = self.root.geometry()
        try:
            SETTINGS_PATH.write_text(json.dumps(self.settings, indent=2), encoding="utf-8")
        except Exception:
            self.log.exception("Couldn't save settings")

    def _save_soon(self) -> None:
        if self._save_job is None:
            self._save_job = self.root.after(600, self.save_settings)

    def _var(self, key: str, kind=tk.StringVar, on_change=None):
        """A tk variable bound to settings[key]."""
        v = kind(value=self.settings[key])

        def changed(*_):
            try:
                self.settings[key] = v.get()
            except tk.TclError:
                return
            self._push_live_settings()
            self._save_soon()
            if on_change and not self._applying:
                on_change()
        v.trace_add("write", changed)
        return v

    def _choice(self, parent, key: str, options: list, width: int = 14, on_change=None) -> ttk.Combobox:
        """A read-only combobox showing labels for settings[key]'s possible values."""
        to_label = dict(options)
        to_value = {label: value for value, label in options}
        v = tk.StringVar(value=to_label.get(self.settings[key], options[0][1]))

        def changed(*_):
            self.settings[key] = to_value.get(v.get(), options[0][0])
            self._push_live_settings()
            self._save_soon()
            if on_change and not self._applying:
                on_change()
        v.trace_add("write", changed)
        self.choices[key] = (v, to_label)
        return ttk.Combobox(parent, textvariable=v, values=[label for _, label in options], state="readonly", width=width)

    def _random_persona(self) -> str:
        have = self.library.personas()
        return random.choice(have) if have else "std"

    def _push_live_settings(self) -> None:
        """Settings that take effect immediately (read by other threads as plain values)."""
        s, a = self.settings, self.alarm
        a.sound = s["sound"]
        a.volume = s["volume"] / 100
        a.escalate = s["escalate"]
        a.gate = s["gate"]
        a.to_speakers = s["anger_to_speakers"]
        a.to_vmic = s["anger_to_vmic"] and s["vmic_enabled"]
        self._gate_db = s["min_level_db"] if s["min_level_db"] > GATE_OFF else -100.0
        self._replay_on = bool(s["replay_enabled"])
        if hasattr(self, "pranks_note"):
            self.root.after_idle(self._sync_overlay)
        if not self.alarming or s["voice_persona"] != RANDOM_PERSONA:
            self.library.persona = s["voice_persona"] if s["voice_persona"] != RANDOM_PERSONA else self._random_persona()
        pt = self.engine.passthrough
        if pt is not None:
            pt.set_delay(s["censor_delay"])
        self.root.attributes("-topmost", bool(s["always_on_top"]))
        if hasattr(self, "sb_boxes"):
            self.root.after_idle(self._sync_hotkeys)

    def apply_settings(self, restart_audio: bool = False) -> None:
        """Re-read everything from self.settings (after setup, or when devices change)."""
        self._applying = True
        try:
            for key, var in self.vars.items():
                if var.get() != self.settings[key]:
                    var.set(self.settings[key])
        finally:
            self._applying = False
        for key, (var, to_label) in self.choices.items():
            label = to_label.get(self.settings[key])
            if label is not None and var.get() != label:
                var.set(label)
        langs = self.settings["slur_languages"]
        self.v_slur_lang.set("both" if len(langs) > 1 else langs[0])
        self._refresh_sound_lists()
        self._push_live_settings()
        self.save_settings()
        if restart_audio:
            self.start_audio()
        self._sync_slur_detector()

    # ---------------------------------------------------------------- layout
    def _build_ui(self) -> None:
        r = self.root
        self.banner = tk.Frame(r, bg="#24406e")
        self.banner_label = tk.Label(self.banner, bg="#24406e", fg=FG, font=("Segoe UI", 10))
        self.banner_label.pack(side="left", padx=12, pady=6)
        self.banner_btn = ttk.Button(self.banner, text="Install update", command=self.install_available_update)
        self.banner_btn.pack(side="right", padx=8, pady=4)

        self.toast = tk.Label(r, bg=GOLD, fg="#1e1f24", font=("Segoe UI", 10, "bold"), pady=5)

        self.status_label = tk.Label(r, text="Starting...", font=("Segoe UI", 26, "bold"), bg=BG, fg=FG)
        self.status_label.pack(pady=(12, 0))
        self.sub_label = tk.Label(r, text="", font=("Segoe UI", 11), bg=BG, fg=DIM)
        self.sub_label.pack()

        self.meter = tk.Canvas(r, height=44, bg=BG, highlightthickness=0)
        self.meter.pack(fill="x", padx=16, pady=(10, 4))
        self.graph = tk.Canvas(r, height=110, bg=PANEL, highlightthickness=0)
        self.graph.pack(fill="both", expand=True, padx=16, pady=(4, 4))
        self._graph_line = self._graph_thr = self._graph_label = None

        info = ttk.Frame(r)
        info.pack(fill="x", padx=16)
        self.details = ttk.Label(info, style="Dim.TLabel", font=("Consolas", 9))
        self.details.pack(side="left")
        self.stats_label = ttk.Label(r, style="Dim.TLabel")
        self.stats_label.pack(anchor="w", padx=16, pady=(2, 0))

        btns = ttk.Frame(r)
        btns.pack(fill="x", padx=16, pady=8)
        self.listen_btn = ttk.Button(btns, text="Stop listening", command=self.toggle_listening)
        self.listen_btn.pack(side="left")
        self.calib_btn = ttk.Button(btns, text="Calibrate my voice", command=self.calibrate)
        self.calib_btn.pack(side="left", padx=6)
        ttk.Button(btns, text="History", command=lambda: HistoryWindow(self)).pack(side="left")
        ttk.Button(btns, text="Achievements", command=lambda: AchievementsWindow(self)).pack(side="left", padx=6)
        ttk.Button(btns, text="Challenges", command=self._open_challenges).pack(side="left")
        self.v_muted = tk.BooleanVar(value=False)
        ttk.Checkbutton(btns, text="Mute alarm", variable=self.v_muted,
                        command=lambda: setattr(self.alarm, "muted", self.v_muted.get())).pack(side="right")

        nb = ttk.Notebook(r)
        nb.pack(fill="x", padx=16, pady=(0, 14))
        self.vars: dict[str, tk.Variable] = {}
        V = self.vars
        S, B, D = tk.StringVar, tk.BooleanVar, tk.DoubleVar
        restart = lambda: self.root.after(10, self.start_audio)
        resync = lambda: self.root.after(10, self._sync_slur_detector)

        # Detection tab
        t = ttk.Frame(nb, padding=12)
        nb.add(t, text="Detection")
        t.columnconfigure(1, weight=1)
        ttk.Label(t, text="Microphone").grid(row=0, column=0, sticky="w")
        V["device"] = self._var("device", S, restart)
        self.mic_box = ttk.Combobox(t, textvariable=V["device"], state="readonly")
        self.mic_box.grid(row=0, column=1, columnspan=2, sticky="ew", padx=8)
        ttk.Label(t, text="Anger threshold").grid(row=1, column=0, sticky="w", pady=(8, 0))
        V["threshold"] = self._var("threshold", D)
        ttk.Scale(t, from_=20, to=95, variable=V["threshold"]).grid(row=1, column=1, sticky="ew", padx=8, pady=(8, 0))
        self.thr_label = ttk.Label(t, width=5)
        self.thr_label.grid(row=1, column=2, pady=(8, 0))
        ttk.Label(t, text="Calm-down time").grid(row=2, column=0, sticky="w", pady=(6, 0))
        V["calm_seconds"] = self._var("calm_seconds", D)
        ttk.Scale(t, from_=0.5, to=6, variable=V["calm_seconds"]).grid(row=2, column=1, sticky="ew", padx=8, pady=(6, 0))
        self.calm_label = ttk.Label(t, width=5)
        self.calm_label.grid(row=2, column=2, pady=(6, 0))
        ttk.Label(t, text="Ignore sounds below").grid(row=3, column=0, sticky="w", pady=(6, 0))
        V["min_level_db"] = self._var("min_level_db", D)
        ttk.Scale(t, from_=-75, to=-15, variable=V["min_level_db"]).grid(row=3, column=1, sticky="ew", padx=8, pady=(6, 0))
        self.gate_label = ttk.Label(t, width=7)
        self.gate_label.grid(row=3, column=2, pady=(6, 0))
        row = ttk.Frame(t)
        row.grid(row=4, column=0, columnspan=3, sticky="w", pady=(4, 0))
        self.typing_btn = ttk.Button(row, text="Measure my keyboard...", command=self.measure_typing)
        self.typing_btn.pack(side="left")
        self.level_now = tk.Label(row, bg=BG, fg=DIM, font=("Segoe UI", 9))
        self.level_now.pack(side="left", padx=10)
        V["gate"] = self._var("gate", B)
        ttk.Checkbutton(t, text="Ignore the mic while the alarm plays on speakers (stops it hearing itself; turn off if you use headphones)",
                        variable=V["gate"]).grid(row=5, column=0, columnspan=3, sticky="w", pady=(8, 0))

        # Sound tab
        t = ttk.Frame(nb, padding=12)
        nb.add(t, text="Sound")
        t.columnconfigure(1, weight=1)
        ttk.Label(t, text="Alarm sound").grid(row=0, column=0, sticky="w")
        V["sound"] = self._var("sound", S)
        self.sound_box = ttk.Combobox(t, textvariable=V["sound"], state="readonly")
        self.sound_box.grid(row=0, column=1, sticky="ew", padx=8)
        sb = ttk.Frame(t)
        sb.grid(row=0, column=2)
        ttk.Button(sb, text="Preview", command=lambda: self.preview_sound(self.settings["sound"])).pack(side="left")
        ttk.Button(sb, text="Add MP3...", command=self.add_sound_file).pack(side="left", padx=(6, 0))
        ttk.Button(sb, text="Add folder...", command=self.add_sound_folder).pack(side="left", padx=(6, 0))
        ttk.Label(t, text="Volume").grid(row=1, column=0, sticky="w", pady=(8, 0))
        V["volume"] = self._var("volume", D)
        ttk.Scale(t, from_=0, to=100, variable=V["volume"]).grid(row=1, column=1, sticky="ew", padx=8, pady=(8, 0))
        self.vol_label = ttk.Label(t, width=5)
        self.vol_label.grid(row=1, column=2, pady=(8, 0))
        ttk.Label(t, text="Speakers").grid(row=2, column=0, sticky="w", pady=(8, 0))
        V["speaker_device"] = self._var("speaker_device", S, restart)
        self.spk_box = ttk.Combobox(t, textvariable=V["speaker_device"], state="readonly")
        self.spk_box.grid(row=2, column=1, columnspan=2, sticky="ew", padx=8, pady=(8, 0))
        row = ttk.Frame(t)
        row.grid(row=3, column=0, columnspan=3, sticky="w", pady=(8, 0))
        V["escalate"] = self._var("escalate", B)
        ttk.Checkbutton(row, text="Get faster and higher the angrier I am", variable=V["escalate"]).pack(side="left")
        ttk.Label(row, text="   Play alarm on:").pack(side="left")
        V["anger_to_speakers"] = self._var("anger_to_speakers", B)
        ttk.Checkbutton(row, text="Speakers", variable=V["anger_to_speakers"]).pack(side="left", padx=4)
        V["anger_to_vmic"] = self._var("anger_to_vmic", B)
        ttk.Checkbutton(row, text="Voice chat", variable=V["anger_to_vmic"]).pack(side="left")

        # Slurs tab
        t = ttk.Frame(nb, padding=12)
        nb.add(t, text="Slurs")
        t.columnconfigure(1, weight=1)
        V["slur_enabled"] = self._var("slur_enabled", B, resync)
        ttk.Checkbutton(t, text="Slur recognition (CPU only, works while you talk)", variable=V["slur_enabled"]).grid(row=0, column=0, columnspan=2, sticky="w")
        self.slur_status_label = ttk.Label(t, style="Dim.TLabel")
        self.slur_status_label.grid(row=0, column=2, sticky="e")
        row = ttk.Frame(t)
        row.grid(row=1, column=0, columnspan=3, sticky="w", pady=(6, 0))
        ttk.Label(row, text="Language:").pack(side="left")
        self.v_slur_lang = tk.StringVar()
        for val, txt in (("sv", "Swedish"), ("en", "English"), ("both", "Both")):
            ttk.Radiobutton(row, text=txt, value=val, variable=self.v_slur_lang, command=self._slur_lang_changed).pack(side="left", padx=4)
        ttk.Label(row, text="   Accuracy:").pack(side="left")
        V["slur_quality"] = self._var("slur_quality", S, resync)
        for val, txt in (("light", "Light"), ("accurate", "Accurate")):
            ttk.Radiobutton(row, text=txt, value=val, variable=V["slur_quality"]).pack(side="left", padx=4)
        ttk.Label(row, text="  CPU use:").pack(side="left")
        self._choice(row, "cpu_use", CPU_USES, width=10, on_change=resync).pack(side="left", padx=2)
        row = ttk.Frame(t)
        row.grid(row=2, column=0, columnspan=3, sticky="w", pady=(6, 0))
        V["slur_bleep"] = self._var("slur_bleep", B)
        ttk.Checkbutton(row, text="Bleep slurs", variable=V["slur_bleep"]).pack(side="left")
        ttk.Label(row, text="   on:").pack(side="left")
        V["slur_to_vmic"] = self._var("slur_to_vmic", B)
        ttk.Checkbutton(row, text="Voice chat", variable=V["slur_to_vmic"]).pack(side="left", padx=4)
        V["slur_to_speakers"] = self._var("slur_to_speakers", B)
        ttk.Checkbutton(row, text="Speakers", variable=V["slur_to_speakers"]).pack(side="left")
        ttk.Label(row, text="   Sound:").pack(side="left")
        V["slur_sound"] = self._var("slur_sound", S)
        self.slur_sound_box = ttk.Combobox(row, textvariable=V["slur_sound"], state="readonly", width=16)
        self.slur_sound_box.pack(side="left", padx=4)
        row = ttk.Frame(t)
        row.grid(row=3, column=0, columnspan=3, sticky="w", pady=(6, 0))
        V["slur_swears"] = self._var("slur_swears", B, self._swears_changed)
        ttk.Checkbutton(row, text="Also catch swear words", variable=V["slur_swears"]).pack(side="left")
        V["slur_triggers_alarm"] = self._var("slur_triggers_alarm", B)
        ttk.Checkbutton(row, text="A slur sets off the anger alarm", variable=V["slur_triggers_alarm"]).pack(side="left", padx=12)
        ttk.Button(row, text="Word list...", command=self._edit_words).pack(side="left")
        ttk.Button(row, text="Live transcript...", command=self._open_transcript).pack(side="left", padx=6)
        row = ttk.Frame(t)
        row.grid(row=4, column=0, columnspan=3, sticky="w", pady=(6, 0))
        ttk.Label(row, text="Bleep out the word itself in voice chat by delaying my voice:").pack(side="left")
        self._choice(row, "censor_delay", CENSOR_DELAYS, width=6).pack(side="left", padx=6)
        wrap_label(t, "Friends hear you a little later, but hear a bleep instead of the word. With Light accuracy "
                      "1.5 s catches almost every word; Accurate needs about 3 s.", width=600
                   ).grid(row=5, column=0, columnspan=3, sticky="w")

        # Voice chat tab
        t = ttk.Frame(nb, padding=12)
        nb.add(t, text="Voice chat")
        t.columnconfigure(1, weight=1)
        V["vmic_enabled"] = self._var("vmic_enabled", B, restart)
        ttk.Checkbutton(t, text="Send my mic + bleeps to a virtual cable", variable=V["vmic_enabled"]).grid(row=0, column=0, columnspan=3, sticky="w")
        ttk.Label(t, text="Virtual cable").grid(row=1, column=0, sticky="w", pady=(8, 0))
        V["vmic_device"] = self._var("vmic_device", S, restart)
        self.vmic_box = ttk.Combobox(t, textvariable=V["vmic_device"], state="readonly")
        self.vmic_box.grid(row=1, column=1, sticky="ew", padx=8, pady=(8, 0))
        ttk.Button(t, text="Install VB-Cable", command=self.install_vb_cable).grid(row=1, column=2, pady=(8, 0))
        wrap_label(t, "Install VB-Cable (free), pick \"CABLE Input\" here, then choose \"CABLE Output\" as your "
                      "microphone in Discord/Teams/etc. Choose what goes to voice chat on the Sound and Slurs tabs.",
                   width=600).grid(row=2, column=0, columnspan=3, sticky="w", pady=(8, 0))

        # Fun tab
        t = ttk.Frame(nb, padding=12)
        nb.add(t, text="Fun")
        row = ttk.Frame(t)
        row.pack(fill="x")
        ttk.Label(row, text="Voice character:").pack(side="left")
        self._choice(row, "voice_persona", PERSONAS + [(RANDOM_PERSONA, "Random")], width=20).pack(side="left", padx=6)
        ttk.Label(row, text="Language:").pack(side="left", padx=(8, 0))
        self._choice(row, "voice_lang", [("sv", "Swedish"), ("en", "English")], width=9).pack(side="left", padx=6)
        ttk.Button(row, text="Hear it", command=self._preview_persona).pack(side="left")
        row = ttk.Frame(t)
        row.pack(fill="x", pady=(6, 0))
        V["situational"] = self._var("situational", B)
        ttk.Checkbutton(row, text="Comment on the situation (again? at night? after a calm streak?)",
                        variable=V["situational"]).pack(side="left")
        row = ttk.Frame(t)
        row.pack(fill="x", pady=(6, 0))
        ttk.Label(row, text="When I calm down:").pack(side="left")
        self._choice(row, "calm_reaction", CALM_REACTIONS, width=18).pack(side="left", padx=6)
        V["shake_window"] = self._var("shake_window", B)
        ttk.Checkbutton(row, text="Shake the window", variable=V["shake_window"]).pack(side="left", padx=(12, 0))
        V["flash_window"] = self._var("flash_window", B)
        ttk.Checkbutton(row, text="Flash red", variable=V["flash_window"]).pack(side="left", padx=8)
        row = ttk.Frame(t)
        row.pack(fill="x", pady=(10, 0))
        V["jar_enabled"] = self._var("jar_enabled", B)
        ttk.Checkbutton(row, text="Swear jar:", variable=V["jar_enabled"]).pack(side="left")
        V["jar_fine_word"] = self._var("jar_fine_word", D)
        ttk.Spinbox(row, from_=0, to=1000, increment=1, width=5, textvariable=V["jar_fine_word"]).pack(side="left", padx=4)
        ttk.Label(row, text="per bad word,").pack(side="left")
        V["jar_fine_anger"] = self._var("jar_fine_anger", D)
        ttk.Spinbox(row, from_=0, to=1000, increment=1, width=5, textvariable=V["jar_fine_anger"]).pack(side="left", padx=4)
        ttk.Label(row, text="per anger episode   Currency").pack(side="left")
        V["jar_currency"] = self._var("jar_currency", S)
        ttk.Entry(row, textvariable=V["jar_currency"], width=5).pack(side="left", padx=4)
        row = ttk.Frame(t)
        row.pack(fill="x", pady=(4, 0))
        self.jar_label = ttk.Label(row, font=("Segoe UI", 10, "bold"))
        self.jar_label.pack(side="left")
        ttk.Button(row, text="I paid up (empty the jar)", command=self.empty_jar).pack(side="left", padx=10)
        row = ttk.Frame(t)
        row.pack(fill="x", pady=(10, 0))
        V["achievement_sound"] = self._var("achievement_sound", B)
        ttk.Checkbutton(row, text="Fanfare when I unlock an achievement", variable=V["achievement_sound"]).pack(side="left")
        V["achievement_to_vmic"] = self._var("achievement_to_vmic", B)
        ttk.Checkbutton(row, text="...in voice chat too", variable=V["achievement_to_vmic"]).pack(side="left", padx=8)
        ttk.Button(row, text="Achievements", command=lambda: AchievementsWindow(self)).pack(side="right")
        row = ttk.Frame(t)
        row.pack(fill="x", pady=(10, 0))
        V["overlay_enabled"] = self._var("overlay_enabled", B)
        ttk.Checkbutton(row, text="Game overlay (rage meter on top of games, drag it anywhere)",
                        variable=V["overlay_enabled"]).pack(side="left")
        V["overlay_locked"] = self._var("overlay_locked", B)
        ttk.Checkbutton(row, text="Lock (clicks go through)", variable=V["overlay_locked"]).pack(side="left", padx=10)

        # Pranks tab
        t = ttk.Frame(nb, padding=12)
        nb.add(t, text="Pranks")
        self.pranks_note = ttk.Label(t, style="Dim.TLabel", foreground=YELLOW)
        self.pranks_note.pack(anchor="w")
        row = ttk.Frame(t)
        row.pack(fill="x", pady=(4, 0))
        ttk.Label(row, text="My voice in voice chat while I'm angry:").pack(side="left")
        self._choice(row, "anger_effect", EFFECTS, width=10).pack(side="left", padx=6)
        row = ttk.Frame(t)
        row.pack(fill="x", pady=(6, 0))
        ttk.Label(row, text="After a slur, my voice turns:").pack(side="left")
        self._choice(row, "slur_effect", EFFECTS, width=10).pack(side="left", padx=6)
        ttk.Label(row, text="for").pack(side="left")
        self._choice(row, "slur_effect_seconds", EFFECT_SECONDS, width=5).pack(side="left", padx=6)
        row = ttk.Frame(t)
        row.pack(fill="x", pady=(10, 0))
        V["timeout_enabled"] = self._var("timeout_enabled", B)
        ttk.Checkbutton(row, text="Time-out: mute me in voice chat after a slur for", variable=V["timeout_enabled"]).pack(side="left")
        self._choice(row, "timeout_seconds", TIMEOUTS, width=5).pack(side="left", padx=6)
        V["timeout_swears"] = self._var("timeout_swears", B)
        ttk.Checkbutton(row, text="swear words too", variable=V["timeout_swears"]).pack(side="left", padx=8)
        row = ttk.Frame(t)
        row.pack(fill="x", pady=(10, 0))
        V["hold_music"] = self._var("hold_music", B)
        ttk.Checkbutton(row, text="Hold music in voice chat while I'm angry (\"please hold while they calm down\")",
                        variable=V["hold_music"]).pack(side="left")
        row = ttk.Frame(t)
        row.pack(fill="x", pady=(6, 0))
        V["replay_enabled"] = self._var("replay_enabled", B)
        ttk.Checkbutton(row, text="Instant replay of bad words and rage:", variable=V["replay_enabled"]).pack(side="left")
        self._choice(row, "replay_when", REPLAY_WHENS, width=17).pack(side="left", padx=6)
        row = ttk.Frame(t)
        row.pack(fill="x", pady=(2, 0))
        ttk.Label(row, text="Style:").pack(side="left", padx=(22, 0))
        self._choice(row, "replay_style", REPLAY_STYLES, width=13).pack(side="left", padx=4)
        ttk.Label(row, text="Intro:").pack(side="left", padx=(8, 0))
        self._choice(row, "replay_intro", REPLAY_INTROS, width=10).pack(side="left", padx=4)
        row = ttk.Frame(t)
        row.pack(fill="x", pady=(2, 0))
        V["replay_censor"] = self._var("replay_censor", B)
        ttk.Checkbutton(row, text="Censor the word in replays with:", variable=V["replay_censor"]).pack(side="left", padx=(22, 0))
        V["replay_censor_sound"] = self._var("replay_censor_sound", S)
        self.replay_sound_box = ttk.Combobox(row, textvariable=V["replay_censor_sound"], state="readonly", width=18)
        self.replay_sound_box.pack(side="left", padx=4)
        ttk.Label(row, text="(off: friends hear the word)", foreground=DIM).pack(side="left", padx=4)
        row = ttk.Frame(t)
        row.pack(fill="x", pady=(6, 0))
        V["apology"] = self._var("apology", B)
        ttk.Checkbutton(row, text="Auto-apology: my character says sorry for me after a slur", variable=V["apology"]).pack(side="left")
        row = ttk.Frame(t)
        row.pack(fill="x", pady=(6, 0))
        V["chaos_enabled"] = self._var("chaos_enabled", B)
        ttk.Checkbutton(row, text="Chaos mode: random harmless pranks", variable=V["chaos_enabled"]).pack(side="left")
        self._choice(row, "chaos_freq", CHAOS_FREQS, width=18).pack(side="left", padx=6)

        # Soundboard tab
        t = ttk.Frame(nb, padding=12)
        nb.add(t, text="Soundboard")
        row = ttk.Frame(t)
        row.pack(fill="x")
        V["soundboard_enabled"] = self._var("soundboard_enabled", B)
        ttk.Checkbutton(row, text="Hotkeys (work in games too):", variable=V["soundboard_enabled"]).pack(side="left")
        self._choice(row, "soundboard_mod", list(hotkeys.MODIFIER_LABELS.items()), width=13).pack(side="left", padx=6)
        ttk.Label(row, text="+ 1-9 plays, + 0 stops").pack(side="left")
        row = ttk.Frame(t)
        row.pack(fill="x", pady=(6, 0))
        ttk.Label(row, text="Play on:").pack(side="left")
        V["soundboard_to_vmic"] = self._var("soundboard_to_vmic", B)
        ttk.Checkbutton(row, text="Voice chat", variable=V["soundboard_to_vmic"]).pack(side="left", padx=4)
        V["soundboard_to_speakers"] = self._var("soundboard_to_speakers", B)
        ttk.Checkbutton(row, text="Speakers", variable=V["soundboard_to_speakers"]).pack(side="left")
        self.sb_status = ttk.Label(row, style="Dim.TLabel")
        self.sb_status.pack(side="left", padx=12)
        grid = ttk.Frame(t)
        grid.pack(fill="x", pady=(8, 0))
        self.sb_vars: list[tk.StringVar] = []
        self.sb_boxes: list[ttk.Combobox] = []
        for i in range(9):
            r_, c_ = divmod(i, 3)
            cell = ttk.Frame(grid)
            cell.grid(row=r_, column=c_, sticky="w", padx=(0, 10), pady=2)
            ttk.Label(cell, text=f"{i + 1}", width=2).pack(side="left")
            v = tk.StringVar(value=self.settings["soundboard"][i])
            v.trace_add("write", lambda *_, k=i, var=v: self._set_slot(k, var.get()))
            self.sb_vars.append(v)
            box = ttk.Combobox(cell, textvariable=v, state="readonly", width=15)
            box.pack(side="left")
            self.sb_boxes.append(box)
            ttk.Button(cell, text="\u25b6", width=2, command=lambda k=i: self.play_slot(k, preview=True)).pack(side="left", padx=2)

        # App tab
        t = ttk.Frame(nb, padding=12)
        nb.add(t, text="App")
        row = ttk.Frame(t)
        row.pack(fill="x")
        V["always_on_top"] = self._var("always_on_top", B)
        ttk.Checkbutton(row, text="Always on top", variable=V["always_on_top"]).pack(side="left")
        self.v_startup = tk.BooleanVar(value=startup_enabled())
        ttk.Checkbutton(row, text="Start with Windows (minimized)", variable=self.v_startup, command=self._toggle_startup).pack(side="left", padx=16)
        row = ttk.Frame(t)
        row.pack(fill="x", pady=(8, 0))
        ttk.Button(row, text="Run setup guide", command=lambda: SetupWizard(self)).pack(side="left")
        ttk.Button(row, text="Open logs folder", command=lambda: open_path(LOG_DIR)).pack(side="left", padx=6)
        ttk.Button(row, text="Export settings...", command=self.export_settings).pack(side="left", padx=(12, 0))
        ttk.Button(row, text="Import settings...", command=self.import_settings).pack(side="left", padx=6)
        row = ttk.Frame(t)
        row.pack(fill="x", pady=(8, 0))
        rt = updater.runtime_version()
        ttk.Label(row, text=f"Version {VERSION}" + (f" (exe runtime {rt})" if rt else "")).pack(side="left")
        self.check_btn = ttk.Button(row, text="Check for updates", command=lambda: self.check_update(manual=True))
        self.check_btn.pack(side="left", padx=10)
        if not UPDATE_REPO:
            self.check_btn.state(["disabled"])
        ttk.Button(row, text="Install update from file...", command=self.install_update_file).pack(side="left")
        self.update_label = ttk.Label(t, style="Dim.TLabel", text="" if UPDATE_REPO else "Online updates aren't set up (UPDATE_REPO in version.py).")
        self.update_label.pack(anchor="w", pady=(6, 0))

        self._refresh_device_lists()
        self._refresh_sound_lists()
        langs = self.settings["slur_languages"]
        self.v_slur_lang.set("both" if len(langs) > 1 else langs[0])
        self._push_live_settings()

    def _refresh_device_lists(self) -> None:
        self.mic_box["values"] = device_names("input", [DEFAULT_DEVICE])
        self.spk_box["values"] = device_names("output", [DEFAULT_DEVICE, OFF])
        self.vmic_box["values"] = device_names("output", [])

    def _refresh_sound_lists(self) -> None:
        names = self.library.names()
        self.sound_box["values"] = names
        self.slur_sound_box["values"] = names
        if hasattr(self, "replay_sound_box"):
            self.replay_sound_box["values"] = [REPLAY_TONE] + names
        for box in getattr(self, "sb_boxes", []):
            box["values"] = [""] + names
        for i, v in enumerate(getattr(self, "sb_vars", [])):
            if v.get() != self.settings["soundboard"][i]:
                v.set(self.settings["soundboard"][i])

    # ---------------------------------------------------------------- audio
    def start_audio(self) -> None:
        s = self.settings
        self._set_alarm(False)
        if self.analyzer is not None:
            self.baseline = self.analyzer.baseline
        mic = find_device(s["device"], "input")
        spk = False if s["speaker_device"] == OFF else find_device(s["speaker_device"], "output")
        vmic = False
        if s["vmic_enabled"]:
            vmic = find_device(s["vmic_device"], "output") if s["vmic_device"] else None
            if vmic is None:
                self.log.warning("Virtual cable %r not found", s["vmic_device"])
                self.sub_label.configure(text="Voice chat is on but the virtual cable wasn't found. Check the Voice chat tab.")
                vmic = False
        try:
            self.engine.start(mic, spk, vmic)
        except Exception as first_err:
            self.log.exception("Couldn't start audio")
            err: Exception | None = first_err
            if vmic is not False:
                messagebox.showwarning("Voice chat", f"Couldn't open the virtual cable, so voice chat bleeps are off for now:\n{first_err}")
                try:
                    self.engine.start(mic, spk, False)
                    err = None
                except Exception as e2:
                    err = e2
            if err is not None:
                self.listen_btn.configure(text="Start listening")
                messagebox.showerror("Audio error", f"Couldn't open the microphone:\n{err}")
                return
        self.analyzer = AngerAnalyzer(self.engine.sr, self.baseline)
        self._hold_sink = None
        self._push_live_settings()
        self.fun.listening(time.monotonic())
        self.listen_btn.configure(text="Stop listening")
        if not self.baseline.calibrated and self._calib_end is None:
            self.sub_label.configure(text="Tip: click \"Calibrate my voice\" for much better accuracy.")

    def toggle_listening(self) -> None:
        if self.engine.running:
            self.engine.stop()
            self._set_alarm(False)
            self.listen_btn.configure(text="Start listening")
            self.log.info("Stopped listening")
        else:
            self.start_audio()

    def _on_block(self, t: float, block: np.ndarray, idx: int = 0) -> None:   # audio worker thread
        a = self.analyzer
        if a is None:
            return
        self.engine.echo.mic(t, block, self.engine.sr)
        hold = (t - 0.05) < self.alarm.gate_until
        word_hold = (t - 0.05) < self.alarm.word_gate_until
        self._idx_ref = (idx, t, float(self.engine.sr))
        a.min_level_db = self._gate_db
        r = a.process(block, t, hold=hold)
        if self._typing is not None and not hold:
            self._typing.append(r.level_db)
        if self._replay_on:
            self._replay_buf.append((block, r.score, idx))
            self._replay_len += len(block)
            while self._replay_len > REPLAY_BUFFER * self.engine.sr and len(self._replay_buf) > 1:
                self._replay_len -= len(self._replay_buf.popleft()[0])
        elif self._replay_buf:
            self._replay_buf.clear()
            self._replay_len = 0
        det = self.detector
        if det is not None:
            det.min_level_db = self._gate_db
            det.feed(block, self.engine.sr, r.level_db, r.noise_floor_db, gated=word_hold, idx=idx)
        with self._lock:
            self._latest = (r, hold)

    # ---------------------------------------------------------------- slurs
    def _slur_lang_changed(self) -> None:
        v = self.v_slur_lang.get()
        self.settings["slur_languages"] = ["sv", "en"] if v == "both" else [v]
        self._save_soon()
        self._sync_slur_detector()

    def _sync_slur_detector(self) -> None:
        """Start/stop/rebuild the detector to match settings. Heavy work happens in a thread."""
        s = self.settings
        if self.detector is not None:
            self.detector.stop()
            self.detector = None
        self._slur_job += 1
        job = self._slur_job
        if not s["slur_enabled"]:
            self.slur_status = "off"
            return
        langs, quality, swears = list(s["slur_languages"]), s["slur_quality"], s["slur_swears"]
        cpu = s["cpu_use"]

        def prepare():
            try:
                if not sd_mod.speech_deps_installed():
                    self.slur_status = "installing speech software (one time)..."
                    self.log.info("Installing speech packages")
                    ok, out = sd_mod.install_speech_deps(APP_DIR)
                    if not ok:
                        self.log.error("pip failed: %s", out)
                        self.slur_status = "error: couldn't install speech software (see logs)"
                        return
                repos = sd_mod.required_repos(langs, quality)
                missing = [r for r in repos if not sd_mod.model_present(APP_DIR, r)]
                if missing:
                    total = max(1, sd_mod.download_size_mb(langs, quality, APP_DIR))
                    start_mb = sd_mod.folder_size_mb(sd_mod.models_dir(APP_DIR)) if sd_mod.models_dir(APP_DIR).exists() else 0
                    done = threading.Event()

                    def progress():
                        while not done.wait(1.0) and job == self._slur_job:
                            now_mb = sd_mod.folder_size_mb(sd_mod.models_dir(APP_DIR)) - start_mb
                            self.slur_status = f"downloading speech model {min(99, int(100 * now_mb / total))}% of ~{total} MB..."
                    threading.Thread(target=progress, daemon=True).start()
                    self.log.info("Downloading speech models: %s", missing)
                    try:
                        sd_mod.download_models(APP_DIR, missing, self.log)
                    finally:
                        done.set()
                if job != self._slur_job:
                    return
                self.slur_status = "loading speech model..."
                matcher = sd_mod.build_matcher(APP_DIR, langs, swears, s.get("word_pools"))
                det = sd_mod.SlurDetector(APP_DIR, langs, quality, matcher, self._on_slur, self.log, on_text=self._on_text,
                                          cpu=cpu)
                det.start()
                while det.status == "loading":
                    time.sleep(0.1)
                if job != self._slur_job:
                    det.stop()
                    return
                if det.status != "ready":
                    self.slur_status = det.status
                    return
                self.detector = det
                self.slur_status = "on"
            except Exception as e:
                self.log.exception("Slur detector setup failed")
                self.slur_status = f"error: {e}"

        threading.Thread(target=prepare, daemon=True, name="slur-setup").start()

    def _echo_word(self, word: str, span: tuple[int, int] | None) -> bool:
        """True = probably the detector "hearing" one of our own bleeps (ignore it, or it can loop).
        A word said over a bleep only counts right after a real one (stacked swears) and not the
        same word twice in a row."""
        now = time.monotonic()
        idx, t, sr = self._idx_ref
        if span:
            t0, t1 = t + (span[0] - idx) / sr, t + (span[1] - idx) / sr
        else:
            t0, t1 = now - 3.0, now
        if not self.alarm.echo_at(t0, t1):
            self._last_clean_word = now
            return False
        last_word, last_t = self._last_echo_word
        if now - self._last_clean_word > 10 or (word == last_word and now - last_t < 8):
            return True
        self._last_echo_word = (word, now)
        return False

    def _on_slur(self, word: str, lang: str, span: tuple[int, int] | None = None) -> None:   # detector thread
        s = self.settings
        if self._echo_word(word, span):
            self.log.info("Ignored %s: probably the app hearing its own sound", sd_mod.mask(word))
            return
        kind = sd_mod.word_category(word)
        self.events.slur(sd_mod.mask(word), lang, word)
        self._slur_flash = (time.monotonic(), sd_mod.mask(word))
        vm_ok = bool(s["vmic_enabled"] and self.engine.vmic is not None)
        censored = False
        pt = self.engine.passthrough
        if s["slur_bleep"] and span and pt is not None and s["censor_delay"] > 0 and s["slur_to_vmic"]:
            pad = int(0.08 * self.engine.sr)
            censored = pt.censor(span[0] - pad, span[1] + pad)
            if not censored:
                self.log.info("Word recognised too late to bleep it out of the delayed voice; bleeping over it")
        if s["slur_bleep"]:
            # A plain bleep is redundant when the word itself was already bleeped out of the voice.
            vmic = bool(s["slur_to_vmic"] and vm_ok and not (censored and s["slur_sound"] == "Censor bleep"))
            # If voice chat isn't set up/working, bleep locally so it's never silent.
            speakers = bool(s["slur_to_speakers"] or not (s["slur_to_vmic"] and vm_ok))
            if vmic or speakers:
                self.alarm.play_once(s["slur_sound"], speakers=speakers, vmic=vmic, variant=kind)
        if s["slur_triggers_alarm"] and self.analyzer is not None:
            self.analyzer.boost(s["threshold"] + 15)
        self._ui_q.put(("word", (self.alarming, kind, lang, span)))

    def _punish(self, kind: str) -> None:
        """Time-out and voice effect after a bad word (voice chat only)."""
        s = self.settings
        pt = self.engine.passthrough
        now = time.monotonic()
        if pt is None or self.engine.vmic is None:
            self._apologise(kind, now)
            return
        effect = s["slur_effect"]
        if effect == "random":
            effect = random.choice(["chipmunk", "demon", "robot", "echo"])
        if s["timeout_enabled"] and (kind == "slur" or s["timeout_swears"]) and now >= self._timeout_until:
            secs = float(s["timeout_seconds"])
            self._timeout_until = pt.mute_until = now + secs
            self.alarm.play_once("Mute", speakers=True, vmic=True)
            self.alarm.play_once(f"@muted:{s['voice_lang']}", speakers=True, vmic=True)
            self.log.info("Time-out: muted in voice chat for %.0f s", secs)
            self._achieved(self.fun.timeout())
            self._ch("muted")
        self._apologise(kind, now)
        if effect != "off":
            if now < self._timeout_until:
                self._fx_pending = (effect, float(s["slur_effect_seconds"]))   # starts when the time-out ends
            else:
                self._fx_mode, self._fx_until = effect, now + float(s["slur_effect_seconds"])

    def _on_text(self, text: str, lang: str, hits: list[str], secs: float) -> None:   # detector thread
        self.transcript.append((time.strftime("%H:%M:%S"), lang, text, hits, secs))
        self.transcript_count += 1

    def _open_transcript(self) -> None:
        win = getattr(self, "_transcript_win", None)
        if win is not None and win.winfo_exists():
            win.lift()
            return
        self._transcript_win = TranscriptWindow(self)

    def _edit_words(self) -> None:
        win = getattr(self, "_word_win", None)
        if win is not None and win.winfo_exists():
            win.lift()
            win.focus_force()
            return
        self._word_win = WordListWindow(self, APP_DIR)

    def reload_words(self) -> None:
        """Swap the running detector's word list (no need to reload the speech model)."""
        det = self.detector
        if det is not None:
            s = self.settings
            det.matcher = sd_mod.build_matcher(APP_DIR, s["slur_languages"], s["slur_swears"], s.get("word_pools"))
            self.log.info("Word list reloaded")

    def _swears_changed(self) -> None:
        # The checkbox decides both swear pools again (drop per-pool choices made in the word list).
        pools = dict(self.settings.get("word_pools") or {})
        pools.pop("swears_sv", None)
        pools.pop("swears_en", None)
        self.settings["word_pools"] = pools
        self.reload_words()

    # ---------------------------------------------------------------- actions
    def preview_sound(self, name: str) -> None:
        if not self.engine.running:
            self.start_audio()
        self.alarm.play_once(name, speakers=True, vmic=False, intensity=0.5)

    def add_sound_file(self) -> None:
        path = filedialog.askopenfilename(title="Choose a sound", filetypes=[("Audio", "*.mp3 *.wav *.ogg *.flac"), ("All files", "*.*")])
        if not path:
            return
        try:
            name = self.library.add_file(Path(path))
        except Exception as e:
            messagebox.showerror("Sound", f"Couldn't use that file:\n{e}")
            return
        self.log.info("Added sound %s", name)
        self._refresh_sound_lists()
        self.vars["sound"].set(name)

    def add_sound_folder(self) -> None:
        """Copy every sound in a folder (and its subfolders) into the app's sounds. They stay on this PC."""
        path = filedialog.askdirectory(title="Choose a folder with sounds (subfolders too)")
        if not path:
            return
        files = sorted(f for f in Path(path).rglob("*") if f.is_file() and f.suffix.lower() in snd.AUDIO_EXTS)
        big = [f for f in files if f.stat().st_size > SOUND_FOLDER_MAX_MB * 1e6]
        files = [f for f in files if f not in big]
        if not files:
            messagebox.showinfo("Sounds", "No sounds found there (MP3, WAV, OGG or FLAC"
                                + (f" under {SOUND_FOLDER_MAX_MB} MB" if big else "") + ").")
            return
        mb = sum(f.stat().st_size for f in files) / 1e6
        if len(files) > SOUND_FOLDER_ASK and not messagebox.askyesno(
                "Sounds", f"That folder has {len(files)} sounds ({mb:.0f} MB) counting subfolders.\n\nAdd them all?"):
            return
        self.show_toast(f"Adding {len(files)} sounds...", 3000)

        def work():
            added, same, bad = [], 0, []
            for f in files:
                try:
                    have = self.library.folder / f.name
                    if have.exists() and have.stat().st_size == f.stat().st_size:
                        same += 1          # already added before
                        continue
                    added.append(self.library.add_file(f))
                except Exception:
                    bad.append(f.name)
            self._ui_q.put(("sounds_added", (added, same, bad, len(big))))
        threading.Thread(target=work, daemon=True, name="add-sounds").start()

    def _sound_folder_done(self, added: list, same: int, bad: list, big: int) -> None:
        self._refresh_sound_lists()
        self.log.info("Added %d sounds from a folder (%d already there, %d unreadable, %d too big)",
                      len(added), same, len(bad), big)
        msg = f"Added {len(added)} sound(s)."
        if same:
            msg += f"\n{same} were already added."
        if big:
            msg += f"\n{big} skipped: bigger than {SOUND_FOLDER_MAX_MB} MB (probably songs)."
        if bad:
            msg += f"\n{len(bad)} couldn't be read: " + ", ".join(bad[:5]) + ("..." if len(bad) > 5 else "")
        msg += "\n\nThey're in every sound list and on the soundboard. They stay on this PC only."
        messagebox.showinfo("Sounds", msg)

    def calibrate(self) -> None:
        if not self.engine.running:
            self.start_audio()
            if not self.engine.running:
                return
        self._set_alarm(False)
        self.analyzer.start_calibration()
        self._calib_end = time.monotonic() + CALIBRATION_SECONDS
        self.calib_btn.state(["disabled"])

    def _finish_calibration(self) -> None:
        self._calib_end = None
        self.calib_btn.state(["!disabled"])
        if self.analyzer is None:
            return
        ok, msg = self.analyzer.finish_calibration()
        self.log.info("Calibration: %s", msg)
        if ok:
            self.baseline = self.analyzer.baseline
            self.save_settings()
            self.sub_label.configure(text=msg)
        else:
            messagebox.showwarning("Calibration", msg)

    def measure_typing(self) -> None:
        """Listen while the user types, then set the minimum loudness just above the keyboard."""
        if not self.engine.running:
            self.start_audio()
            if not self.engine.running:
                return
        if not messagebox.askokcancel("Measure my keyboard", f"After you click OK, type normally (and click your mouse) for "
                                      f"{TYPING_SECONDS} seconds without talking.\n\nThe app then ignores sounds that quiet."):
            return
        self._set_alarm(False)
        self._typing = []
        self._typing_end = time.monotonic() + TYPING_SECONDS
        self.typing_btn.state(["disabled"])

    def _finish_typing(self) -> None:
        levels = np.array(self._typing or [])
        self._typing = None
        self.typing_btn.state(["!disabled"])
        if len(levels) < 20:
            messagebox.showwarning("Measure my keyboard", "Didn't get enough audio from the microphone. Try again.")
            return
        keys = float(np.percentile(levels, 97)) + 3.0
        voice = self.baseline.loud_mean if self.baseline.calibrated else None
        note = ""
        if voice is not None and keys > voice - 6:
            keys = voice - 6
            note = ("\n\nYour keyboard is almost as loud as your calm voice, so the setting is capped just below your voice. "
                    "Some loud key presses may still get through. A mic closer to your mouth (or further from the keyboard) helps.")
        keys = round(max(-74.0, min(-15.0, keys)))
        self.vars["min_level_db"].set(float(keys))
        self.log.info("Keyboard measured: ignoring sounds below %d dB", keys)
        messagebox.showinfo("Measure my keyboard", f"Sounds quieter than {keys} dB are now ignored.{note}\n\n"
                            "Check that the app still reacts when you talk quietly. If it doesn't, move the slider left.")

    def _toggle_startup(self) -> None:
        try:
            set_startup(self.v_startup.get())
            self.log.info("Start with Windows: %s", self.v_startup.get())
        except Exception as e:
            self.log.exception("Couldn't change startup setting")
            messagebox.showerror("Start with Windows", f"Couldn't change that:\n{e}")
        self.v_startup.set(startup_enabled())

    def _apologise(self, kind: str, now: float) -> None:
        s = self.settings
        if s["apology"] and kind == "slur" and now - self._last_apology >= APOLOGY_COOLDOWN:
            self._last_apology = now
            self.alarm.play_once(f"@sorry:{s['voice_lang']}", speakers=True, vmic=self.engine.vmic is not None)
            self._ch("apology")

    def _make_replay(self, span: tuple[int, int] | None = None) -> tuple[np.ndarray | None, str]:
        """(clip, reason). Without span: the loudest few seconds of the last rage. With span (mic sample
        indices of a bad word): the moment around it, with the word itself bleeped out. Memory only."""
        buf = list(self._replay_buf)
        sr = int(self.engine.sr)
        if len(buf) < 5:
            return None, "not enough audio in memory yet"
        if span is None:
            self._replay_buf.clear()
            self._replay_len = 0
            n = max(1, int(REPLAY_SECONDS * sr / len(buf[0][0])))
            scores = np.array([sc for _, sc, _ in buf])
            start = 0 if len(scores) <= n else int(np.argmax(np.convolve(scores, np.ones(n), "valid")))
            audio = np.concatenate([b for b, _, _ in buf[start:start + n]]).astype(np.float64)
            base = None
        else:
            a, b = int(span[0]), int(span[1])
            span = (a, b)
            lo, hi = a - int(REPLAY_WORD_BEFORE * sr), b + int(REPLAY_WORD_AFTER * sr)
            parts = [(blk, i) for blk, _, i in buf if i + len(blk) > lo and i < hi]
            if not parts or parts[0][1] > a or parts[-1][1] + len(parts[-1][0]) < b:
                return None, "the word is no longer in memory"
            base = int(parts[0][1])
            audio = np.concatenate([blk for blk, _ in parts]).astype(np.float64)
            audio = audio[max(0, lo - base):max(0, hi - base)]
            base = max(base, lo)
        peak = float(np.abs(audio).max()) if len(audio) else 0.0
        if peak < 1e-3:
            return None, "the audio was silent"
        audio = level_speech(audio, sr)
        if span is not None and self.settings["replay_censor"]:
            pad = int(0.08 * sr)
            c0, c1 = max(0, span[0] - pad - base), min(len(audio), span[1] + pad - base)
            if c1 > c0:
                audio = self._censor_replay(audio, c0, c1, sr)
        style = self.settings["replay_style"]
        if style == "random":
            style = random.choice(["slowmo", "chipmunk", "normal"])
        speed = {"slowmo": 0.7, "chipmunk": 1.5}.get(style, 1.0)
        clip = resample(audio, sr * speed, REF_SR)
        fade = min(int(0.03 * REF_SR), len(clip) // 2)
        if fade:
            clip[:fade] *= np.linspace(0, 1, fade)
            clip[-fade:] *= np.linspace(1, 0, fade)
        return clip.astype(np.float32), ""

    def _censor_replay(self, audio: np.ndarray, c0: int, c1: int, sr: int) -> np.ndarray:
        """Cover samples c0..c1 (the word) with the chosen censor sound. A longer sound plays on over the
        voice after the word (turned down under it) and may make the clip longer."""
        name = self.settings["replay_censor_sound"]
        snd = None
        if name and name != REPLAY_TONE:
            try:
                snd, _ = self.library.render(name, 0.5, escalate=False)
                snd = resample(np.asarray(snd, np.float64), REF_SR, sr)[:int(4 * sr)]
                pk = float(np.abs(snd).max()) if len(snd) else 0.0
                snd = snd * (0.8 / pk) if pk > 1e-4 else None
            except Exception:
                self.log.exception("Couldn't load the replay censor sound %r", name)
                snd = None
        if snd is None:
            audio[c0:c1] = 0.5 * np.sin(2 * np.pi * 1000.0 * np.arange(c1 - c0) / sr)
            return audio
        if len(snd) < c1 - c0:   # a short sound repeats until the word is covered
            snd = np.tile(snd, int(np.ceil((c1 - c0) / len(snd))))[:c1 - c0]
        end = c0 + len(snd)
        if end > len(audio):
            audio = np.concatenate([audio, np.zeros(end - len(audio))])
        audio[c0:c1] = 0.0
        audio[c1:end] *= 0.3
        audio[c0:end] += snd
        return np.clip(audio, -1.0, 1.0)

    def _play_replay(self, span: tuple[int, int] | None, what: str) -> None:
        """Announce and play an instant replay (to voice chat too when it's set up), or log why not."""
        now = time.monotonic()
        if self.alarm.muted:
            self.log.info("Instant replay skipped (%s): sounds are muted", what)
            return
        when = self.settings["replay_when"]
        if random.random() >= REPLAY_CHANCE.get(when, 1.0):
            self.log.info("Instant replay skipped (%s): not this time (%s)", what, when)
            return
        if now - self._last_replay < REPLAY_COOLDOWN:
            self.log.info("Instant replay skipped (%s): the last one was %.0f s ago (at most one per %d s)",
                          what, now - self._last_replay, REPLAY_COOLDOWN)
            return
        try:
            clip, why = self._make_replay(span)
        except Exception:
            self.log.exception("Instant replay failed")
            return
        if clip is None:
            self.log.info("Instant replay skipped (%s): %s", what, why)
            return
        self._last_replay = now
        vm = self.engine.vmic is not None
        intro = self.settings["replay_intro"]
        if intro == "voice":
            self.alarm.play_once(f"@replay:{self.settings['voice_lang']}", speakers=True, vmic=vm)
        elif intro == "ding":
            self.alarm.play_once("Ding" if "Ding" in self.library.sfx_names() else "Chime", speakers=True, vmic=vm)
        self.alarm.play_once(clip, speakers=True, vmic=vm)
        self.log.info("Instant replay of the %s (%.1f s)", what, len(clip) / REF_SR)
        self._ch("replay")

    def _set_alarm(self, on: bool, calmed: bool = False) -> None:
        s = self.settings
        if on and not self.alarming:
            situation = self._situation() if s["situational"] and not self.alarm.muted else None
            self.events.start_episode(s["threshold"], s["sound"])
            self._alarm_started = time.monotonic()
            self._achieved(self.fun.episode_start(self._alarm_started))
            if s["voice_persona"] == RANDOM_PERSONA:
                self.library.persona = self._random_persona()
            self._episode_fx = random.choice(["chipmunk", "demon", "robot", "echo"])
            started = self.fun.listen_started
            self._ch("episode_start", now=self._alarm_started,
                     since_listen=(self._alarm_started - started) if started is not None else 1e9)
            if situation:
                self.log.info("Situation: %s", situation)
                self._announce(f"@{situation}:{s['voice_lang']}")    # queued before the alarm starts: plays first
                self._ch("comment")
        res = None
        if not on and self.alarming:
            res = self.events.end_episode()
            if res:
                fine = s["jar_fine_anger"] if s["jar_enabled"] else 0.0
                self._achieved(self.fun.episode_end(res[0], res[1], fine))
                self._ch("episode_end", duration=res[0], peak=res[1])
        was = self.alarming
        self.alarming = on
        self.alarm.active = on
        if not on:
            self._calm_since = None
        if was and not on and calmed and not self.alarm.muted:
            lang = s["voice_lang"]
            if s["replay_enabled"] and res:
                self._play_replay(None, "rage")
            names = {"praise": [f"@calm:{lang}"], "slowclap": ["Slow clap"], "applause": ["Applause"],
                     "praise_clap": [f"@calm:{lang}", "Slow clap"]}.get(s["calm_reaction"], [])
            for name in names:
                self._announce(name)
            if names:
                self._ch("applause")

    def _situation(self) -> str | None:
        """Is there something to comment on as an anger episode starts? (night > broken streak > again)"""
        now = time.monotonic()
        candidates = []
        if 0 <= datetime.now().hour < 5:
            candidates.append("night")
        if self.fun.streak >= 20 * 60:
            candidates.append("streak")
        if self.fun.episodes_today >= 1 and random.random() < 0.6:
            candidates.append("again")
        for g in candidates:
            if now - self._last_situation.get(g, -1e9) >= SITUATION_COOLDOWN:
                self._last_situation[g] = now
                return g
        return None

    def _announce(self, name: str) -> None:
        """Play a one-shot where the anger alarm plays."""
        a = self.alarm
        vmic = bool(a.to_vmic and self.engine.vmic is not None)
        if a.to_speakers or vmic:
            a.play_once(name, speakers=a.to_speakers, vmic=vmic)

    def _preview_persona(self) -> None:
        if not self.engine.running:
            self.start_audio()
        if self.settings["voice_persona"] == RANDOM_PERSONA:
            self.library.persona = self._random_persona()
        self.alarm.play_once("Voice: Swedish" if self.settings["voice_lang"] == "sv" else "Voice: English",
                             speakers=True, vmic=False, intensity=random.random())

    # ---------------------------------------------------------------- soundboard
    def _set_slot(self, k: int, name: str) -> None:
        board = list(self.settings["soundboard"])
        if board[k] != name:
            board[k] = name
            self.settings["soundboard"] = board
            self._save_soon()

    def play_slot(self, k: int, preview: bool = False) -> None:
        s = self.settings
        name = s["soundboard"][k]
        if not name:
            return
        if preview:
            if not self.engine.running:
                self.start_audio()
            self.alarm.stop_all()
            self.alarm.play_once(name, speakers=True, vmic=False)
            return
        vmic = bool(s["soundboard_to_vmic"] and s["vmic_enabled"] and self.engine.vmic is not None)
        speakers = bool(s["soundboard_to_speakers"])
        if vmic or speakers:
            self.alarm.stop_all()
            self.alarm.play_once(name, speakers=speakers, vmic=vmic)
            self._ui_q.put(("ev", "soundboard"))

    def _on_hotkey(self, hid: int) -> None:   # hotkey thread
        slot = (hid - 1) // 2
        if slot == 0:
            self.alarm.stop_all()
        elif 1 <= slot <= 9:
            self.play_slot(slot - 1)

    def _sync_hotkeys(self) -> None:
        s = self.settings
        sig = (bool(s["soundboard_enabled"]), s["soundboard_mod"])
        if sig == self._hotkey_sig:
            return
        self._hotkey_sig = sig
        if self._hotkeys is not None:
            self._hotkeys.stop()
            self._hotkeys = None
        if not sig[0]:
            self.sb_status.configure(text="")
            return
        mods = hotkeys.MODIFIERS[sig[1]]
        keys = {}
        for slot in range(10):
            for j, vk in enumerate(hotkeys.digit_keys(slot)):
                keys[1 + slot * 2 + j] = (mods, vk)
        th = hotkeys.HotkeyThread(keys, self._on_hotkey, self.log)
        th.start()
        th.ready.wait(2)
        self._hotkeys = th
        label = hotkeys.MODIFIER_LABELS[sig[1]]
        taken = sorted({(hid - 1) // 2 for hid in th.failed if (hid - 1) % 2 == 0})   # number-row keys
        if taken:
            keys_txt = ", ".join(f"{label}+{k}" for k in taken)
            self.sb_status.configure(text=f"Taken by another program: {keys_txt}", foreground=YELLOW)
            self.log.warning("Soundboard hotkeys already in use: %s", keys_txt)
        else:
            self.sb_status.configure(text=f"Ready: {label}+1...9", foreground=DIM)
        self.log.info("Soundboard hotkeys on (%s)", label)

    # ---------------------------------------------------------------- updates
    def _auto_check_update(self) -> None:
        if UPDATE_REPO and time.time() - self.settings.get("last_update_check", 0) > 6 * 3600:
            self.check_update(manual=False)

    def check_update(self, manual: bool) -> None:
        self.update_label.configure(text="Checking for updates...")

        def work():
            try:
                latest, min_rt = updater.latest_github_version(UPDATE_REPO, UPDATE_BRANCH)
                err = None
            except Exception as e:
                latest, min_rt, err = None, 1, e
            self.root.after(0, lambda: self._update_checked(latest, min_rt, err, manual))
        threading.Thread(target=work, daemon=True).start()

    def _update_checked(self, latest: str | None, min_rt: int, err, manual: bool) -> None:
        self.settings["last_update_check"] = time.time()
        self._save_soon()
        if err is not None or latest is None:
            self.log.warning("Update check failed: %s", err)
            self.update_label.configure(text=f"Couldn't check for updates: {err}")
            return
        if updater.parse_version(latest) > updater.parse_version(VERSION):
            try:
                updater.check_runtime(min_rt)
                needs_exe = False
            except updater.RuntimeTooOld:
                needs_exe = True
            self._update_info = (latest, "exe" if needs_exe else "github")
            self.update_label.configure(text=f"Version {latest} is available.")
            if needs_exe:
                self.banner_label.configure(text=f"Version {latest} is available and needs the new full download.")
                self.banner_btn.configure(text="Open download page")
            else:
                self.banner_label.configure(text=f"Update available: version {latest} (you have {VERSION})")
                self.banner_btn.configure(text="Install update")
            self.banner.pack(fill="x", before=self.status_label)
            self.log.info("Update available: %s", latest)
        else:
            self.update_label.configure(text=f"You're up to date ({VERSION}).")
            if manual:
                messagebox.showinfo("Updates", f"You have the latest version ({VERSION}).")

    def install_available_update(self) -> None:
        if not self._update_info:
            return
        if self._update_info[1] == "exe":
            webbrowser.open(f"https://github.com/{UPDATE_REPO}/releases")
            return
        self.banner_btn.state(["disabled"])
        self.banner_label.configure(text="Downloading update...")

        def work():
            try:
                path = updater.download_github_zip(UPDATE_REPO, UPDATE_BRANCH)
                self.root.after(0, lambda: self._install_zip(path, confirm=False))
            except Exception as e:
                self.log.exception("Update download failed")
                self.root.after(0, lambda err=e: (messagebox.showerror("Update", f"Download failed:\n{err}"), self.banner_btn.state(["!disabled"])))
        threading.Thread(target=work, daemon=True).start()

    def install_update_file(self) -> None:
        path = filedialog.askopenfilename(title="Choose an update .zip", filetypes=[("Update package", "*.zip")])
        if path:
            self._install_zip(Path(path), confirm=True)

    def _install_zip(self, path: Path, confirm: bool) -> None:
        try:
            newv, min_rt = updater.inspect_zip(path)
        except Exception as e:
            messagebox.showerror("Update", f"That isn't an Anger Management update:\n{e}")
            return
        try:
            updater.check_runtime(min_rt)
        except updater.RuntimeTooOld as e:
            messagebox.showerror("Update", str(e))
            return
        if confirm:
            older = updater.parse_version(newv) < updater.parse_version(VERSION)
            msg = f"Install version {newv}? (You have {VERSION}.)"
            if older:
                msg = f"Version {newv} is OLDER than what you have ({VERSION}). Install it anyway?"
            if not messagebox.askyesno("Update", msg):
                return
        try:
            old, new, changed = updater.install_zip(path, APP_DIR, self.log)
        except Exception as e:
            self.log.exception("Update failed")
            messagebox.showerror("Update", f"Update failed (nothing was changed that can't be restored from backups/):\n{e}")
            return
        messagebox.showinfo("Update", f"Updated {old} -> {new} ({len(changed)} files). The app will now restart.")
        self.save_settings()
        updater.relaunch(APP_DIR)
        self._quit(save=False)

    # ---------------------------------------------------------------- loop
    def _tick(self) -> None:
        now = time.monotonic()
        visible = self.root.state() != "iconic"
        s = self.settings
        self.thr_label.configure(text=f"{s['threshold']:.0f}")
        self.calm_label.configure(text=f"{s['calm_seconds']:.1f}s")
        self.vol_label.configure(text=f"{s['volume']:.0f}%")
        self.gate_label.configure(text="Off" if s["min_level_db"] <= GATE_OFF else f"{s['min_level_db']:.0f} dB")
        if self._typing is not None and now >= self._typing_end:
            self._finish_typing()
        self.slur_status_label.configure(text=f"Status: {self.slur_status}")

        self._fun_tick(now)
        with self._lock:
            latest = self._latest
        if not self.engine.running or latest is None or self.analyzer is None:
            self.status_label.configure(text="Not listening", fg=DIM)
            self._overlay_update(now, None)
            if visible:
                self._draw(0, s["threshold"])
            self.root.after(150, self._tick)
            return
        r, hold = latest

        # Mic unplugged / stalled: retry every few seconds.
        if now - self.engine.last_block_time > 3 and now > self._restart_at:
            self._restart_at = now + 5
            self.log.warning("No audio from microphone for 3s - restarting audio")
            self.status_label.configure(text="Mic lost - retrying...", fg=YELLOW)
            self._refresh_device_lists()
            try:
                self.start_audio()
            except Exception:
                pass
            self.root.after(250, self._tick)
            return

        score = r.score
        self.history.append((now, score))
        while self.history and now - self.history[0][0] > HISTORY_SECONDS:
            self.history.popleft()

        if self._calib_end is not None:
            left = self._calib_end - now
            self.status_label.configure(text=f"Calibrating... {max(0, math.ceil(left))}", fg=YELLOW)
            self.sub_label.configure(text="Read something aloud in your normal, relaxed voice.")
            if left <= 0:
                self._finish_calibration()
        elif self._typing is None:     # no alarm while measuring the keyboard
            self._update_alarm(score, s["threshold"], now)

        self._overlay_update(now, score)
        if self._timeout_until > now:
            self.sub_label.configure(text=f"Time-out: you're muted in voice chat for {math.ceil(self._timeout_until - now)} s", fg=RED)
        elif self._slur_flash and now - self._slur_flash[0] < 2.5:
            self.sub_label.configure(text=f"Slur detected: {self._slur_flash[1]}", fg=RED)
        elif self._slur_flash or self.sub_label.cget("text").startswith("Time-out"):
            self._slur_flash = None
            self.sub_label.configure(text="", fg=DIM)

        if visible:
            self._draw(score, s["threshold"])
            if self._typing is not None:
                self.level_now.configure(text=f"Measuring... {max(0, math.ceil(self._typing_end - now))}  (type now, don't talk)", fg=YELLOW)
            elif r.level_db <= self._gate_db:
                self.level_now.configure(text=f"Mic now: {r.level_db:.0f} dB - ignored", fg=DIM)
            else:
                self.level_now.configure(text=f"Mic now: {r.level_db:.0f} dB - heard", fg=GREEN)
            z = r.z or {}
            pitch = f"{r.pitch_hz:4.0f}Hz" if r.pitch_hz else "  -   "
            self.details.configure(text=(f"level {r.level_db:6.1f}dB  pitch {pitch}  loud {z.get('loud', 0):+.1f}  "
                                         f"pitch {z.get('pitch', 0):+.1f}  harsh {z.get('harsh', 0):+.1f}  "
                                         f"swing {z.get('var', 0):+.1f}" + ("  [ignoring: alarm playing]" if hold else "")))
            st = self.events.today
            slurs = f"  -  {st['slurs']} slur{'s' if st['slurs'] != 1 else ''}" if s["slur_enabled"] or st["slurs"] else ""
            jar = f"  -  jar: {fun.fmt_money(self.fun.state['jar'], s['jar_currency'])}" if s["jar_enabled"] else ""
            self.stats_label.configure(text=f"Today: {st['episodes']} anger episode{'s' if st['episodes'] != 1 else ''} "
                                            f"({fmt_duration(st['anger_seconds'])} of alarm){slurs}{jar}  -  "
                                            f"calm streak {fmt_duration(self.fun.streak)}")
        self.root.after(66 if visible else 250, self._tick)

    def _update_alarm(self, score: float, thr: float, now: float) -> None:
        if not self.alarming:
            if score >= thr:
                self._set_alarm(True)
        else:
            self.events.update_episode(score)
            if score < thr - HYSTERESIS:
                if self._calm_since is None:
                    self._calm_since = now
                elif now - self._calm_since >= self.settings["calm_seconds"]:
                    self._set_alarm(False, calmed=True)
            else:
                self._calm_since = None
        self.alarm.intensity = max(0.0, (score - thr) / max(1.0, 100 - thr))
        flashing = self._slur_flash is not None or self._timeout_until > now

        if self.alarming:
            if self._calm_since is not None:
                left = self.settings["calm_seconds"] - (now - self._calm_since)
                self.status_label.configure(text="Calming down...", fg=YELLOW)
                if not flashing:
                    self.sub_label.configure(text=f"Stay calm for {max(0, left):.1f}s more", fg=DIM)
            else:
                self.status_label.configure(text="CALM DOWN", fg=RED)
                if not flashing:
                    self.sub_label.configure(text="Take a breath. Lower your voice.", fg=DIM)
        else:
            if score < thr * 0.5:
                label, color = "Calm", GREEN
            elif score < thr * 0.8:
                label, color = "Getting heated", YELLOW
            else:
                label, color = "Careful...", lerp_color(YELLOW, RED, 0.5)
            self.status_label.configure(text=label, fg=color)
            if not flashing and self.sub_label.cget("text").startswith(("Take a breath", "Stay calm", "Read something")):
                self.sub_label.configure(text="")

    # ---------------------------------------------------------------- fun
    def _fun_tick(self, now: float) -> None:
        s = self.settings
        dt, self._last_tick = now - self._last_tick, now
        while True:
            try:
                kind, arg = self._ui_q.get_nowait()
            except queue.Empty:
                break
            if kind == "word":
                alarming, word_kind, lang, span = arg
                self._achieved(self.fun.word(alarming, s["jar_fine_word"] if s["jar_enabled"] else 0.0))
                self._ch("word", kind=word_kind, lang=lang, alarming=alarming, words_today=self.fun.words_today)
                self._punish(word_kind)
                if s["replay_enabled"]:
                    if span:
                        self._play_replay(span, "bad word")
                    else:
                        self.log.info("Instant replay skipped (bad word): no timing for the word")
            elif kind == "ev":
                self._ch(arg)
            elif kind == "sounds_added":
                self._sound_folder_done(*arg)
        vm = self.engine.vmic
        if self._timeout_until and now >= self._timeout_until:
            self._timeout_until = 0.0
            if vm is not None:
                self.alarm.play_once("Unmute", speakers=True, vmic=True)
            if self._fx_pending:
                self._fx_mode, secs = self._fx_pending
                self._fx_until = now + secs
                self._fx_pending = None
        mode, intensity = "off", 0.0
        if now < self._fx_until:
            mode, intensity = self._fx_mode, 0.6
        elif self.alarming and s["anger_effect"] != "off":
            mode = self._episode_fx if s["anger_effect"] == "random" else s["anger_effect"]
            intensity = self.alarm.intensity
        if vm is None:
            mode = "off"
        self.engine.fx_mode, self.engine.fx_intensity = mode, intensity
        if mode != self._last_fx:
            self._last_fx = mode
            if mode != "off":
                self._ch("effect", mode=mode)
        self._chaos_tick(now, vm)
        want_hold = bool(vm is not None and ((s["hold_music"] and self.alarming and now - self._alarm_started > 1.5)
                                             or now < self._chaos_hold_until))
        if want_hold and self._hold_sink is not vm:
            clip, _ = self.library.render("Hold music", 0.0, False)
            vm.start_loop(clip, 0.5 * self.alarm.volume)
            if self._hold_sink is None:
                self.alarm.play_once(f"@hold:{s['voice_lang']}", speakers=False, vmic=True)
                self._ch("hold")
            self._hold_sink = vm
        elif not want_hold and self._hold_sink is not None:
            self._hold_sink.stop_loop()
            self._hold_sink = None
        self._achieved(self.fun.tick(dt, self.engine.running, self.alarming, mode == "chipmunk"))
        self.challenges.roll(s)
        self._ch_notes(self.challenges.tick(dt, self.engine.running, self.alarming))
        if self.root.state() != "iconic":
            self.jar_label.configure(text=f"In the jar: {fun.fmt_money(self.fun.state['jar'], s['jar_currency'])}"
                                          f"   (paid so far: {fun.fmt_money(self.fun.state['jar_paid'], s['jar_currency'])})")
            note = "" if vm is not None else ("Voice chat isn't set up (Voice chat tab), so these do nothing yet." if not s["vmic_enabled"]
                                              else "Voice chat is on but not working right now (check the Voice chat tab).")
            self.pranks_note.configure(text=note)
        self._shake(now)
        self._flash(now)

    def _chaos_tick(self, now: float, vm) -> None:
        s = self.settings
        if not (s["chaos_enabled"] and self.engine.running and vm is not None and not self.alarming
                and now >= self._timeout_until and self._calib_end is None and self._typing is None):
            self._chaos_next = 0.0
            return
        mean = CHAOS_MEAN.get(s["chaos_freq"], 480)
        if self._chaos_next == 0.0:
            self._chaos_next = now + min(3 * mean, max(0.25 * mean, random.expovariate(1 / mean)))
        elif now >= self._chaos_next:
            self._chaos_next = 0.0
            self._chaos(now)

    def _chaos(self, now: float) -> None:
        """One random harmless prank, heard in voice chat (and on the speakers)."""
        lang = self.settings["voice_lang"]
        kind = random.choice(["sound", "sound", "effect", "effect", "fakemute", "hold", "line", "applause", "fanfare"])
        a = self.alarm
        if kind == "sound":
            name = random.choice(snd.FUNNY)
            a.play_once(name, speakers=True, vmic=True)
            msg = name.lower()
        elif kind == "effect":
            self._fx_mode, self._fx_until = random.choice(["chipmunk", "demon", "robot", "echo"]), now + 8
            msg = f"{self._fx_mode} voice for 8 seconds"
        elif kind == "fakemute":
            for name in ("Mute", f"@muted:{lang}", f"@kidding:{lang}"):
                a.play_once(name, speakers=True, vmic=True)
            msg = "fake time-out"
        elif kind == "hold":
            self._chaos_hold_until = now + 10
            msg = "10 seconds of hold music"
        elif kind == "line":
            a.play_once("Voice: Swedish" if lang == "sv" else "Voice: English", speakers=True, vmic=True,
                        intensity=random.random())
            msg = "a random \"calm down\""
        elif kind == "applause":
            a.play_once(random.choice(["Applause", "Slow clap"]), speakers=True, vmic=True)
            msg = "applause out of nowhere"
        else:
            a.play_once("Achievement", speakers=True, vmic=True)
            msg = "a fake achievement fanfare"
        self.log.info("Chaos: %s", msg)
        self.show_toast(f"Chaos mode: {msg}", 4000)
        self._ch("chaos")

    # ---------------------------------------------------------------- challenges, bingo, overlay, wrapped
    def _ch(self, name: str, **kw) -> None:
        try:
            self._ch_notes(self.challenges.event(name, **kw))
        except Exception:
            self.log.exception("Challenge event %s failed", name)

    def _ch_notes(self, notes: list[tuple]) -> None:
        if not notes:
            return
        s = self.settings
        self._save_soon()
        for note in notes:
            if note[0] == "challenge":
                self.log.info("Challenge done: %s", note[1])
                extra = ""
                if s["jar_enabled"] and self.fun.state["jar"] > 0 and s["jar_fine_word"] > 0:
                    off = min(self.fun.state["jar"], s["jar_fine_word"])
                    self.fun.state["jar"] = round(self.fun.state["jar"] - off, 2)
                    extra = f"  (-{fun.fmt_money(off, s['jar_currency'])} off the swear jar)"
                self.show_toast(f"\u2714  Challenge done: {note[1]}{extra}")
                self._achieved(self.fun.unlock("challenge"), quiet=True)
                if s["achievement_sound"]:
                    self.alarm.play_once("Achievement", speakers=True, vmic=False)
            elif note[0] == "all_three":
                self._achieved(self.fun.unlock("all_three"))
            elif note[0] == "bingo":
                self.log.info("Bingo: %d line(s)", note[1])
                self.show_toast(f"\u2605  BINGO!  {note[1]} line{'s' if note[1] > 1 else ''} on your rage bingo card")
                self._achieved(self.fun.unlock("bingo"), quiet=True)
                if s["achievement_sound"]:
                    self.alarm.play_once("Achievement", speakers=True, vmic=False)
            elif note[0] == "blackout":
                self._achieved(self.fun.unlock("blackout"))
            elif note[0] == "cell" and self._toast_job is None:
                self.show_toast(f"Bingo square: {note[1]}", 3000)

    def _open_challenges(self) -> None:
        win = getattr(self, "_ch_win", None)
        if win is not None and win.winfo_exists():
            win.lift()
            return
        self._ch_win = ChallengesWindow(self)

    def _sync_overlay(self) -> None:
        s = self.settings
        if s["overlay_enabled"] and self.overlay is None:
            self.overlay = ov_mod.Overlay(self.root, s["overlay_pos"], self._overlay_moved,
                                          lambda: self.vars["overlay_locked"].set(True),
                                          lambda: self.vars["overlay_enabled"].set(False))
            self.overlay.update_idletasks()
            self.overlay.set_locked(bool(s["overlay_locked"]))
        elif not s["overlay_enabled"] and self.overlay is not None:
            self.overlay.destroy()
            self.overlay = None
        if self.overlay is not None and self.overlay.locked != bool(s["overlay_locked"]):
            self.overlay.set_locked(bool(s["overlay_locked"]))

    def _overlay_moved(self, pos: str) -> None:
        self.settings["overlay_pos"] = pos
        self._save_soon()

    def _overlay_update(self, now: float, score: float | None) -> None:
        ov = self.overlay
        if ov is None:
            return
        s = self.settings
        if self._timeout_until > now:
            status, color = f"MUTED  {math.ceil(self._timeout_until - now)} s", RED
        else:
            status, color = self.status_label.cget("text"), self.status_label.cget("fg")
        info = []
        if s["slur_enabled"]:
            info.append(f"{self.events.today['slurs']} bad words")
        if s["jar_enabled"]:
            info.append(f"jar {fun.fmt_money(self.fun.state['jar'], s['jar_currency'])}")
        if self.engine.running:
            info.append(f"calm {fmt_duration(self.fun.streak)}")
        try:
            ov.show(status, score, s["threshold"], self.alarming, self._flash_on, "  \u00b7  ".join(info), color)
        except tk.TclError:
            self.overlay = None

    def wrapped_menu(self, button, show_words: bool = False) -> None:
        m = tk.Menu(self.root, tearoff=0)
        for key, (label, _) in wrapped.PERIODS.items():
            m.add_command(label=label, command=lambda k=key: self.open_wrapped(k, show_words))
        m.tk_popup(button.winfo_rootx(), button.winfo_rooty() + button.winfo_height())

    def open_wrapped(self, period: str, show_words: bool = False) -> None:
        s = self.settings
        try:
            st = wrapped.stats(self.events.rows(), period)
            page = wrapped.build_html(st, self.fun.state, s["jar_currency"], show_words, fun.TITLES, VERSION)
            path = LOG_DIR / "rage-wrapped.html"
            path.write_text(page, encoding="utf-8")
        except Exception as e:
            self.log.exception("Rage Wrapped failed")
            messagebox.showerror("Rage Wrapped", f"Couldn't make the report:\n{e}")
            return
        self.log.info("Rage Wrapped (%s) written", period)
        webbrowser.open(path.as_uri())

    def _achieved(self, ids: list[str], quiet: bool = False) -> None:
        if not ids:
            return
        self._save_soon()
        for aid in ids:
            self.log.info("Achievement unlocked: %s", aid)
        self._ch("achievement")
        if quiet:
            return
        if len(ids) == 1:
            self.show_toast(f"\u2605  Achievement unlocked: {fun.TITLES[ids[0]]}  -  {fun.DESCRIPTIONS[ids[0]]}")
        else:
            self.show_toast(f"\u2605  Achievements unlocked: {', '.join(fun.TITLES[a] for a in ids)}")
        s = self.settings
        if s["achievement_sound"]:
            vm = bool(s["achievement_to_vmic"] and s["vmic_enabled"] and self.engine.vmic is not None)
            self.alarm.play_once("Achievement", speakers=True, vmic=vm)

    def show_toast(self, text: str, ms: int = 6000) -> None:
        self.toast.configure(text=text)
        self.toast.pack(fill="x", before=self.status_label)
        if self._toast_job:
            self.root.after_cancel(self._toast_job)
        self._toast_job = self.root.after(ms, lambda: (self.toast.pack_forget(), setattr(self, "_toast_job", None)))

    def empty_jar(self) -> None:
        cur = self.settings["jar_currency"]
        owed = self.fun.state["jar"]
        if owed <= 0:
            messagebox.showinfo("Swear jar", "The jar is already empty. Keep it that way!")
            return
        if not messagebox.askyesno("Swear jar", f"Did you really pay {fun.fmt_money(owed, cur)}?"):
            return
        self.events.jar_paid(fun.fmt_money(owed, cur))
        self._achieved(self.fun.empty_jar())
        self._ch("jar_paid")
        self._save_soon()

    def _window_pos(self) -> tuple[int, int] | None:
        m = re.match(r"\d+x\d+([+-]-?\d+)([+-]-?\d+)", self.root.geometry())
        return (int(m.group(1)), int(m.group(2))) if m else None

    def _shake(self, now: float) -> None:
        s = self.settings
        phase = now - self._alarm_started
        active = (self.alarming and s["shake_window"] and self._calm_since is None and self._calib_end is None
                  and self.root.state() == "normal" and (phase < 1.2 or phase % 3.0 < 0.35))
        if active:
            if self._shake_base is None:
                self._shake_base = self._window_pos()
                if self._shake_base is None:
                    return
            amp = int(3 + 8 * self.alarm.intensity)
            x, y = self._shake_base
            self.root.geometry(f"+{x + random.randint(-amp, amp)}+{y + random.randint(-amp, amp)}")
        elif self._shake_base is not None:
            x, y = self._shake_base
            self._shake_base = None
            self.root.geometry(f"+{x}+{y}")

    def _flash(self, now: float) -> None:
        want = self.alarming and self.settings["flash_window"] and self._calm_since is None
        on = want and int((now - self._alarm_started) / 0.25) % 2 == 0
        if on == self._flash_on:
            return
        self._flash_on = on
        color = FLASH_RED if on else BG
        for w in (self.root, self.status_label, self.sub_label, self.meter):
            w.configure(bg=color)

    # ---------------------------------------------------------------- VB-Cable
    def install_vb_cable(self) -> None:
        cable = guess_virtual_cable()
        if cable and not messagebox.askyesno("VB-Cable", f"A virtual cable is already installed ({cable}).\n\nInstall VB-Cable anyway?"):
            return
        if not messagebox.askokcancel("VB-Cable", "This downloads the free VB-Cable driver from vb-audio.com (about 1.3 MB) "
                                      "and opens its installer.\n\nWindows asks for permission, then click \"Install Driver\" "
                                      "and restart the PC afterwards."):
            return
        self.sub_label.configure(text="Downloading VB-Cable...", fg=DIM)

        def work():
            try:
                exe = download_vb_cable(self.log)
                self.root.after(0, lambda: self._run_vb_installer(exe))
            except Exception as e:
                self.log.exception("VB-Cable download failed")
                self.root.after(0, lambda err=e: self._vb_failed(err))
        threading.Thread(target=work, daemon=True).start()

    def _vb_failed(self, e: Exception) -> None:
        self.sub_label.configure(text="")
        if messagebox.askyesno("VB-Cable", f"Couldn't install VB-Cable automatically:\n{e}\n\nOpen the download page instead?"):
            webbrowser.open(VB_CABLE_URL)

    def _run_vb_installer(self, exe: Path) -> None:
        self.sub_label.configure(text="")
        try:
            from ctypes import windll
            rc = windll.shell32.ShellExecuteW(None, "runas", str(exe), None, str(exe.parent), 1)
        except Exception as e:
            rc, err = 0, e
        else:
            err = None
        if rc <= 32:
            self._vb_failed(err or RuntimeError("the installer didn't start (permission refused?)"))
            return
        self.log.info("VB-Cable installer started: %s", exe)
        messagebox.showinfo("VB-Cable", "In the VB-Audio window, click \"Install Driver\".\n\nThen restart your PC. After that, "
                                        "pick \"CABLE Input\" on the Voice chat tab, and \"CABLE Output\" as your microphone in Discord.")

    # ---------------------------------------------------------------- settings export / import
    def export_settings(self) -> None:
        path = filedialog.asksaveasfilename(title="Export settings", defaultextension=".zip",
                                            initialfile=f"AngerManagement-settings-{time.strftime('%Y-%m-%d')}.zip",
                                            filetypes=[("Settings file", "*.zip")])
        if not path:
            return
        self.save_settings()
        s = self.settings
        try:
            with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
                z.writestr("settings.json", json.dumps({"app": "AngerManagement", "version": VERSION, "settings": s}, indent=2))
                words = APP_DIR / sd_mod.WORD_FILE
                if words.exists():
                    z.write(words, sd_mod.WORD_FILE)
                for name in {s["sound"], s["slur_sound"], *s["soundboard"]} - {""}:
                    f = APP_DIR / "sounds" / name
                    if not self.library.is_builtin(name) and f.is_file():
                        z.write(f, f"sounds/{name}")
        except Exception as e:
            self.log.exception("Export failed")
            messagebox.showerror("Export settings", f"Couldn't export:\n{e}")
            return
        self.log.info("Exported settings to %s", path)
        messagebox.showinfo("Export settings", "Settings exported. On another computer: App tab -> Import settings...\n\n"
                                               "Microphone and speaker choices, voice calibration and achievements stay on each computer.")

    def import_settings(self) -> None:
        path = filedialog.askopenfilename(title="Import settings", filetypes=[("Settings file", "*.zip *.json")])
        if not path:
            return
        try:
            words = None
            sounds: dict[str, bytes] = {}
            if path.lower().endswith(".json"):
                data = json.loads(Path(path).read_text(encoding="utf-8"))
            else:
                with zipfile.ZipFile(path) as z:
                    data = json.loads(z.read("settings.json").decode("utf-8"))
                    if sd_mod.WORD_FILE in z.namelist():
                        words = z.read(sd_mod.WORD_FILE).decode("utf-8")
                    for n in z.namelist():
                        base = n.rsplit("/", 1)[-1]
                        if n.startswith("sounds/") and base and not base.startswith("_") and Path(base).suffix.lower() in (".mp3", ".wav", ".ogg", ".flac"):
                            sounds[base] = z.read(n)
            incoming = data.get("settings", data)
            if not isinstance(incoming, dict) or "threshold" not in incoming:
                raise ValueError("no Anger Management settings in that file")
        except Exception as e:
            messagebox.showerror("Import settings", f"That isn't an Anger Management settings file:\n{e}")
            return
        use_calib = False
        if incoming.get("baseline"):
            use_calib = messagebox.askyesno("Import settings", "The file also has a voice calibration. Use it?\n\n"
                                            "Only say yes if it's YOUR voice (your own export). Otherwise keep your own calibration.")
        if not messagebox.askyesno("Import settings", "Replace your settings with the ones in this file?\n\n"
                                   "Your microphone, speakers, virtual cable and achievements are kept."
                                   + ("\nYour word list will be replaced too (the old one is saved as blocked_words.txt.bak)." if words else "")):
            return
        s = self.settings
        for k, v in incoming.items():
            if k in DEFAULTS and k not in LOCAL_KEYS and _compatible(k, v):
                s[k] = float(v) if isinstance(DEFAULTS[k], float) else v
        if use_calib:
            s["baseline"] = incoming["baseline"]
            self.baseline = Baseline.from_dict(incoming["baseline"])
            if self.analyzer is not None:
                self.analyzer.baseline = self.baseline
        if words is not None:
            wf = APP_DIR / sd_mod.WORD_FILE
            if wf.exists():
                shutil.copy2(wf, wf.with_name(wf.name + ".bak"))
            wf.write_text(words, encoding="utf-8")
        for name, blob in sounds.items():
            dest = APP_DIR / "sounds" / name
            if not dest.exists():
                dest.write_bytes(blob)
        self.log.info("Imported settings from %s", path)
        self.apply_settings(restart_audio=True)
        messagebox.showinfo("Import settings", "Settings imported.")

    # ---------------------------------------------------------------- drawing (cheap: items are moved, not recreated)
    def _layout_meter(self) -> None:
        c = self.meter
        c.delete("all")
        w, h = c.winfo_width(), c.winfo_height()
        if w < 10:
            return
        top, bot = 8, h - 8
        steps = 60
        for i in range(steps):
            c.create_rectangle(w * i / steps, top, w * (i + 1) / steps + 1, bot, fill=score_color(100 * i / steps), outline="")
        self._m_cover = c.create_rectangle(0, top, w, bot, fill=PANEL, outline="")
        self._m_thr = c.create_line(0, 0, 0, h, fill=FG, width=2)
        self._m_text = c.create_text(0, h / 2, text="", fill=FG, font=("Segoe UI", 12, "bold"))
        self._m_size = (w, h)

    def _draw(self, score: float, thr: float) -> None:
        c = self.meter
        if getattr(self, "_m_size", None) != (c.winfo_width(), c.winfo_height()):
            self._layout_meter()
        if getattr(self, "_m_size", None):
            w, h = self._m_size
            fx = w * score / 100
            c.coords(self._m_cover, fx, 8, w, h - 8)
            c.coords(self._m_thr, w * thr / 100, 0, w * thr / 100, h)
            inside = fx > 40
            c.coords(self._m_text, (fx - 6) if inside else (fx + 6), h / 2)
            c.itemconfigure(self._m_text, text=f"{score:.0f}", anchor="e" if inside else "w", fill=BG if inside else FG)

        g = self.graph
        w, h = g.winfo_width(), g.winfo_height()
        if w < 10:
            return
        y = lambda v: h - 6 - (h - 12) * v / 100
        if self._graph_thr is None:
            self._graph_thr = g.create_line(0, 0, 0, 0, fill=RED, dash=(4, 4))
            self._graph_label = g.create_text(6, 0, text="threshold", anchor="w", fill=RED, font=("Segoe UI", 8))
            g.create_text(w - 6, 8, text=f"last {HISTORY_SECONDS}s", anchor="ne", fill=DIM, font=("Segoe UI", 8), tags="corner")
            self._graph_line = g.create_line(0, 0, 0, 0, fill=GREEN, width=2)
        g.coords(self._graph_thr, 0, y(thr), w, y(thr))
        g.coords(self._graph_label, 6, y(thr) - 8)
        g.coords("corner", w - 6, 8)
        now = time.monotonic()
        pts = []
        for t, v in self.history:
            pts += [w - (now - t) / HISTORY_SECONDS * w, y(v)]
        if len(pts) >= 4:
            g.coords(self._graph_line, *pts)
            g.itemconfigure(self._graph_line, fill=score_color(self.history[-1][1]))

    def _quit(self, save: bool = True) -> None:
        if self._shake_base is not None:
            x, y = self._shake_base
            self._shake_base = None
            self.root.geometry(f"+{x}+{y}")
        if self.alarming:
            self._set_alarm(False)
        if save:
            self.save_settings()
        if self.detector:
            self.detector.stop()
        if self._hotkeys is not None:
            self._hotkeys.stop()
        if self.overlay is not None:
            self.overlay.destroy()
        self.alarm.stop()
        self.engine.stop()
        self.log.info("Exiting")
        self.root.destroy()


def selftest() -> int:
    """Check that the runtime works (devices, MP3, sounds, Tk, speech). Writes logs/selftest.txt."""
    lines, ok = [], True

    def step(name, fn):
        nonlocal ok
        t0 = time.perf_counter()
        try:
            res = fn()
            lines.append(f"OK    {name} ({time.perf_counter() - t0:.2f}s) {res or ''}")
        except Exception as e:
            ok = False
            lines.append(f"FAIL  {name}: {type(e).__name__}: {e}")

    lines.append(f"Anger Management {VERSION}, runtime {updater.runtime_version()}, Python {sys.version.split()[0]}")
    import sounddevice
    import soundfile

    step("audio devices", lambda: f"{len(list_devices('input'))} inputs, {len(list_devices('output'))} outputs")
    step("mp3 support", lambda: "yes" if "MP3" in soundfile.available_formats() else (_ for _ in ()).throw(RuntimeError("no MP3")))
    step("built-in sounds", lambda: ", ".join(n for n in SoundLibrary(APP_DIR / "sounds").names() if SoundLibrary(APP_DIR / "sounds").render(n, 0.5)[0].size))

    def tk_check():
        r = tk.Tk()
        r.withdraw()
        r.update()
        r.destroy()
    step("window toolkit", tk_check)
    step("speech software", lambda: "installed" if sd_mod.speech_deps_installed() else "not installed")

    def whisper():
        present = [(l, r) for (l, q), r in sd_mod.MODELS.items() if sd_mod.model_present(APP_DIR, r)]
        if not present:
            return "no models downloaded (skipped)"
        from faster_whisper import WhisperModel
        lang, repo = present[0]
        m = WhisperModel(repo, device="cpu", compute_type="int8", cpu_threads=2,
                         download_root=str(sd_mod.models_dir(APP_DIR)), local_files_only=True)
        segs, _ = m.transcribe(np.zeros(16000, np.float32), language=lang, beam_size=1, without_timestamps=True)
        list(segs)
        return f"{repo} loaded and ran"
    step("speech model", whisper)
    LOG_DIR.mkdir(exist_ok=True)
    (LOG_DIR / "selftest.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return 0 if ok else 1


def main() -> None:
    if "--selftest" in sys.argv:
        sys.exit(selftest())
    try:
        from ctypes import windll
        windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        pass
    root = tk.Tk()
    App(root, minimized="--minimized" in sys.argv)
    root.mainloop()


if __name__ == "__main__":
    main()
