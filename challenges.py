"""Daily challenges and the weekly rage bingo card. All state lives in a plain dict (saved in settings)."""

from __future__ import annotations

import random
from collections import deque
from datetime import date, datetime

# id: (text, target, unit for the progress text, needs) - progress counters live in state["day"]["p"]
CHALLENGES = {
    "no_words_1h": ("Go 1 hour of listening without a bad word", 3600, "time", "words"),
    "no_slurs_3h": ("Go 3 hours of listening without a slur", 3 * 3600, "time", "words"),
    "streak_30": ("Stay calm for 30 minutes in a row", 1800, "time", None),
    "streak_90": ("Stay calm for 90 minutes in a row", 5400, "time", None),
    "calm_2h": ("Spend 2 hours calm while listening today", 7200, "time", None),
    "quick_calm": ("Calm down within 10 seconds, 3 times", 3, "count", None),
    "gentle": ("Have an anger episode that never goes above 85", 1, "count", None),
    "few_episodes": ("Listen for 2 hours with at most 2 anger episodes", 7200, "time", None),
}
DAILY = 3

# id: (label, needs) - needs is a setting check (see _available), None = always possible
BINGO = {
    "night": ("Rage between midnight and 5", None),
    "morning": ("Get angry before 10:00", None),
    "weekend": ("Get angry on a weekend", None),
    "speedrun": ("Angry within 1 min of starting", None),
    "three_in_10": ("3 episodes in 10 minutes", None),
    "five_eps": ("5 episodes in one day", None),
    "peak90": ("Hit 90+ on the meter", None),
    "meltdown": ("Hit 97+ on the meter", None),
    "rage30": ("Alarm for 30 s straight", None),
    "quick10": ("Calm down within 10 s", None),
    "streak60": ("1 hour calm streak", None),
    "listen3h": ("Listen 3 hours in a day", None),
    "achievement": ("Unlock an achievement", None),
    "challenge": ("Finish a daily challenge", None),
    "comment": ("Get a situation comment", "situational"),
    "swear_sv": ("Swear in Swedish", "swears"),
    "swear_en": ("Swear in English", "swears"),
    "double": ("Bad word while the alarm is on", "words"),
    "ten_words": ("10 bad words in a day", "words"),
    "muted": ("Get a time-out", "timeout_enabled"),
    "apology": ("Get an auto-apology", "apology"),
    "hold": ("Get put on hold", "hold_music"),
    "replay": ("Get an instant replay", "replay_enabled"),
    "chaos": ("Get pranked by chaos mode", "chaos_enabled"),
    "chipmunk": ("Become a chipmunk", "effects"),
    "demon": ("Become a demon", "effects"),
    "robot": ("Become a robot", "effects"),
    "echo": ("Get an echo voice", "effects"),
    "soundboard": ("Use the soundboard", "soundboard_enabled"),
    "jar_paid": ("Pay the swear jar", "jar_enabled"),
    "applause": ("Get a calm-down reaction", "calm_reaction"),
}
FREE = "free"


def _available(settings: dict) -> list[str]:
    s = settings
    words = bool(s.get("slur_enabled"))
    ok = {
        None: True,
        "words": words,
        "swears": words and bool(s.get("slur_swears")),
        "effects": s.get("anger_effect", "off") != "off" or s.get("slur_effect", "off") != "off" or bool(s.get("chaos_enabled")),
        "calm_reaction": s.get("calm_reaction", "off") != "off",
        "timeout_enabled": words and bool(s.get("timeout_enabled")),
        "apology": words and bool(s.get("apology")),
    }
    return [b for b, (_, need) in BINGO.items() if ok.get(need, bool(s.get(need)))]


def week_key(d: date) -> str:
    y, w, _ = d.isocalendar()
    return f"{y}-W{w:02d}"


class Challenges:
    def __init__(self, state: dict):
        self.state = state
        self._episodes: deque[float] = deque()

    # ---------------------------------------------------------------- daily / weekly reset
    def roll(self, settings: dict, today: date | None = None) -> None:
        today = today or date.today()
        day = self.state.get("day")
        if not day or day.get("date") != today.isoformat():
            words = bool(settings.get("slur_enabled"))
            pool = [c for c, v in CHALLENGES.items() if v[3] is None or (v[3] == "words" and words)]
            rng = random.Random(today.toordinal())
            self.state["day"] = {"date": today.isoformat(), "ids": rng.sample(pool, DAILY), "done": [], "failed": [],
                                 "p": {}}
        card = self.state.get("bingo")
        if not card or card.get("week") != week_key(today):
            self.new_card(settings, today)

    def new_card(self, settings: dict, today: date | None = None) -> None:
        today = today or date.today()
        pool = _available(settings)
        size = 5 if len(pool) >= 24 else 4 if len(pool) >= 15 else 3
        rng = random.Random()
        cells = rng.sample(pool, size * size - 1)
        cells.insert(len(cells) // 2, FREE)
        self.state["bingo"] = {"week": week_key(today), "size": size, "cells": cells, "marked": [FREE], "lines": 0,
                               "full": False}

    # ---------------------------------------------------------------- progress
    def _p(self) -> dict:
        return self.state["day"]["p"]

    def _value(self, cid: str) -> float:
        p = self._p()
        return {"no_words_1h": p.get("since_word", 0), "no_slurs_3h": p.get("since_slur", 0),
                "streak_30": p.get("best_streak", 0), "streak_90": p.get("best_streak", 0),
                "calm_2h": p.get("calm", 0), "quick_calm": p.get("quick", 0), "gentle": p.get("gentle", 0),
                "few_episodes": p.get("listen", 0)}[cid]

    def progress(self) -> list[tuple[str, str, float, str]]:
        """[(id, text, fraction 0-1, "done" | "failed" | "active")] for today."""
        day = self.state["day"]
        out = []
        for cid in day["ids"]:
            text, target, unit, _ = CHALLENGES[cid]
            st = "done" if cid in day["done"] else "failed" if cid in day["failed"] else "active"
            frac = 1.0 if st == "done" else min(1.0, self._value(cid) / target)
            out.append((cid, text, frac, st))
        return out

    def progress_text(self, cid: str) -> str:
        text, target, unit, _ = CHALLENGES[cid]
        v = min(self._value(cid), target)
        if unit == "count":
            return f"{int(v)}/{target}"
        return f"{int(v // 60)}/{target // 60} min"

    def _check(self) -> list[tuple]:
        day = self.state["day"]
        notes = []
        if self._p().get("episodes", 0) > 2 and "few_episodes" in day["ids"] and "few_episodes" not in day["done"] \
                and "few_episodes" not in day["failed"]:
            day["failed"].append("few_episodes")
        for cid in day["ids"]:
            if cid in day["done"] or cid in day["failed"]:
                continue
            if self._value(cid) >= CHALLENGES[cid][1]:
                day["done"].append(cid)
                notes.append(("challenge", CHALLENGES[cid][0]))
                if len(day["done"]) == DAILY:
                    notes.append(("all_three",))
        if any(n[0] == "challenge" for n in notes):
            notes += self.mark("challenge")
        return notes

    # ---------------------------------------------------------------- bingo
    def mark(self, cell: str) -> list[tuple]:
        card = self.state.get("bingo")
        if not card or cell not in card["cells"] or cell in card["marked"]:
            return []
        card["marked"].append(cell)
        notes = [("cell", BINGO[cell][0])]
        lines = self.lines()
        if lines > card["lines"]:
            card["lines"] = lines
            notes.append(("bingo", lines))
        if not card["full"] and len(card["marked"]) == len(card["cells"]):
            card["full"] = True
            notes.append(("blackout",))
        return notes

    def lines(self) -> int:
        card = self.state["bingo"]
        n, cells, marked = card["size"], card["cells"], set(card["marked"])
        grid = [[cells[r * n + c] in marked for c in range(n)] for r in range(n)]
        count = sum(all(row) for row in grid) + sum(all(grid[r][c] for r in range(n)) for c in range(n))
        count += all(grid[i][i] for i in range(n)) + all(grid[i][n - 1 - i] for i in range(n))
        return count

    # ---------------------------------------------------------------- events
    def tick(self, dt: float, listening: bool, alarming: bool) -> list[tuple]:
        if not listening:
            return []
        dt = max(0.0, min(dt, 2.0))
        p = self._p()
        p["listen"] = p.get("listen", 0) + dt
        p["since_word"] = p.get("since_word", 0) + dt
        p["since_slur"] = p.get("since_slur", 0) + dt
        notes = []
        if not alarming:
            p["calm"] = p.get("calm", 0) + dt
            p["streak"] = p.get("streak", 0) + dt
            p["best_streak"] = max(p.get("best_streak", 0), p["streak"])
            if p["streak"] >= 3600:
                notes += self.mark("streak60")
        if p["listen"] >= 3 * 3600:
            notes += self.mark("listen3h")
        return notes + self._check()

    def event(self, name: str, **kw) -> list[tuple]:
        p = self._p()
        notes: list[tuple] = []
        if name == "episode_start":
            now, when = kw["now"], kw.get("when") or datetime.now()
            p["episodes"] = p.get("episodes", 0) + 1
            p["streak"] = 0
            self._episodes.append(now)
            while self._episodes and now - self._episodes[0] > 600:
                self._episodes.popleft()
            if when.hour < 5:
                notes += self.mark("night")
            if 5 <= when.hour < 10:
                notes += self.mark("morning")
            if when.weekday() >= 5:
                notes += self.mark("weekend")
            if kw.get("since_listen", 1e9) <= 60:
                notes += self.mark("speedrun")
            if len(self._episodes) >= 3:
                notes += self.mark("three_in_10")
            if p["episodes"] >= 5:
                notes += self.mark("five_eps")
        elif name == "episode_end":
            dur, peak = kw["duration"], kw["peak"]
            if dur < 10:
                p["quick"] = p.get("quick", 0) + 1
                notes += self.mark("quick10")
            if peak <= 85:
                p["gentle"] = p.get("gentle", 0) + 1
            if peak >= 90:
                notes += self.mark("peak90")
            if peak >= 97:
                notes += self.mark("meltdown")
            if dur >= 30:
                notes += self.mark("rage30")
        elif name == "word":
            p["since_word"] = 0
            if kw.get("kind") == "slur":
                p["since_slur"] = 0
            elif kw.get("kind") == "swear":
                notes += self.mark("swear_sv" if kw.get("lang") == "sv" else "swear_en")
            if kw.get("alarming"):
                notes += self.mark("double")
            if kw.get("words_today", 0) >= 10:
                notes += self.mark("ten_words")
        elif name == "effect":
            notes += self.mark(kw["mode"])
        else:
            notes += self.mark(name)
        return notes + self._check()
