"""
Updates: install from an update .zip, or download the latest version from GitHub.

User data is never touched: settings.json, blocked_words.txt, logs/, models/,
and existing files in sounds/. The current code is backed up to backups/ first.

Command line (used by update.bat):  python updater.py <update.zip>
"""

from __future__ import annotations

import re
import shutil
import subprocess
import sys
import tempfile
import urllib.request
import zipfile
from datetime import datetime
from pathlib import Path

APP_MARKER = "anger_detector.py"
CODE_EXTS = {".py", ".bat", ".txt", ".md"}
NEVER_OVERWRITE = {"settings.json", "blocked_words.txt"}
AUDIO_EXTS = {".mp3", ".wav", ".ogg", ".flac"}
KEEP_BACKUPS = 5
USER_AGENT = "AngerManagement-updater"
# Files only useful when running from source; not installed next to the exe.
DEV_ONLY = {"run.bat", "update.bat", "make_update.bat", "release.bat", "build_exe.bat", "launcher.py",
            "requirements.txt", "requirements-speech.txt"}


class RuntimeTooOld(Exception):
    pass


def runtime_version() -> int | None:
    """The AngerManagement.exe runtime number, or None when running from source."""
    return getattr(sys, "anger_runtime", None)


def is_exe() -> bool:
    return runtime_version() is not None


def parse_version(v: str) -> tuple[int, ...]:
    return tuple(int(x) for x in re.findall(r"\d+", v or "")[:3]) or (0,)


def version_from_text(text: str) -> str | None:
    m = re.search(r'^VERSION\s*=\s*["\']([^"\']+)["\']', text, re.M)
    return m.group(1) if m else None


def min_runtime_from_text(text: str) -> int:
    m = re.search(r"^MIN_RUNTIME\s*=\s*(\d+)", text, re.M)
    return int(m.group(1)) if m else 1


def check_runtime(min_runtime: int) -> None:
    rt = runtime_version()
    if rt is not None and min_runtime > rt:
        raise RuntimeTooOld("This update needs a newer AngerManagement.exe. Download the full package "
                            "(AngerManagement-...-windows.zip) and unzip it over this folder.")


def current_version(app_dir: Path) -> str:
    try:
        return version_from_text((app_dir / "version.py").read_text(encoding="utf-8")) or "0"
    except OSError:
        return "0"


def _zip_root(names: list[str]) -> str:
    """'' if the app files are at the zip root, else 'folder/' (e.g. GitHub's repo-main/)."""
    if APP_MARKER in names:
        return ""
    for n in names:
        if n.endswith("/" + APP_MARKER) and n.count("/") == 1:
            return n[: -len(APP_MARKER)]
    raise ValueError("This zip doesn't contain Anger Management.")


def _allowed(rel: str) -> str | None:
    """Classify a path inside the update: 'code', 'sound', or None (skip)."""
    if not rel or rel.endswith("/") or rel.startswith(("/", "\\")) or ".." in rel.split("/") or ":" in rel:
        return None
    parts = rel.split("/")
    ext = Path(rel).suffix.lower()
    if len(parts) == 1 and ext in CODE_EXTS and parts[0] not in NEVER_OVERWRITE:
        return "code"
    if len(parts) == 2 and parts[0] == "tools" and ext == ".py":
        return "code"
    if len(parts) == 2 and parts[0] == "sounds" and ext in AUDIO_EXTS:
        # sounds/_*.mp3 are the app's own clips (voices) and get replaced; other sounds are only added.
        return "code" if parts[1].startswith("_") else "sound"
    return None


def inspect_zip(path: Path) -> tuple[str, int]:
    """Return (version, min_runtime) of an update zip (raises ValueError if it isn't one)."""
    with zipfile.ZipFile(path) as z:
        root = _zip_root(z.namelist())
        try:
            text = z.read(root + "version.py").decode("utf-8")
        except KeyError:
            return "0", 1
        return version_from_text(text) or "0", min_runtime_from_text(text)


def _backup(app_dir: Path, version: str) -> Path:
    dest = app_dir / "backups" / f"v{version}_{datetime.now():%Y%m%d-%H%M%S}"
    dest.mkdir(parents=True, exist_ok=True)
    for p in app_dir.iterdir():
        if p.is_file() and p.suffix.lower() in CODE_EXTS and p.name not in NEVER_OVERWRITE:
            shutil.copy2(p, dest / p.name)
    if (app_dir / "tools").is_dir():
        shutil.copytree(app_dir / "tools", dest / "tools", dirs_exist_ok=True)
    backups = sorted((app_dir / "backups").iterdir(), key=lambda p: p.stat().st_mtime)
    for old in backups[:-KEEP_BACKUPS]:
        shutil.rmtree(old, ignore_errors=True)
    return dest


def install_zip(zip_path: Path, app_dir: Path, log=None) -> tuple[str, str, list[str]]:
    """Install an update zip over app_dir. Returns (old_version, new_version, changed files)."""
    old = current_version(app_dir)
    exe = is_exe()
    with zipfile.ZipFile(zip_path) as z:
        names = z.namelist()
        root = _zip_root(names)
        new = old
        try:
            text = z.read(root + "version.py").decode("utf-8")
            new = version_from_text(text) or old
            check_runtime(min_runtime_from_text(text))
        except KeyError:
            pass
        backup = _backup(app_dir, old)
        changed = []
        for name in names:
            if not name.startswith(root):
                continue
            rel = name[len(root):]
            kind = _allowed(rel)
            if kind is None:
                continue
            if exe and (rel in DEV_ONLY or rel.startswith("tools/") or rel.startswith("test_")):
                continue
            dest = app_dir / rel
            if kind == "sound" and dest.exists():
                continue
            data = z.read(name)
            if rel.endswith(".bat"):  # batch files break with LF line endings (e.g. from GitHub)
                data = data.replace(b"\r\n", b"\n").replace(b"\n", b"\r\n")
            if dest.exists() and dest.read_bytes() == data:
                continue
            dest.parent.mkdir(parents=True, exist_ok=True)
            tmp = dest.with_name(dest.name + ".new")
            tmp.write_bytes(data)
            tmp.replace(dest)
            changed.append(rel)
    if log:
        log.info("Updated %s -> %s (%d files changed, backup in %s)", old, new, len(changed), backup)
    return old, new, changed


# --------------------------------------------------------------------------- GitHub
def _get(url: str, timeout: float) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def latest_github_version(repo: str, branch: str = "main", timeout: float = 8) -> tuple[str | None, int]:
    """(latest version, its MIN_RUNTIME) from the repo's version.py."""
    text = _get(f"https://raw.githubusercontent.com/{repo}/{branch}/version.py", timeout).decode("utf-8")
    return version_from_text(text), min_runtime_from_text(text)


def download_github_zip(repo: str, branch: str = "main", timeout: float = 60) -> Path:
    data = _get(f"https://codeload.github.com/{repo}/zip/refs/heads/{branch}", timeout)
    fd, path = tempfile.mkstemp(suffix=".zip", prefix="angermgmt-update-")
    with open(fd, "wb") as f:
        f.write(data)
    return Path(path)


def relaunch(app_dir: Path) -> None:
    """Start the app again: the exe directly, or run.bat (which installs any new packages)."""
    if is_exe():
        subprocess.Popen([sys.executable], cwd=str(app_dir))
        return
    flags = getattr(subprocess, "CREATE_NEW_CONSOLE", 0)
    subprocess.Popen(["cmd", "/c", str(app_dir / "run.bat")], cwd=str(app_dir), creationflags=flags)


def main() -> int:
    app_dir = Path(__file__).resolve().parent
    if len(sys.argv) < 2:
        print("Drag an Anger Management update .zip onto update.bat.")
        return 1
    zip_path = Path(sys.argv[1])
    try:
        newv, _ = inspect_zip(zip_path)
    except (ValueError, zipfile.BadZipFile) as e:
        print(f"Not a valid update: {e}")
        return 1
    oldv = current_version(app_dir)
    print(f"Installed version: {oldv}\nUpdate version:    {newv}")
    if parse_version(newv) < parse_version(oldv):
        if input("That's OLDER than what's installed. Install anyway? [y/N] ").strip().lower() != "y":
            return 1
    old, new, changed = install_zip(zip_path, app_dir)
    print(f"Updated {old} -> {new}: {len(changed)} file(s) changed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
