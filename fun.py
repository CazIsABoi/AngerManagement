"""Swear jar, calm streaks and achievements. Pure logic (no UI) so it can be tested.

State lives in settings["fun"] (a plain dict) so it survives restarts:
    jar            current amount owed
    jar_paid       total ever paid
    unlocked       {achievement id: "YYYY-MM-DD"}
    best_streak    longest calm streak in seconds
    words_total    words caught, all time
    chipmunk_s     seconds spent as a chipmunk in voice chat
"""

from __future__ import annotations

from collections import deque
from datetime import date, datetime

# id, title, how to get it
ACHIEVEMENTS = [
    ("triggered", "Triggered", "Set off the anger alarm for the first time."),
    ("rage_quit", "Rage quit", "Keep the alarm going for 30 seconds straight."),
    ("meltdown", "Meltdown", "Hit an anger score of 97 or more."),
    ("speedrun", "Speedrun", "Get angry within a minute of starting to listen."),
    ("repeat_offender", "Repeat offender", "5 anger episodes within 10 minutes."),
    ("broken_record", "Broken record", "10 anger episodes in one day."),
    ("night_owl", "Night owl", "Get angry between 02:00 and 05:00."),
    ("double_trouble", "Double trouble", "Say a bad word while the alarm is already going."),
    ("potty_mouth", "Potty mouth", "10 bad words caught in one day."),
    ("sailor", "Sailor", "50 bad words caught in total."),
    ("big_spender", "Big spender", "Owe 100 or more to the swear jar."),
    ("paid_up", "Paid up", "Empty the swear jar."),
    ("helium", "Helium", "Spend 10 seconds as a chipmunk in voice chat."),
    ("silenced", "Silenced", "Get a time-out in voice chat."),
    ("serial_muter", "Serial offender", "Get 5 time-outs in one day."),
    ("challenge", "Challenge accepted", "Complete a daily challenge."),
    ("all_three", "Overachiever", "Complete all 3 daily challenges in one day."),
    ("bingo", "Bingo!", "Get a line on the rage bingo card."),
    ("blackout", "Full house", "Mark every square on a rage bingo card."),
    ("challenge", "Challenge accepted", "Complete a daily challenge."),
    ("all_three", "Overachiever", "Complete all 3 daily challenges in one day."),
    ("bingo", "Bingo!", "Get a line on the rage bingo card."),
    ("blackout", "Full house", "Mark every square on a rage bingo card."),
    ("zen_apprentice", "Zen apprentice", "Stay calm for 1 hour while listening."),
    ("zen_master", "Zen master", "Stay calm for 3 hours while listening."),
]
TITLES = {a: t for a, t, _ in ACHIEVEMENTS}
DESCRIPTIONS = {a: d for a, _, d in ACHIEVEMENTS}


def fmt_money(amount: float, currency: str) -> str:
    text = f"{amount:.0f}" if abs(amount - round(amount)) < 1e-9 else f"{amount:.2f}"
    cur = (currency or "").strip()
    if not cur:
        return text
    return f"{cur}{text}" if cur in ("$", "€", "£") else f"{text} {cur}"


class FunTracker:
    def __init__(self, state: dict):
        self.state = state
        state.setdefault("jar", 0.0)
        state.setdefault("jar_paid", 0.0)
        state.setdefault("unlocked", {})
        state.setdefault("best_streak", 0.0)
        state.setdefault("words_total", None)
        state.setdefault("chipmunk_s", 0.0)
        self.streak = 0.0                  # current calm streak (seconds listening without the alarm)
        self.listen_started: float | None = None
        self._episodes: deque[float] = deque()
        self._day = date.today()
        self.words_today = 0
        self.episodes_today = 0
        self.timeouts_today = 0

    # ---------------------------------------------------------------- helpers
    def unlock(self, aid: str) -> list[str]:
        if aid in self.state["unlocked"] or aid not in TITLES:
            return []
        self.state["unlocked"][aid] = date.today().isoformat()
        return [aid]

    def _roll_day(self) -> None:
        if date.today() != self._day:
            self._day = date.today()
            self.words_today = self.episodes_today = self.timeouts_today = 0

    # ---------------------------------------------------------------- events
    def listening(self, now: float) -> None:
        self.listen_started = now

    def episode_start(self, now: float, when: datetime | None = None) -> list[str]:
        self._roll_day()
        when = when or datetime.now()
        got = self.unlock("triggered")
        self.streak = 0.0
        self.episodes_today += 1
        self._episodes.append(now)
        while self._episodes and now - self._episodes[0] > 600:
            self._episodes.popleft()
        if len(self._episodes) >= 5:
            got += self.unlock("repeat_offender")
        if self.episodes_today >= 10:
            got += self.unlock("broken_record")
        if self.listen_started is not None and now - self.listen_started <= 60:
            got += self.unlock("speedrun")
        if 2 <= when.hour < 5:
            got += self.unlock("night_owl")
        return got

    def episode_end(self, duration: float, peak: float, anger_fine: float = 0.0) -> list[str]:
        got = []
        if duration >= 30:
            got += self.unlock("rage_quit")
        if peak >= 97:
            got += self.unlock("meltdown")
        if anger_fine > 0:
            got += self.add_to_jar(anger_fine)
        return got

    def word(self, alarming: bool, fine: float = 0.0) -> list[str]:
        self._roll_day()
        self.words_today += 1
        self.state["words_total"] = (self.state.get("words_total") or 0) + 1
        got = []
        if alarming:
            got += self.unlock("double_trouble")
        if self.words_today >= 10:
            got += self.unlock("potty_mouth")
        if self.state["words_total"] >= 50:
            got += self.unlock("sailor")
        if fine > 0:
            got += self.add_to_jar(fine)
        return got

    def timeout(self) -> list[str]:
        self._roll_day()
        self.timeouts_today += 1
        got = self.unlock("silenced")
        if self.timeouts_today >= 5:
            got += self.unlock("serial_muter")
        return got

    def add_to_jar(self, amount: float) -> list[str]:
        self.state["jar"] = round(self.state["jar"] + amount, 2)
        return self.unlock("big_spender") if self.state["jar"] >= 100 else []

    def empty_jar(self) -> list[str]:
        paid = self.state["jar"]
        self.state["jar_paid"] = round(self.state["jar_paid"] + paid, 2)
        self.state["jar"] = 0.0
        return self.unlock("paid_up") if paid > 0 else []

    def tick(self, dt: float, listening: bool, alarming: bool, chipmunk: bool) -> list[str]:
        """Call regularly with the seconds since the last call."""
        got: list[str] = []
        dt = max(0.0, min(dt, 2.0))   # ignore sleeps / long stalls
        if chipmunk:
            self.state["chipmunk_s"] += dt
            if self.state["chipmunk_s"] >= 10:
                got += self.unlock("helium")
        if listening and not alarming:
            self.streak += dt
            if self.streak > self.state["best_streak"]:
                self.state["best_streak"] = self.streak
            if self.streak >= 3600:
                got += self.unlock("zen_apprentice")
            if self.streak >= 3 * 3600:
                got += self.unlock("zen_master")
        return got
