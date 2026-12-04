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
    old, new, changed = updater.install_zip(zpath, inst)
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
            self.sp, self.vm = FakeSink(), FakeSink()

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
    a.stop()
    shutil.rmtree(tmpd, ignore_errors=True)


def main():
    tmp = Path(tempfile.mkdtemp(prefix="am-test-"))
    try:
        for name, fn in [("sounds", lambda: test_sounds(tmp)), ("passthrough", test_passthrough),
                         ("resampler", test_resampler), ("word matcher", lambda: test_matcher(tmp)),
                         ("updater", lambda: test_updater(tmp)), ("event log", lambda: test_events(tmp)),
                         ("alarm", test_alarm)]:
            fn()
            print(f"ok   {name}")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print(f"\nAll {passed} checks passed.")


if __name__ == "__main__":
    main()
