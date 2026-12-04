"""Logging: an app log for troubleshooting, and an events CSV (anger episodes, slurs)."""

from __future__ import annotations

import csv
import logging
import sys
import threading
from datetime import date, datetime, timedelta
from logging.handlers import RotatingFileHandler
from pathlib import Path

EVENT_FIELDS = ["date", "time", "type", "duration_s", "peak", "avg", "threshold", "detail", "word"]


def setup_logging(log_dir: Path) -> logging.Logger:
    log_dir.mkdir(parents=True, exist_ok=True)
    log = logging.getLogger("angermgmt")
    if log.handlers:
        return log
    log.setLevel(logging.INFO)
    h = RotatingFileHandler(log_dir / "app.log", maxBytes=1_000_000, backupCount=3, encoding="utf-8")
    h.setFormatter(logging.Formatter("%(asctime)s %(levelname)-7s %(message)s", "%Y-%m-%d %H:%M:%S"))
    log.addHandler(h)
    if sys.stderr is not None:  # pythonw has no console
        log.addHandler(logging.StreamHandler())

    def excepthook(exc_type, exc, tb):
        log.critical("Uncaught exception", exc_info=(exc_type, exc, tb))

    sys.excepthook = excepthook
    threading.excepthook = lambda a: log.critical(
        "Uncaught exception in thread %s", a.thread.name if a.thread else "?", exc_info=(a.exc_type, a.exc_value, a.exc_traceback)
    )
    return log


class EventLog:
    def __init__(self, log_dir: Path, log: logging.Logger):
        self.path = log_dir / "events.csv"
        self.log = log
        self._lock = threading.Lock()
        self._ep: dict | None = None
        if not self.path.exists():
            with self.path.open("w", newline="", encoding="utf-8") as f:
                csv.writer(f).writerow(EVENT_FIELDS)
        else:
            self._upgrade_header()
        self._today = date.today()
        self.today = self._compute_today()

    # ---- anger episodes
    def start_episode(self, threshold: float, sound: str) -> None:
        self._ep = {"start": datetime.now(), "peak": 0.0, "sum": 0.0, "n": 0, "threshold": threshold, "sound": sound}

    def update_episode(self, score: float) -> None:
        if self._ep:
            self._ep["peak"] = max(self._ep["peak"], score)
            self._ep["sum"] += score
            self._ep["n"] += 1

    def end_episode(self) -> tuple[float, float] | None:
        """Close the current episode; returns (duration_s, peak)."""
        ep, self._ep = self._ep, None
        if not ep:
            return None
        dur = (datetime.now() - ep["start"]).total_seconds()
        avg = ep["sum"] / max(1, ep["n"])
        self._write(ep["start"], "anger", f"{dur:.1f}", f"{ep['peak']:.0f}", f"{avg:.0f}", f"{ep['threshold']:.0f}", ep["sound"])
        self.log.info("Anger episode: %.1fs, peak %.0f", dur, ep["peak"])
        self._roll()
        self.today["episodes"] += 1
        self.today["anger_seconds"] += dur
        self.today["peak"] = max(self.today["peak"], ep["peak"])
        return dur, ep["peak"]

    # ---- slurs
    def _upgrade_header(self) -> None:
        """Files from before 1.3.2 have no "word" column: add it (old rows keep it empty)."""
        try:
            with self.path.open(newline="", encoding="utf-8") as f:
                rows = list(csv.reader(f))
            if rows and rows[0] != EVENT_FIELDS:
                rows[0] = EVENT_FIELDS
                tmp = self.path.with_name(self.path.name + ".new")
                with tmp.open("w", newline="", encoding="utf-8") as f:
                    csv.writer(f).writerows(rows)
                tmp.replace(self.path)
        except OSError:
            self.log.exception("Couldn't upgrade events log")

    def slur(self, masked_word: str, lang: str, word: str = "") -> None:
        """The masked word goes in `detail`; the real word in `word` (History can unblur it)."""
        self._write(datetime.now(), "slur", "", "", "", "", f"{masked_word} ({lang})", word)
        self.log.info("Slur detected: %s (%s)", masked_word, lang)
        self._roll()
        self.today["slurs"] += 1

    def jar_paid(self, amount: str) -> None:
        self._write(datetime.now(), "jar", "", "", "", "", f"paid {amount}")
        self.log.info("Swear jar emptied: %s", amount)

    # ---- reading
    def _write(self, when: datetime, *fields) -> None:
        with self._lock:
            try:
                with self.path.open("a", newline="", encoding="utf-8") as f:
                    csv.writer(f).writerow([when.strftime("%Y-%m-%d"), when.strftime("%H:%M:%S"), *fields])
            except OSError:
                self.log.exception("Couldn't write events log")

    def rows(self) -> list[dict]:
        with self._lock:
            try:
                with self.path.open(newline="", encoding="utf-8") as f:
                    return list(csv.DictReader(f))
            except OSError:
                return []

    def _roll(self) -> None:
        if date.today() != self._today:
            self._today = date.today()
            self.today = {"episodes": 0, "anger_seconds": 0.0, "peak": 0.0, "slurs": 0}

    def _compute_today(self) -> dict:
        stats = {"episodes": 0, "anger_seconds": 0.0, "peak": 0.0, "slurs": 0}
        today = date.today().isoformat()
        for r in self.rows():
            if r.get("date") != today:
                continue
            if r.get("type") == "anger":
                stats["episodes"] += 1
                stats["anger_seconds"] += float(r.get("duration_s") or 0)
                stats["peak"] = max(stats["peak"], float(r.get("peak") or 0))
            elif r.get("type") == "slur":
                stats["slurs"] += 1
        return stats

    def daily_summary(self, days: int = 14) -> list[dict]:
        cutoff = (date.today() - timedelta(days=days - 1)).isoformat()
        by_day: dict[str, dict] = {}
        for r in self.rows():
            d = r.get("date", "")
            if d < cutoff:
                continue
            s = by_day.setdefault(d, {"date": d, "episodes": 0, "anger_seconds": 0.0, "peak": 0.0, "slurs": 0})
            if r.get("type") == "anger":
                s["episodes"] += 1
                s["anger_seconds"] += float(r.get("duration_s") or 0)
                s["peak"] = max(s["peak"], float(r.get("peak") or 0))
            elif r.get("type") == "slur":
                s["slurs"] += 1
        return sorted(by_day.values(), key=lambda s: s["date"], reverse=True)


def fmt_duration(seconds: float) -> str:
    seconds = int(round(seconds))
    if seconds < 60:
        return f"{seconds}s"
    m, s = divmod(seconds, 60)
    if m < 60:
        return f"{m}m {s:02d}s"
    h, m = divmod(m, 60)
    return f"{h}h {m:02d}m"
