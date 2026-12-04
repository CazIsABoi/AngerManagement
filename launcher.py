"""
Entry point that gets frozen into AngerManagement.exe.

The exe holds Python and all libraries (the "runtime"). The app's own code is
NOT inside the exe: it's the .py files next to it, loaded at startup. That
keeps updates tiny (just .py files) and lets the normal updater work. A new exe
is only needed when an update needs a newer runtime (MIN_RUNTIME in version.py).
"""

import os
import sys
import traceback
import types

RUNTIME = 1  # bump when the bundled libraries change


def _fatal(msg: str) -> None:
    try:
        import ctypes

        ctypes.windll.user32.MessageBoxW(None, msg, "Anger Management", 0x10)
    except Exception:
        print(msg, file=sys.stderr)


def main() -> None:
    frozen = getattr(sys, "frozen", False)
    here = os.path.dirname(os.path.abspath(sys.executable if frozen else __file__))
    sys.anger_runtime = RUNTIME  # type: ignore[attr-defined]
    if here not in sys.path:
        sys.path.insert(0, here)
    os.chdir(here)

    # faster-whisper imports PyAV only to decode audio files, which we never do
    # (we pass it numpy audio), so it isn't bundled. A placeholder keeps the import happy.
    try:
        import av  # noqa: F401
    except ImportError:
        sys.modules["av"] = types.ModuleType("av")

    if not os.path.exists(os.path.join(here, "app.py")):
        _fatal(f"app.py is missing from:\n{here}\n\nKeep AngerManagement.exe in the same folder as the app's .py files.")
        return
    try:
        import app
    except Exception:
        tb = traceback.format_exc()
        try:
            os.makedirs(os.path.join(here, "logs"), exist_ok=True)
            with open(os.path.join(here, "logs", "crash.log"), "a", encoding="utf-8") as f:
                f.write(tb + "\n")
        except OSError:
            pass
        _fatal("Anger Management couldn't start:\n\n" + tb[-1500:])
        return
    app.main()


if __name__ == "__main__":
    main()
