"""
Component tests (no microphone or speakers needed):

    .venv\\Scripts\\python test_components.py
"""

import logging
import shutil
import sys
import tempfile
import time
import zipfile
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

import soundfile as sf  # noqa: E402

import updater  # noqa: E402
from audio_io import Passthrough, Resampler  # noqa: E402
from logbook import EventLog  # noqa: E402
from slur_detector import WordMatcher, build_matcher, builtin_lists, mask  # noqa: E402
from sounds import BUILTINS, REF_SR, SoundLibrary  # noqa: E402

log = logging.getLogger("test")
passed = 0


def check(cond, msg):
    global passed
    if not cond:
        raise AssertionError(msg)
    passed += 1


def test_sounds(tmp: Path):
    lib = SoundLibrary(tmp / "sounds")
    for name in BUILTINS:
        clip, gap = lib.render(name, 0.5)
        check(len(clip) > 0 and np.max(np.abs(clip)) <= 1.0 and gap >= 0, f"builtin {name}")
    calm, _ = lib.render("Beep", 0.0)
    angry, gap_angry = lib.render("Beep", 1.0)
    _, gap_calm = lib.render("Beep", 0.0)
    check(gap_angry < gap_calm, "escalation shortens the gap")

    src = tmp / "my horn.mp3"
    sf.write(str(src), (0.5 * np.sin(2 * np.pi * 300 * np.arange(22050) / 22050)).astype("float32"), 22050, format="MP3")
    name = lib.add_file(src)
    check(name in lib.names(), "mp3 added to library")
    clip, _ = lib.render(name, 0.0, escalate=False)
    check(abs(len(clip) / REF_SR - 1.0) < 0.1, f"mp3 decoded ~1s (got {len(clip) / REF_SR:.2f}s)")
    fast, _ = lib.render(name, 1.0, escalate=True)
    check(len(fast) < len(clip) * 0.75, "escalated mp3 plays faster")
    check(lib.render("missing.mp3", 0.5)[0].size > 0, "missing file falls back to beep")


def test_passthrough():
    sr = 48000
    pt = Passthrough(sr)
    ramp = np.arange(sr * 2, dtype=np.float32)
    out = []
    w = 0
    for _ in range(80):              # input blocks of 2048, output reads of 480 (different clocks)
        pt.write(ramp[w : w + 2048])
        w += 2048
        for _ in range(4):
            out.append(pt.read(480))
    data = np.concatenate(out)
    nz = data[data > 0]
    steps = np.diff(nz)
    check(len(nz) > sr, "passthrough delivers audio")
    check(np.mean(steps == 1) > 0.99, "passthrough audio is continuous")


def test_resampler():
    src = 44100
    r = Resampler(src, 16000)
    x = np.sin(2 * np.pi * 440 * np.arange(src * 2) / src).astype(np.float32)
    y = np.concatenate([r.process(x[i : i + 2048]) for i in range(0, len(x), 2048)])
    check(abs(len(y) - 32000) < 40, f"resampled length ({len(y)})")
    spec = np.abs(np.fft.rfft(y[4000:20000]))
    peak = np.argmax(spec) * 16000 / 16000
    check(abs(peak - 440) < 3, f"resampled tone stays at 440 Hz (got {peak:.1f})")


def test_matcher(tmp: Path):
    lists = builtin_lists()
    for key in ("slurs_en", "slurs_sv", "swears_en", "swears_sv"):
        check(len(lists[key]) > 5, f"builtin list {key}")
    sv_root = next(e[:-1] for e in lists["slurs_sv"] if e.endswith("*") and len(e) > 6)
    en_exact = next(e for e in lists["slurs_en"] if not e.endswith("*"))
    m = WordMatcher(lists["slurs_sv"] + lists["slurs_en"])
    check(m.find(f"din jävla {sv_root}en!") == [sv_root + "en"], "prefix + Swedish ending")
    check(m.find(f"Hej, {en_exact.upper()}.") == [en_exact], "case and punctuation")
    half = len(sv_root) // 2
    check(m.find(f"en {sv_root[:half]} {sv_root[half:]}") == [sv_root], "word split in two is joined")
    clean = ("Jag tycker att vi borde gå till affären. Det satt en lapp på dörren och golvet var flata plattor. "
             "I really think we should go to the store later today. Mongoliet är ett land.")
    check(m.find(clean) == [], f"no false hits on clean text (got {m.find(clean)})")
    # Ordinary words that look like list entries (regression guard for prefix matches).
    lookalikes = ("transaktion transport babbel babbla dagordning sambo sambon polacker damp poof lappar "
                  "heebie-jeebies yiddish nigh tardy wiggle japp apan flata homogen mongoliet")
    check(m.find(lookalikes) == [], f"no false hits on look-alike words (got {m.find(lookalikes)})")
    new_sv = next(e for e in lists["slurs_sv"] if e.startswith("trans"))
    check(m.find(f"din {new_sv}") == [new_sv.rstrip('*')], "added Swedish words are matched")
    check(mask("abcdef") == "a****f", "mask")

    app = tmp / "app"
    app.mkdir()
    (app / "blocked_words.txt").write_text(f"idiot*\n-{en_exact}\n", encoding="utf-8")
    m2 = build_matcher(app, ["en"], include_swears=False)
    check(m2.find("what an idioten") == ["idioten"], "custom prefix word")
    check(m2.find(en_exact) == [], "custom removal of builtin word")


def test_updater(tmp: Path):
    # Build a real update zip from this folder.
    import tools.make_update as mu

    zpath = mu.build()
    check(zpath.exists(), "update zip built")
    with zipfile.ZipFile(zpath) as z:
        names = z.namelist()
    check("app.py" in names and "settings.json" not in names and not any(n.startswith(("logs/", "models/", ".venv/")) for n in names),
          "zip has code, not user data")

    # An "installed" copy on another computer, with user data and an older version.
    inst = tmp / "installed"
    inst.mkdir()
    (inst / "version.py").write_text('VERSION = "1.0.0"\n')
    (inst / "app.py").write_text("old app")
    (inst / "settings.json").write_text('{"threshold": 42}')
    (inst / "blocked_words.txt").write_text("mine\n")
    (inst / "sounds").mkdir()
    (inst / "sounds" / "user.mp3").write_bytes(b"user sound")
    (inst / "sounds" / "_voice-std-sv-a0-1.mp3").write_bytes(b"old clip")
    check("word_editor.py" in names and "fun.py" in names and "hotkeys.py" in names
          and "sounds/_voice-std-sv-a0-1.mp3" in names and "sounds/_voice-robot-en-muted-1.mp3" in names,
          "zip has new modules and voices")
    old, new, changed = updater.install_zip(zpath, inst)
    check((inst / "sounds" / "_voice-std-sv-a0-1.mp3").read_bytes() == (ROOT / "sounds" / "_voice-std-sv-a0-1.mp3").read_bytes(),
          "app voice clips replaced")
    check(old == "1.0.0" and new == updater.current_version(ROOT), "versions reported")
    check((inst / "app.py").read_text(encoding="utf-8") == (ROOT / "app.py").read_text(encoding="utf-8"), "code replaced")
    check((inst / "settings.json").read_text() == '{"threshold": 42}', "settings kept")
    check((inst / "blocked_words.txt").read_text() == "mine\n", "word list kept")
    check((inst / "sounds" / "user.mp3").read_bytes() == b"user sound", "user sound kept")
    backups = list((inst / "backups").iterdir())
    check(len(backups) == 1 and (backups[0] / "app.py").read_text() == "old app", "old version backed up")

    # GitHub-style zip (files under repo-main/) plus hostile paths.
    gz = tmp / "gh.zip"
    with zipfile.ZipFile(gz, "w") as z:
        z.writestr("repo-main/anger_detector.py", "x = 1\n")
        z.writestr("repo-main/version.py", 'VERSION = "9.9.9"\n')
        z.writestr("repo-main/../evil.py", "bad")
        z.writestr("repo-main/settings.json", "{}")
        z.writestr("repo-main/.venv/x.py", "bad")
    check(updater.inspect_zip(gz) == ("9.9.9", 1), "GitHub zip version")
    updater.install_zip(gz, inst)
    check(not (tmp / "evil.py").exists() and (inst / "settings.json").read_text() == '{"threshold": 42}'
          and not (inst / ".venv").exists(), "unsafe paths and user files skipped")
    check(updater.parse_version("1.10.0") > updater.parse_version("1.9.3"), "version compare")

    # Running as the exe: dev files are skipped, .bat endings fixed, newer-runtime updates refused.
    exe_dir = tmp / "exe_install"
    exe_dir.mkdir()
    (exe_dir / "version.py").write_text('VERSION = "1.0.0"\n')
    sys.anger_runtime = 1
    try:
        updater.install_zip(zpath, exe_dir)
        check((exe_dir / "app.py").exists() and not (exe_dir / "run.bat").exists() and not (exe_dir / "tools").exists()
              and not any(exe_dir.glob("test_*.py")), "exe install skips dev-only files")
        nz = tmp / "needs_new_exe.zip"
        with zipfile.ZipFile(nz, "w") as z:
            z.writestr("anger_detector.py", "x = 1\n")
            z.writestr("version.py", 'VERSION = "5.0.0"\nMIN_RUNTIME = 2\n')
        check(updater.inspect_zip(nz) == ("5.0.0", 2), "min runtime read from zip")
        try:
            updater.install_zip(nz, exe_dir)
            check(False, "update needing a newer exe is refused")
        except updater.RuntimeTooOld:
            check(updater.current_version(exe_dir) != "5.0.0", "update needing a newer exe is refused")
    finally:
        del sys.anger_runtime
    src_dir = tmp / "src_install"
    src_dir.mkdir()
    lf = tmp / "lf.zip"
    with zipfile.ZipFile(lf, "w") as z:
        z.writestr("anger_detector.py", "x = 1\n")
        z.writestr("run.bat", "@echo off\ngoto x\n:x\necho hi\n")
    updater.install_zip(lf, src_dir)
    check((src_dir / "run.bat").read_bytes() == b"@echo off\r\ngoto x\r\n:x\r\necho hi\r\n", ".bat files get CRLF line endings")

    bad = tmp / "bad.zip"
    with zipfile.ZipFile(bad, "w") as z:
        z.writestr("readme.txt", "hi")
    try:
        updater.inspect_zip(bad)
        check(False, "non-app zip rejected")
    except ValueError:
        check(True, "non-app zip rejected")


def test_events(tmp: Path):
    ev = EventLog(tmp, log)
    ev.start_episode(65, "Beep")
    for s in (70, 90, 80):
        ev.update_episode(s)
    time.sleep(0.05)
    ev.end_episode()
    ev.slur("a***b", "sv")
    check(ev.today["episodes"] == 1 and ev.today["slurs"] == 1 and ev.today["peak"] == 90, "today stats")
    ev2 = EventLog(tmp, log)
    check(ev2.today == {**ev.today, "anger_seconds": ev2.today["anger_seconds"]}, "stats reload from CSV")
    rows = ev2.rows()
    check([r["type"] for r in rows] == ["anger", "slur"] and rows[0]["peak"] == "90", "CSV rows")
    check(ev2.daily_summary()[0]["episodes"] == 1, "daily summary")
    ev2.slur("n****r", "sv", "neger")
    check(ev2.rows()[-1]["word"] == "neger" and ev2.rows()[-1]["detail"] == "n****r (sv)", "real word stored for unblur")
    # A pre-1.3.2 file without the "word" column gets it added, old rows kept.
    old = tmp / "old"
    old.mkdir()
    (old / "events.csv").write_text("date,time,type,duration_s,peak,avg,threshold,detail\n"
                                    "2026-01-01,10:00:00,slur,,,,,a***b (sv)\n", encoding="utf-8")
    ev3 = EventLog(old, log)
    ev3.slur("c***d", "en", "cword")
    rows = ev3.rows()
    check(len(rows) == 2 and rows[0]["detail"] == "a***b (sv)" and not rows[0]["word"] and rows[1]["word"] == "cword",
          "old events file upgraded")


def test_slur_gate():
    """Our own bleep on the speakers must not reach Whisper (it invents words in beeps -> endless bleeping)."""
    import slur_detector as sd
    det = sd.SlurDetector(ROOT, ["sv"], "light", WordMatcher([]), lambda *a: None, log)
    det.status = "ready"   # don't load a model; only the phrase splitter is tested
    sr = 44100
    tone = (0.5 * np.sin(2 * np.pi * 1000 * np.arange(2048) / sr)).astype(np.float32)
    quiet = np.zeros(2048, np.float32)
    for _ in range(30):
        det.feed(tone, sr, -6, -70, gated=True)
    for _ in range(15):
        det.feed(quiet, sr, -90, -70)
    check(det._q.qsize() == 0, "gated bleep isn't sent for transcription")
    for _ in range(30):
        det.feed(tone, sr, -6, -70)
    for _ in range(15):
        det.feed(quiet, sr, -90, -70)
    check(sum(1 for q in det._q.queue if q[0] == "final") == 1, "ungated speech-level audio is")


def test_language_pick():
    """With both languages, each phrase goes to one model chosen by language detection."""
    import slur_detector as sd

    class FakeLangId:
        def __init__(self, probs):
            self.probs, self.calls = probs, 0

        def detect_language(self, audio):
            self.calls += 1
            return "x", 1.0, self.probs

    det = sd.SlurDetector(ROOT, ["sv", "en"], "light", WordMatcher([]), lambda *a: None, log)
    sv_model, en_model = object(), object()
    det._models = [("sv", sv_model), ("en", en_model)]
    speech = np.zeros(sd.SPEECH_SR, np.float32)
    det._langid = FakeLangId([("no", 0.3), ("sv", 0.3), ("en", 0.4)])
    check(det._pick_model(speech, 1) == ("sv", sv_model), "Swedish (+ Norwegian look-alike) beats English")
    det._langid = FakeLangId([("en", 0.9), ("sv", 0.05)])
    check(det._pick_model(speech, 2) == ("en", en_model), "English speech uses the English model")
    check(det._pick_model(speech, 2)[0] == "en" and det._langid.calls == 1, "language decided once per phrase")
    check(det._pick_model(speech[:4000], 3)[0] == "en", "too-short audio keeps the last language")
    det._langid = FakeLangId([("en", 0.55), ("sv", 0.3)])
    check(det._pick_model(speech, 4)[0] == "sv", "unsure -> Swedish")
    check(sd.LANGID_REPO in sd.required_repos(["sv", "en"], "light") and sd.required_repos(["sv"], "light") ==
          [r for _, r in sd.models_for(["sv"], "light")], "language-id model only needed for both languages")


def test_spans_and_partials():
    import slur_detector as sd
    m = WordMatcher(["neger*", "svartskalle"])
    spans = m.find_spans([(" din", 0.0, 0.3), (" neger", 0.3, 0.8), (" svart", 1.0, 1.3), ("skalle", 1.3, 1.7)])
    check([h for h, _, _ in spans] == ["neger", "svartskalle"], f"timed hits {spans}")
    check(spans[0][1:] == (0.3, 0.8) and spans[1][1:] == (1.0, 1.7), "hit times (joined word spans both)")
    check(sd.word_category("jävla") == "swear" and sd.word_category("neger") == "slur", "swear vs slur")

    det = sd.SlurDetector(ROOT, ["sv"], "light", WordMatcher([]), lambda *a: None, log)
    det.status = "ready"
    sr = 44100
    voice = (0.3 * np.sin(2 * np.pi * 180 * np.arange(2048) / sr)).astype(np.float32)
    idx = 1000
    for _ in range(36):                      # ~1.7 s of speech, no pause yet (balanced: a partial every 1.5 s)
        det.feed(voice, sr, -12, -70, idx=idx)
        idx += 2048
    items = list(det._q.queue)
    check(items and items[0][0] == "partial" and items[0][2] == 1000, "partial pass while still talking, with start index")
    low = sd.SlurDetector(ROOT, ["sv"], "light", WordMatcher([]), lambda *a: None, log, cpu="low")
    low.status = "ready"
    for k in range(60):
        low.feed(voice, sr, -12, -70, idx=k * 2048)
    check(low._q.empty() and low.threads == 2, "low CPU use: no partial passes, 2 threads")
    det._q.queue.clear()
    det._busy = True                         # recogniser busy: no new partials pile up
    for _ in range(10):
        det.feed(voice, sr, -12, -70, idx=idx)
        idx += 2048
    check(det._q.qsize() == 0, "no partial while busy")
    det._busy = False
    for _ in range(12):
        det.feed(np.zeros(2048, np.float32), sr, -90, -70, idx=idx)
        idx += 2048
    finals = [q for q in det._q.queue if q[0] == "final"]
    check(len(finals) == 1 and finals[0][2] == 1000 and finals[0][3] == items[0][3], "final pass for the phrase, same id")
    check(det._is_new("neger", (5000, 9000)) and not det._is_new("neger", (6000, 9500)), "same word in overlapping passes counted once")
    check(det._is_new("neger", (60000, 64000)), "same word later counts again")
    check(det._is_new("fan", (100000, 113000)) and det._is_new("fan", (113300, 126000))
          and det._is_new("fan", (126200, 139000)), "same word said 3 times in a row counts 3 times")
    check(not det._is_new("fan", (113300, 118000)), "cut-off copy of a word from a partial pass is not new")


def test_voice_fx():
    from audio_io import FX_MODES, VoiceFX
    sr = 48000
    x = (0.4 * np.sin(2 * np.pi * 220 * np.arange(sr) / sr)).astype(np.float32)
    for mode in FX_MODES:
        fx = VoiceFX(sr)
        y = np.concatenate([fx.process(x[k:k + 2048], mode, 0.5) for k in range(0, len(x), 2048)])
        check(len(y) == len(x) and np.isfinite(y).all() and np.abs(y).max() < 1.5, f"effect {mode} runs")
        diff = float(np.abs(y[sr // 2:] - x[sr // 2:]).mean())
        check((diff < 1e-6) if mode == "off" else (diff > 0.02), f"effect {mode} {'leaves' if mode == 'off' else 'changes'} the voice")
    fx = VoiceFX(sr)
    for k in range(0, sr // 2, 2048):
        fx.process(x[k:k + 2048], "robot", 0.5)
    for k in range(0, sr // 2, 2048):
        last = fx.process(x[k:k + 2048], "off", 0.0)
    check(np.abs(last - x[k:k + 2048]).max() < 1e-4, "effects fade back to the normal voice")


def test_echo_meter():
    from audio_io import EchoMeter
    tie = EchoMeter(log)
    tie.played(50.0, 0.3 * np.ones(int(1.0 * REF_SR)))     # two different sounds starting in the same clock tick
    tie.played(50.0, 0.3 * np.ones(int(1.2 * REF_SR)))
    for k in range(80):
        tie.mic(50.0 + k * 0.05, np.zeros(800), 16000)
    check(not tie._clips, "two sounds starting at the same moment don't break the echo meter")
    em = EchoMeter(log, default=0.25)
    sr = 16000
    clip = np.concatenate([np.zeros(int(0.05 * REF_SR)), 0.5 * np.sin(2 * np.pi * 800 * np.arange(int(0.6 * REF_SR)) / REF_SR),
                           np.zeros(int(0.2 * REF_SR)), 0.5 * np.sin(2 * np.pi * 800 * np.arange(int(0.3 * REF_SR)) / REF_SR)])
    t0, lag, block = 100.0, 0.42, 800
    em.played(t0, clip)
    noise = np.random.default_rng(1).standard_normal(int(4 * sr)) * 0.002
    mic = noise.copy()
    a = int((t0 + lag - (t0 - 1.0)) * sr)
    echo = 0.2 * np.interp(np.arange(int(len(clip) * sr / REF_SR)) * REF_SR / sr, np.arange(len(clip)), clip)
    mic[a:a + len(echo)] += echo
    for k in range(0, len(mic), block):       # mic stream starting 1 s before the clip
        em.mic(t0 - 1.0 + (k + block) / sr, mic[k:k + block].astype(np.float32), sr)
    check(abs(em.lag - lag) < 0.03 and em.measured, f"speaker-to-mic delay measured ({em.lag:.2f}s)")
    em2 = EchoMeter(log, default=0.25)
    em2.played(t0, clip)
    for k in range(0, len(noise), block):     # headphones: nothing comes back
        em2.mic(t0 - 1.0 + (k + block) / sr, noise[k:k + block].astype(np.float32), sr)
    check(em2.lag == 0.25 and not em2.measured, "no echo -> keeps the default")


def test_censor_and_mute():
    sr = 48000
    pt = Passthrough(sr)
    voice = (0.5 * np.sin(2 * np.pi * 300 * np.arange(sr * 10) / sr)).astype(np.float32)
    w = 0

    def run(blocks):
        nonlocal w
        out = []
        for _ in range(blocks):
            pt.write(voice[w:w + 2048])
            w += 2048
            for _ in range(4):
                out.append(pt.read(512))
        return np.concatenate(out)

    run(20)
    pt.set_delay(1.0)
    held = run(20)
    check(np.abs(held[2048:]).max() < 1e-6 or np.mean(np.abs(held) < 1e-6) > 0.8, "raising the delay holds the voice back")
    run(10)
    check(pt.write_idx - pt.read_idx > 0.95 * sr, "voice is now ~1 s behind")
    a, b = pt.read_idx + 9600, pt.read_idx + 19200
    check(pt.censor(a, b), "word ahead of the delayed voice can be bleeped out")
    check(not pt.censor(pt.read_idx - 9600, pt.read_idx - 100), "word already sent can't")
    start = pt.read_idx
    out = run(20)
    seg = out[a - start:b - start]
    f = np.fft.rfftfreq(len(seg), 1 / sr)
    check(abs(f[np.argmax(np.abs(np.fft.rfft(seg)))] - 1000) < 20, "censored part is a 1 kHz bleep")
    check(np.allclose(out[:a - start], voice[start:a]), "voice around it untouched")
    pt.mute_until = time.monotonic() + 30
    out = run(10)
    check(np.abs(out[len(out) // 2:]).max() < 1e-6, "time-out mutes the voice")
    pt.mute_until = 0
    out = run(10)
    check(np.abs(out[len(out) // 2:]).max() > 0.3, "voice comes back after the time-out")


def test_personas(tmp: Path):
    import sounds as snd
    lib = SoundLibrary(ROOT / "sounds")
    have = lib.personas()
    check(set(have) == {p for p, _ in snd.PERSONAS}, f"all characters installed ({have})")
    for p in have:
        lib.persona = p
        for lang in ("sv", "en"):
            for g in ("a0", "a1", "a2", "a3", "rslur", "rswear", "again", "streak", "night", "calm", "muted", "hold"):
                check(lib.voice_files(lang, g), f"{p}/{lang}/{g} clips")
    lib.persona = "mum"
    f = lib._voice_pick("sv", ["rswear", "rslur"])
    check(f.startswith("_voice-mum-sv-rswear-"), f"swear reaction picks the swear lines ({f})")
    lib.persona = snd.RANDOM_PERSONA
    picks = {lib._voice_pick("en", ["a1"]).split("-")[1] for _ in range(20)}
    check(len(picks) > 2, "random character varies")
    clip, _ = lib.render("@muted:sv", 0.5)
    check(1.0 < len(clip) / REF_SR < 8, "situation line renders")
    empty = SoundLibrary(tmp / "nosounds2")
    check(len(empty.render("@calm:en", 0.5)[0]) >= 1, "missing situation clips don't fail")
    for n in ("Slow clap", "Applause", "Mute", "Unmute", "Hold music"):
        clip, _ = lib.render(n, 0.5, escalate=True)
        check(np.isfinite(clip).all() and 0.1 < np.abs(clip).max() <= 1.0, f"{n} renders")
    hold, _ = lib.render("Hold music", 0.0)
    check(15 < len(hold) / REF_SR < 25 and abs(float(hold[0]) - float(hold[-1])) < 0.1, "hold music is a seamless loop")
    check(not {"Mute", "Unmute", "Hold music"} & set(lib.names()), "internal sounds hidden")


def test_min_level():
    """Quiet sounds (keyboard) below the minimum loudness are ignored by both detectors."""
    import slur_detector as sd
    from anger_detector import AngerAnalyzer
    sr = 44100
    t = np.arange(2048) / sr
    tone = (0.02 * np.sin(2 * np.pi * 180 * t) + 0.01 * np.sin(2 * np.pi * 360 * t)).astype(np.float32)   # ~-37 dB voice-like
    a = AngerAnalyzer(sr)
    for k in range(40):
        a.process(np.zeros(2048, np.float32) + 1e-5, k * 0.046)
    check(a.extract(tone, 2.0).voiced, "quiet pitched sound counts normally")
    a.min_level_db = -30
    check(not a.extract(tone, 2.1).voiced, "...but not below the minimum loudness")
    det = sd.SlurDetector(ROOT, ["sv"], "light", WordMatcher([]), lambda *x: None, log)
    det.status = "ready"
    det.min_level_db = -30
    for _ in range(30):
        det.feed(tone, sr, -37, -70)
    for _ in range(15):
        det.feed(np.zeros(2048, np.float32), sr, -90, -70)
    check(det._q.qsize() == 0, "speech recognition ignores sounds below the minimum loudness")
    det.min_level_db = -100
    for _ in range(30):
        det.feed(tone, sr, -37, -70)
    for _ in range(15):
        det.feed(np.zeros(2048, np.float32), sr, -90, -70)
    check(any(q[0] == "final" for q in det._q.queue), "and hears them with the setting off")


def test_challenges():
    from datetime import date, datetime
    import challenges as ch
    st = {}
    settings = {"slur_enabled": True, "slur_swears": True, "timeout_enabled": True, "hold_music": True}
    c = ch.Challenges(st)
    c.roll(settings, date(2026, 12, 7))
    day = st["day"]
    check(len(day["ids"]) == 3 and len(set(day["ids"])) == 3, "3 daily challenges")
    c2 = ch.Challenges({})
    c2.roll(settings, date(2026, 12, 7))
    check(c2.state["day"]["ids"] == day["ids"], "same challenges for everyone on the same day")
    card = st["bingo"]
    n = card["size"]
    check(n in (4, 5) and len(card["cells"]) == n * n and card["cells"].count(ch.FREE) == 1
          and (n % 2 == 0 or card["cells"][n * n // 2] == ch.FREE), "bingo card with one free square (middle on 5x5)")
    check(card["week"] == "2026-W50", "card is for this week")
    # force a known card and challenges
    card.update(size=3, cells=["night", "muted", "hold", "peak90", ch.FREE, "rage30", "quick10", "replay", "chaos"],
                marked=[ch.FREE], lines=0, full=False)
    day.update(ids=["quick_calm", "streak_30", "few_episodes"], done=[], failed=[], p={})
    notes = c.event("episode_start", now=0.0, when=datetime(2026, 12, 7, 2, 0), since_listen=30)
    check(("cell", ch.BINGO["night"][0]) in notes and "night" in card["marked"], "night square marked")
    c.event("muted")
    notes = c.event("hold")
    check(("bingo", 1) in notes, f"first line -> bingo ({notes})")
    for _ in range(3):
        c.event("episode_end", duration=6, peak=70)
    check("quick_calm" in day["done"], "calm down quickly 3 times")
    c.event("episode_start", now=100.0, when=datetime(2026, 12, 7, 12, 0))
    check("few_episodes" not in day["failed"], "2 episodes is still fine")
    c.event("episode_start", now=1000.0, when=datetime(2026, 12, 7, 12, 0))
    check("few_episodes" in day["failed"], "more than 2 episodes fails that challenge")
    notes = []
    for _ in range(1900):
        notes += c.tick(1.0, listening=True, alarming=False)
    check(("challenge", ch.CHALLENGES["streak_30"][0]) in notes and "streak_30" in day["done"], "30 minute calm streak")
    check([x for x in c.progress() if x[0] == "few_episodes"][0][3] == "failed", "progress shows failed")
    got = []
    for cell in ("replay", "chaos"):
        got += c.event(cell)
    got += c.event("episode_end", duration=40, peak=95)
    check(card["full"] and c.lines() == 8 and ("blackout",) in got, "full card: every line, blackout reported once")
    check(c.event("episode_end", duration=40, peak=95) == [], "no repeats once full")
    c.roll(settings, date(2026, 12, 8))
    check(st["day"]["date"] == "2026-12-08" and st["bingo"]["week"] == "2026-W50", "new challenges next day, same card")
    c.roll(settings, date(2026, 12, 14))
    check(st["bingo"]["week"] == "2026-W51" and st["bingo"]["marked"] == [ch.FREE], "new card on Monday")
    small = ch.Challenges({})
    small.roll({}, date(2026, 12, 7))
    check(all(cell == ch.FREE or ch.BINGO[cell][1] is None for cell in small.state["bingo"]["cells"]),
          "card only has squares that can happen with your settings")


def test_wrapped():
    from datetime import date
    import fun
    import wrapped
    rows = [
        {"date": "2026-12-01", "time": "02:10:00", "type": "anger", "duration_s": "75.0", "peak": "96", "detail": "Beep"},
        {"date": "2026-12-01", "time": "02:30:00", "type": "anger", "duration_s": "12.0", "peak": "80", "detail": "Beep"},
        {"date": "2026-12-03", "time": "18:00:00", "type": "anger", "duration_s": "5.0", "peak": "70", "detail": "Beep"},
        {"date": "2026-12-03", "time": "18:01:00", "type": "slur", "detail": "f*n (sv)", "word": "fan"},
        {"date": "2026-12-03", "time": "18:02:00", "type": "slur", "detail": "f*n (sv)", "word": "fan"},
        {"date": "2026-12-03", "time": "18:03:00", "type": "slur", "detail": "s**t (en)", "word": "shit"},
        {"date": "2026-10-01", "time": "12:00:00", "type": "anger", "duration_s": "500.0", "peak": "99", "detail": "Beep"},
        {"date": "2026-12-04", "time": "10:00:00", "type": "jar", "detail": "paid 20 kr"},
    ]
    st = wrapped.stats(rows, "week", date(2026, 12, 4))
    check(st["episodes"] == 3 and st["words"] == 3 and st["longest"][2] == 75 and st["peak"][2] == 96, "week stats")
    check(st["worst_day"] == (date(2026, 12, 1), 2) and st["worst_hour"] == 2, "angriest day and hour")
    check(st["top_words"][0] == ("fan", 2) and st["langs"] == {"sv": 2, "en": 1} and st["paid"] == ["20 kr"], "words and jar")
    check(wrapped.persona(st)[0] == "The Night Goblin", "night rage persona")
    check(wrapped.stats(rows, "all", date(2026, 12, 4))["longest"][2] == 500, "all time includes older episodes")
    page = wrapped.build_html(st, {"jar": 15.0, "jar_paid": 20.0, "best_streak": 5000, "unlocked": {"triggered": "2026-12-01"}},
                              "kr", False, fun.TITLES, "1.5.0")
    check(page.startswith("<!DOCTYPE html>") and "Rage Wrapped" in page and "f*n" in page and ">fan<" not in page,
          "report page, words masked")
    check("http" not in page.split("<footer>")[0], "report is self-contained")
    shown = wrapped.build_html(st, {}, "kr", True, fun.TITLES, "1.5.0")
    check("<b>fan</b>" in shown, "words shown when asked")
    empty = wrapped.stats([], "week", date(2026, 12, 4))
    check(wrapped.persona(empty)[0] == "The Monk" and "Rage Wrapped" in wrapped.build_html(empty, {}, "", False, {}, "x"),
          "empty period works")


def test_false_friends():
    import slur_detector as sd
    check(sd.false_friend("sluta", "sv") and sd.false_friend("slutet", "sv") and sd.false_friend("prick", "sv"),
          "Swedish 'sluta'/'slutet'/'prick' aren't swear words")
    check(not sd.false_friend("slut", "en") and not sd.false_friend("fan", "sv"), "English 'slut' and Swedish 'fan' still count")


def test_hotkeys():
    import hotkeys
    check(hotkeys.digit_keys(3) == [0x33, 0x63], "number row + numpad keys")
    got = []
    th = hotkeys.HotkeyThread({1: (hotkeys.MODIFIERS["ctrl+alt+shift"], 0x87)}, got.append, log)   # Ctrl+Alt+Shift+F24
    th.start()
    check(th.ready.wait(3), "hotkey thread starts")
    th.stop()
    check(not th.is_alive(), "hotkey thread stops")


def test_alarm():
    from app import AlarmController

    class FakeSink:
        def __init__(self):
            self.plays, self.stops, self.latency = 0, 0, 0.05

        def play(self, clip, gain):
            self.plays += 1
            return len(clip) / REF_SR

        def stop(self, fade_s=0.06):
            self.stops += 1

    class FakeEngine:
        def __init__(self):
            from audio_io import EchoMeter
            self.sp, self.vm = FakeSink(), FakeSink()
            self.echo = EchoMeter()

        def sinks(self):
            return self.sp, self.vm

    eng = FakeEngine()
    tmpd = Path(tempfile.mkdtemp())
    a = AlarmController(eng, SoundLibrary(tmpd))
    a.start()
    a.to_speakers, a.to_vmic = True, False
    a.active, a.intensity = True, 1.0
    time.sleep(1.2)
    a.active = False
    time.sleep(0.2)
    check(eng.sp.plays >= 2 and eng.vm.plays == 0, f"alarm repeats on speakers only ({eng.sp.plays}, {eng.vm.plays})")
    check(a.gate_until > 0, "mic gate set while playing on speakers")
    eng.vm.plays = 0
    a.play_once("Censor bleep", speakers=False, vmic=True)
    time.sleep(0.2)
    check(eng.vm.plays == 1, "one-shot slur bleep goes to voice chat only")
    a.play_once("Applause", speakers=True)
    a.play_once("Airhorn", speakers=True)
    time.sleep(0.15)
    a.stop_all()
    a.play_once("Bonk", speakers=True)
    time.sleep(0.3)
    check(a._shots.qsize() == 0, "soundboard stop drops queued sounds and the next one plays at once")
    a.stop()
    shutil.rmtree(tmpd, ignore_errors=True)


def test_fun_sounds(tmp: Path):
    import sounds as snd
    lib = SoundLibrary(ROOT / "sounds")
    names = lib.names()
    for n in snd.FUNNY + [snd.RANDOM_FUNNY]:
        check(n in names, f"{n} listed")
        clip, gap = lib.render(n, 0.5)
        check(clip.dtype == np.float32 and 0.2 < len(clip) / REF_SR < 5 and np.isfinite(clip).all()
              and 0.3 < np.abs(clip).max() <= 1.0, f"{n} renders")
    check("Achievement" not in names, "fanfare is hidden from the lists")
    lo, _ = lib.render("Duck quack", 0.0)
    hi, _ = lib.render("Duck quack", 1.0)
    check(len(hi) < len(lo), "funny sounds pitch up when escalating")
    picks = {id(lib.render(snd.RANDOM_FUNNY, 0.5)[0]) for _ in range(6)}
    check(len(picks) > 1, "random funny varies")
    for n in snd.VOICES:
        check(n in names, f"{n} listed (voice clips shipped)")
        clip, gap = lib.render(n, 1.0)
        check(0.3 < len(clip) / REF_SR < 4, f"{n} plays a clip")
    check(not any(f.startswith("_") for f in lib.file_names()), "voice clips aren't listed as user sounds")
    # no clips -> falls back to a beep instead of failing
    empty = SoundLibrary(tmp / "nosounds")
    check("Voice: Swedish" not in empty.names(), "voices hidden when clips are missing")
    check(len(empty.render("Voice: Swedish", 0.5)[0]) > 0, "missing voice clips fall back")


def test_pitch_shifter():
    from audio_io import PitchShifter
    sr = 48000
    t = np.arange(sr) / sr
    x = (0.5 * np.sin(2 * np.pi * 200 * t)).astype(np.float32)
    ps = PitchShifter(sr)
    y = np.concatenate([ps.process(x[k:k + 2048], 1.5) for k in range(0, len(x), 2048)])[sr // 4:]
    f = np.fft.rfftfreq(len(y), 1 / sr)
    peak = f[np.argmax(np.abs(np.fft.rfft(y * np.hanning(len(y)))))]
    check(270 < peak < 330, f"chipmunk shifts 200 Hz up ~1.5x (got {peak:.0f})")
    check(np.abs(y).max() <= 0.6, "no level boost")
    ps2 = PitchShifter(sr)
    check(np.array_equal(ps2.process(x[:2048], 1.0), x[:2048]), "off = untouched")
    ps.process(x[:2048], 1.0)   # switching off fades out instead of cutting
    check(ps.wet < 1.0, "fades back to normal voice")


def test_word_pools(tmp: Path):
    import slur_detector as sd
    app = tmp / "pools"
    app.mkdir()
    pools = sd.effective_pools(["sv"], False)
    check(pools["slurs_sv"] and not pools["slurs_en"] and not pools["swears_sv"], "defaults follow languages")
    m = sd.build_matcher(app, ["sv"], False, {"slurs_en": True})
    check(m.find("din neger") and m.find("you faggot"), "pool override adds English slurs to Swedish")
    m = sd.build_matcher(app, ["sv", "en"], False, {"slurs_en": False})
    check(not m.find("you faggot") and m.find("din neger"), "pool can be turned off")
    custom, removed = sd.read_word_file(app)
    check(custom == [] and removed == set(), "fresh word file")
    sd.write_word_file(app, ["kneegrow", "idiot*"], {"neger*", "idiot*"})
    custom, removed = sd.read_word_file(app)
    check(custom == ["kneegrow", "idiot*"] and removed == {"neger*", "idiot*"}, "word file round-trips")
    m = sd.build_matcher(app, ["sv"], False)
    check(m.find("kneegrow") and not m.find("din neger") and not m.find("idioten"), "custom on, turned-off words skipped")
    m = sd.build_matcher(app, ["sv"], False, {"custom": False})
    check(not m.find("kneegrow"), "my-words pool can be turned off")
    check(("custom", "kneegrow") in sd.all_words(app), "all_words lists custom words")


def test_fun():
    from datetime import datetime
    import fun
    st = {}
    f = fun.FunTracker(st)
    f.listening(0.0)
    got = f.episode_start(10.0, datetime(2026, 1, 1, 3, 0))
    check("triggered" in got and "speedrun" in got and "night_owl" in got, f"first episode achievements {got}")
    check(f.episode_start(20.0, datetime(2026, 1, 1, 12, 0)) == [], "no repeats")
    got = f.episode_end(31, 98, anger_fine=2)
    check(set(got) == {"rage_quit", "meltdown"} and st["jar"] == 2, "long/peak episode + anger fine")
    for k in range(3):
        f.episode_start(30.0 + k, datetime(2026, 1, 1, 12, 0))
    check("repeat_offender" in st["unlocked"], "5 episodes in 10 minutes")
    got = []
    for _ in range(10):
        got += f.word(alarming=True, fine=10)
    check({"double_trouble", "potty_mouth", "big_spender"} <= set(got) and st["jar"] == 102, "words + jar")
    check(f.empty_jar() == ["paid_up"] and st["jar"] == 0 and st["jar_paid"] == 102, "pay up")
    f.streak = 0
    for _ in range(3700):
        f.tick(1.0, listening=True, alarming=False, chipmunk=False)
    check("zen_apprentice" in st["unlocked"] and st["best_streak"] >= 3600, "calm streak")
    f.episode_start(5000.0)
    check(f.streak == 0 and st["best_streak"] >= 3600, "streak resets, best kept")
    for _ in range(12):
        f.tick(1.0, listening=True, alarming=True, chipmunk=True)
    check("helium" in st["unlocked"], "chipmunk achievement")
    got = f.timeout()
    for _ in range(4):
        got += f.timeout()
    check(got == ["silenced", "serial_muter"], f"time-out achievements {got}")
    check(fun.fmt_money(5, "kr") == "5 kr" and fun.fmt_money(2.5, "$") == "$2.50", "money format")


def test_settings_import_check():
    import app
    check(app._compatible("threshold", 70) and app._compatible("threshold", 70.5), "numbers accepted")
    check(not app._compatible("threshold", "70") and not app._compatible("escalate", 1), "wrong types refused")
    check(app._compatible("slur_languages", ["sv", "en"]) and not app._compatible("slur_languages", ["de"]), "languages checked")
    check({"device", "baseline", "fun", "vmic_device"} <= app.LOCAL_KEYS, "machine-specific settings kept on import")
    check(app._compatible("soundboard", ["Airhorn"] + [""] * 8) and not app._compatible("soundboard", ["x"]), "soundboard checked")
    check(app._compatible("anger_effect", "demon") and not app._compatible("anger_effect", "laser"), "effect names checked")
    check(app._compatible("voice_persona", "random") and not app._compatible("voice_persona", "elvis"), "characters checked")


def main():
    tmp = Path(tempfile.mkdtemp(prefix="am-test-"))
    try:
        for name, fn in [("sounds", lambda: test_sounds(tmp)), ("passthrough", test_passthrough),
                         ("resampler", test_resampler), ("word matcher", lambda: test_matcher(tmp)),
                         ("updater", lambda: test_updater(tmp)), ("event log", lambda: test_events(tmp)),
                         ("alarm", test_alarm), ("funny sounds + voices", lambda: test_fun_sounds(tmp)),
                         ("chipmunk", test_pitch_shifter), ("word pools", lambda: test_word_pools(tmp)),
                         ("jar + achievements", test_fun), ("settings import", test_settings_import_check), ("slur gate", test_slur_gate),
                         ("language pick", test_language_pick), ("word spans + partials", test_spans_and_partials),
                         ("voice effects", test_voice_fx), ("echo meter", test_echo_meter),
                         ("censor + time-out", test_censor_and_mute), ("characters", lambda: test_personas(tmp)),
                         ("hotkeys", test_hotkeys), ("minimum loudness", test_min_level),
                         ("challenges + bingo", test_challenges), ("rage wrapped", test_wrapped),
                         ("swedish false friends", test_false_friends)]:
            fn()
            print(f"ok   {name}")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print(f"\nAll {passed} checks passed.")


if __name__ == "__main__":
    main()
