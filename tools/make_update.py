"""Build dist/AngerManagement-v<version>.zip: send it to someone and they install it with
'Install update from file...' in the app (or by dragging it onto update.bat).
The same zip also works as a fresh install: unzip anywhere and run run.bat."""

import json
import sys
import zipfile
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import updater  # noqa: E402
from version import VERSION  # noqa: E402


def files_to_ship() -> list[Path]:
    out = []
    for p in sorted(ROOT.iterdir()):
        if p.is_file() and updater._allowed(p.name) == "code":
            out.append(p)
    for sub, kind in (("tools", "code"), ("sounds", "sound")):
        d = ROOT / sub
        if d.is_dir():
            out += [p for p in sorted(d.iterdir()) if p.is_file() and updater._allowed(f"{sub}/{p.name}") == kind]
    return out


def build() -> Path:
    dist = ROOT / "dist"
    dist.mkdir(exist_ok=True)
    out = dist / f"AngerManagement-v{VERSION}.zip"
    files = files_to_ship()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for p in files:
            z.write(p, p.relative_to(ROOT).as_posix())
        z.writestr("manifest.json", json.dumps({"app": "AngerManagement", "version": VERSION,
                                                "built": datetime.now().isoformat(timespec="seconds")}, indent=2))
    return out


if __name__ == "__main__":
    path = build()
    print(f"Built {path}  ({path.stat().st_size / 1024:.0f} KB, version {VERSION})")
    print("Send this zip to the other computer. There: App tab > 'Install update from file...'.")
