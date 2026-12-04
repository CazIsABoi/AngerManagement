# Anger Management

A small Windows app that listens to your microphone and **beeps at you when you sound angry**. The beeps get faster and higher the angrier you sound. They stop once you've stayed calm for a couple of seconds.

Optional extras:
- **Slur recognition** in Swedish and/or English, with a bleep when you use one.
- **Voice chat bleeps**: people in Discord or Teams hear the alarm or the slur bleeps through a virtual cable.
- **Fun stuff**: funny sounds, spoken warnings, chipmunk voice in voice chat, a swear jar, calm streaks and achievements.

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
| Sound | Alarm sound (beeps, funny sounds, spoken warnings or your own **MP3/WAV/OGG/FLAC**), volume, speaker device, escalation, where the alarm plays (speakers and/or voice chat) |
| Slurs | Turn recognition on/off, language, accuracy, **Bleep slurs on/off**, where slur bleeps go (voice chat and/or speakers), bleep sound, swear words, make slurs set off the anger alarm, **Word list...** |
| Voice chat | Send your mic and the bleeps to a virtual cable, **Install VB-Cable** button |
| Fun | Chipmunk mode, shaking/flashing window, swear jar, achievement fanfare |
| App | Always on top, start with Windows, setup guide, logs, **export/import settings**, version and updates |

**Bleep only slurs in voice chat:** on the Sound tab, untick *Voice chat* under "Play alarm on". On the Slurs tab, tick *Bleep slurs* and *Voice chat*.

## Slur recognition

- **Engine:** Whisper speech recognition, via faster-whisper.
  - Swedish uses KBLab's `kb-whisper` from the National Library of Sweden.
  - English uses OpenAI's Whisper.
  - "Both" first checks which language each sentence is in, then transcribes it with that language's model only. (Running the English model on Swedish speech made it hear English swear words that weren't said.)
- **Processor only:** it never uses the graphics card. It only works while you're talking: speech is split into phrases at pauses, and each phrase is transcribed once.
  - *Light* costs about 0.5 s of CPU per phrase, per language.
  - *Accurate* costs about 3× that.
- **Nothing is installed or downloaded unless you turn it on.** The first time, it installs ~150 MB of speech software and downloads the model:
  - Light: about 145 MB per language.
  - Accurate: about 465 MB per language.
- **Privacy:** sentences are checked against the word list and thrown away. They're never saved. The **Live transcript** window (Slurs tab) shows them while it's open, from memory only. The log records the caught word, and History shows it masked (`n****r`) unless you tick **Show words**.
- **No feedback loop:** while a bleep or the alarm plays on your speakers, the speech recognition ignores the mic. Otherwise it could "hear" a word in the beep and bleep again forever. This uses the *Ignore the mic while the alarm plays* option on the Detection tab. If you turn that off, use headphones.
- **Timing:** the bleep comes right *after* the word. It can't cut the word out before others hear it, because that would require delaying your voice by several seconds.
- **Word list:** Slurs tab → **Word list...** opens a searchable list of every word.
  - **Pools:** turn a whole group on or off (Swedish slurs, English slurs, Swedish swears, English swears, your own words). Pools work for any language you recognize, so English slurs can be caught in Swedish speech too.
  - **Single words:** double-click a word (or select several and click *Turn off*) to switch it off or on. *All shown off* switches every word the search shows.
  - **Your own words:** type one and click *Add*. Tick *also words that start with it* to catch every form (`idiot` → `idioten`, `idioter`...).
  - **Test a sentence** shows what would be caught. *Hide words* masks them, for example while streaming.
  - Everything is saved in `blocked_words.txt` (`word` exact, `root*` prefix, `-word` turned off), which you can still edit by hand.

## Fun stuff

- **Funny sounds:** duck quack, airhorn, sad trombone, bonk, boing, raspberry and slide whistle. **Random funny** picks a different one each time. Try it as the slur bleep.
- **Spoken warnings:** *Voice: Swedish* / *Voice: English* as the alarm sound. It starts with "Lugna ner dig." and gets more desperate the angrier you get. *Voice reaction* ("Mamma skulle skämmas.") is made for the slur sound.
- **Chipmunk mode** (Fun tab): while the alarm is going, your voice in voice chat is pitched up. The angrier you are, the squeakier you get. It needs the voice chat cable set up.
- **Shake and flash:** the window shakes and flashes red while the alarm is going.
- **Swear jar:** set a fine per bad word (and optionally per anger episode) and a currency. The main window shows what you owe. Click *I paid up* once you've paid. The History window shows each day's fine.
- **Calm streak and achievements:** the main window shows how long you've stayed calm. 15 achievements (Rage quit, Meltdown, Potty mouth, Zen master...) pop up with a fanfare. See them with the **Achievements** button.

## Voice chat bleeps (virtual mic)

1. Install **[VB-Cable](https://vb-audio.com/Cable/)** (free) and restart the PC. The **Install VB-Cable** button does the download for you: it fetches the official driver from vb-audio.com, checks its signature and opens the installer. You click *Install Driver* and restart.
2. Voice chat tab: tick *Send my mic + bleeps to a virtual cable* and pick **CABLE Input**.
3. In Discord / Teams / etc., set your microphone to **CABLE Output**.

The app now passes your voice through, and mixes in the bleeps you chose.

**Why it needs VB-Cable:** to show up as a microphone in Discord, Windows needs an audio driver, and Windows only loads drivers signed by Microsoft. An app can't create one by itself.

## Moving settings to another computer

App tab → **Export settings...** saves a small zip with your settings, word list and your own alarm sounds. On the other computer: App tab → **Import settings...**. Microphone and speaker choices, the virtual cable, achievements and the swear jar stay as they are. The voice calibration is only used if you say it's your own voice.

## Logs

The logs are in the `logs` folder (App tab → Open logs folder):
- `events.csv`: every anger episode (time, duration, peak and average score) and every slur (masked word, real word, language). The **History** button shows daily totals for the last 14 days. Tick **Show words** there to unblur the words.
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
| `slur_detector.py` | Optional speech recognition, word pools and word matching |
| `word_editor.py` | The Word list window |
| `fun.py` | Swear jar, calm streaks and achievements |
| `sounds/_voice-*.mp3` | Spoken warning clips (the app's own; your sounds go next to them) |
| `logbook.py` | App log and events CSV |
| `updater.py` | Installing update zips and GitHub updates |
| `version.py` | Version number, update repo, minimum exe runtime |
| `launcher.py` | Entry point frozen into `AngerManagement.exe` (loads the `.py` files beside it) |
| `tools/build_exe.py`, `build_exe.bat` | Builds the exe package (PyInstaller) |
| `tools/make_icon.py` | Generates `icon.ico` |
| `tools/make_update.py`, `tools/release.py` | Building and publishing updates |
| `test_analyzer.py`, `test_components.py` | Tests: `.venv\Scripts\python test_components.py` |
