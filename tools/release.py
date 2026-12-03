"""Bump the version, build the update zip, and (if this folder is a git repo with a
remote) commit and push so other computers see the update via 'Check for updates'."""

import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
VERSION_FILE = ROOT / "version.py"


def bump(new: str | None) -> str:
    text = VERSION_FILE.read_text(encoding="utf-8")
    cur = re.search(r'^VERSION\s*=\s*"([^"]+)"', text, re.M).group(1)
    if not new:
        parts = [int(x) for x in cur.split(".")]
        parts[-1] += 1
        new = ".".join(map(str, parts))
    VERSION_FILE.write_text(re.sub(r'^VERSION\s*=\s*"[^"]+"', f'VERSION = "{new}"', text, count=1, flags=re.M), encoding="utf-8")
    print(f"Version {cur} -> {new}")
    return new


def git(*args) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True)


def main() -> None:
    new = bump(sys.argv[1] if len(sys.argv) > 1 else None)
    r = subprocess.run([sys.executable, str(ROOT / "tools" / "make_update.py")], cwd=ROOT)
    if r.returncode:
        sys.exit("Building the update zip failed.")
    if not (ROOT / ".git").exists():
        print("\nNot a git repo, so nothing was pushed. Send the zip in dist\ instead,")
        print("or see README.md > 'Online updates' to set up GitHub.")
        return
    if not git("remote").stdout.strip():
        print("\nGit repo has no remote, so nothing was pushed. See README.md > 'Online updates'.")
        return
    git("add", "-A")
    c = git("commit", "-m", f"Release v{new}")
    print(c.stdout.strip() or c.stderr.strip())
    p = git("push")
    print(p.stdout.strip() or p.stderr.strip())
    if p.returncode == 0:
        print(f"\nPushed v{new}. Other computers will see it under 'Check for updates'.")


if __name__ == "__main__":
    main()
