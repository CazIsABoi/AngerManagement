# Anger Management

A small Windows app that listens to your microphone and **beeps at you when you sound angry**. The beeps get faster and higher the angrier you sound. They stop once you've stayed calm for a couple of seconds.

Optional extras:
- **Slur recognition** in Swedish and/or English, with a bleep when you use one.
- **Voice chat bleeps**: people in Discord or Teams hear the alarm or the slur bleeps through a virtual cable.

Everything runs on your own computer. Audio is never recorded, saved or uploaded.

## Install / run

**On another computer (no Python needed):**
1. Unzip `AngerManagement-v<version>-windows.zip` anywhere, for example in Documents.
2. Open the `AngerManagement` folder and run **`AngerManagement.exe`**. Keep the exe together with the files around it.
3. If Windows shows "Windows protected your PC", click **More info → Run anyway**. This appears because the exe isn't code-signed.

The exe contains Python and every library, including the slur-recognition software. The speech *model* is only downloaded if slur recognition is turned on.

**From source (this folder):** double-click `run.bat`. It sets up a `.venv` with Python 3.12 and starts the app.

**Diagnosing problems:** run `AngerManagement.exe --selftest` (or `run.bat --selftest`). It checks audio devices, MP3 support, sounds and speech, and writes `logs\selftest.txt`. A startup crash is written to `logs\crash.log`.

On first start, the setup guide asks:
- which microphone to use,
- **whether you want slur recognition**, which language (Swedish / English / both) and how accurate it should be,
- which alarm sound to use, and whether people in voice chat should hear the bleeps,
- whether to calibrate your voice now. Do it: the app measures "angry" relative to *your* calm voice.

You can run the guide again any time: **App tab → Run setup guide**.

## Tabs

| Tab | What's there |
|---|---|
| Detection | Microphone, anger threshold, calm-down time, ignore the mic while the alarm plays |
| Sound | Alarm sound (6 built-in sounds or your own **MP3/WAV/OGG/FLAC**), volume, speaker device, escalation, where the alarm plays (speakers and/or voice chat) |
| Slurs | Turn recognition on/off, language, accuracy, **Bleep slurs on/off**, where slur bleeps go (voice chat and/or speakers), bleep sound, swear words, make slurs set off the anger alarm, edit word list |
| Voice chat | Send your mic and the bleeps to a virtual cable |
| App | Always on top, start with Windows, setup guide, logs, version and updates |

**Bleep only slurs in voice chat:** on the Sound tab, untick *Voice chat* under "Play alarm on". On the Slurs tab, tick *Bleep slurs* and *Voice chat*.

## Slur recognition

- **Engine:** Whisper speech recognition, via faster-whisper.
  - Swedish uses KBLab's `kb-whisper` from the National Library of Sweden.
  - English uses OpenAI's Whisper.
  - "Both" runs one of each.
- **Processor only:** it never uses the graphics card. It only works while you're talking: speech is split into phrases at pauses, and each phrase is transcribed once.
  - *Light* costs about 0.5 s of CPU per phrase, per language.
  - *Accurate* costs about 3× that.
- **Nothing is installed or downloaded unless you turn it on.** The first time, it installs ~150 MB of speech software and downloads the model:
  - Light: about 145 MB per language.
  - Accurate: about 465 MB per language.
- **Privacy:** transcripts are checked against the word list and thrown away. They are never logged. The log only records a masked word, such as `n****r`.
- **Timing:** the bleep comes right *after* the word. It can't cut the word out before others hear it, because that would require delaying your voice by several seconds.
- **Word list:** the built-in lists are stored encoded in `slur_detector.py`. Add or remove words in **`blocked_words.txt`** (Slurs tab → Edit word list):
  - `word` matches exactly,
  - `root*` matches any word starting with root,
  - `-word` removes a built-in word.

## Voice chat bleeps (virtual mic)

1. Install **[VB-Cable](https://vb-audio.com/Cable/)** (free) and restart the PC.
2. Voice chat tab: tick *Send my mic + bleeps to a virtual cable* and pick **CABLE Input**.
3. In Discord / Teams / etc., set your microphone to **CABLE Output**.

The app now passes your voice through, and mixes in the bleeps you chose.

## Logs

The logs are in the `logs` folder (App tab → Open logs folder):
- `events.csv`: every anger episode (time, duration, peak and average score) and every slur (masked word, language). The **History** button shows daily totals for the last 14 days.
- `app.log`: start-up, devices, errors and updates, for troubleshooting.

## Updating someone else's computer

The exe only holds Python and the libraries. The app's own code is the `.py` files next to it. So a normal update just replaces those small files, about 50 KB. You only need a new exe when an update needs a new library.

User data is never touched by an update. That covers `settings.json`, `blocked_words.txt`, `logs/`, `models/` and their own sounds. The previous version is backed up to `backups/` first.

### First install: the full package
1. Run **`build_exe.bat`**. It creates `dist\AngerManagement-v<version>-windows.zip`, about 62 MB.
2. Send it, or attach it to a **GitHub Release** (repo page → Releases → *Draft a new release* → drag the zip in) so it has a download link.

### Option 1: send an update file
1. On your computer: run **`make_update.bat`**. It creates the small `dist\AngerManagement-v<version>.zip`.
2. Send that zip by Discord, email or USB.
3. On their computer: **App tab → Install update from file...** The app restarts by itself.

### When a new exe is needed
If a future change needs a new library:
1. Bump `RUNTIME` in `launcher.py`, and set `MIN_RUNTIME` in `version.py` to the same number.
2. Run `build_exe.bat` and share the full package again.

Older exes refuse such updates and point to the download page instead of breaking.

### Option 2: online updates from GitHub
This is set up for `CazIsABoi/AngerManagement` (`UPDATE_REPO` in `version.py`). The repo must stay public.

To release, run **`release.bat`** (or `release.bat 1.3.0`). It bumps the version, builds the zip and pushes to GitHub. The other computer checks on start-up (at most every 6 hours) and shows an **Install update** banner. It can also check now from **App tab → Check for updates**.

## How anger is detected

About every 46 ms, the app measures four things and compares each to your calibrated calm voice:

| Cue | Why | Weight |
|---|---|---|
| Loudness | Raised voice or shouting | 45% |
| Harshness (energy share 1–5 kHz) | Strained, shouted voices are brighter | 23% |
| Pitch | Angry speech gets pitched up | 22% |
| Pitch swing | Agitated speech jumps around more | 10% |

These combine into a 0–100 score that rises fast and falls slowly. Beeping starts at the threshold. It stops once the score stays below *threshold − 8* for the calm-down time.

**Limits:** it's a heuristic. Excited yelling or loud laughter can set it off, and quiet, seething anger won't. Recalibrate or move the threshold if it misfires.

## Files

| File | Purpose |
|---|---|
| `app.py` | Window, setup guide, alarm, history, updates UI |
| `anger_detector.py` | Voice analysis (pure numpy) |
| `audio_io.py` | Devices, mic input, speaker / virtual-cable output |
| `sounds.py` | Built-in sounds and MP3 loading |
| `slur_detector.py` | Optional speech recognition and word matching |
| `logbook.py` | App log and events CSV |
| `updater.py` | Installing update zips and GitHub updates |
| `version.py` | Version number, update repo, minimum exe runtime |
| `launcher.py` | Entry point frozen into `AngerManagement.exe` (loads the `.py` files beside it) |
| `tools/build_exe.py`, `build_exe.bat` | Builds the exe package (PyInstaller) |
| `tools/make_icon.py` | Generates `icon.ico` |
| `tools/make_update.py`, `tools/release.py` | Building and publishing updates |
| `test_analyzer.py`, `test_components.py` | Tests: `.venv\Scripts\python test_components.py` |
