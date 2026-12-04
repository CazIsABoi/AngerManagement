"""Rage Wrapped: a colourful stats report (self-contained HTML page) from the events log."""

from __future__ import annotations

import html
from collections import Counter
from datetime import date, timedelta

PERIODS = {"week": ("This week", 7), "month": ("This month", 30), "year": ("This year", 365), "all": ("All time", 100000)}
DAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]


def _f(v, default=0.0) -> float:
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def _dur(seconds: float) -> str:
    seconds = int(round(seconds))
    if seconds < 60:
        return f"{seconds} s"
    if seconds < 3600:
        return f"{seconds // 60} min {seconds % 60} s"
    return f"{seconds // 3600} h {seconds % 3600 // 60} min"


def stats(rows: list[dict], period: str, today: date | None = None) -> dict:
    today = today or date.today()
    start = today - timedelta(days=PERIODS[period][1] - 1)
    sel = []
    for r in rows:
        try:
            d = date.fromisoformat(r.get("date", ""))
        except ValueError:
            continue
        if start <= d <= today:
            sel.append((d, r))
    anger = [(d, r) for d, r in sel if r.get("type") == "anger"]
    words = [(d, r) for d, r in sel if r.get("type") == "slur"]
    paid = [r for _, r in sel if r.get("type") == "jar"]
    st = {"period": period, "label": PERIODS[period][0], "from": min((d for d, _ in sel), default=today), "to": today,
          "episodes": len(anger), "rage_seconds": sum(_f(r.get("duration_s")) for _, r in anger),
          "words": len(words), "paid": [r.get("detail", "").replace("paid ", "") for r in paid]}
    if anger:
        longest = max(anger, key=lambda x: _f(x[1].get("duration_s")))
        st["longest"] = (longest[0], longest[1].get("time", ""), _f(longest[1].get("duration_s")), _f(longest[1].get("peak")))
        peak = max(anger, key=lambda x: _f(x[1].get("peak")))
        st["peak"] = (peak[0], peak[1].get("time", ""), _f(peak[1].get("peak")))
        per_day = Counter(d for d, _ in anger)
        st["worst_day"] = per_day.most_common(1)[0]
        hours = Counter(int((r.get("time") or "0")[:2] or 0) for _, r in anger)
        st["hours"] = [hours.get(h, 0) for h in range(24)]
        st["worst_hour"] = max(range(24), key=lambda h: hours.get(h, 0))
        wd = Counter(d.weekday() for d, _ in anger)
        st["worst_weekday"] = max(range(7), key=lambda k: wd.get(k, 0))
        days_with = len(per_day)
        span = (today - st["from"]).days + 1
        st["calm_days"] = max(0, span - days_with)
    if words:
        st["top_words"] = Counter((r.get("word") or "").lower() or r.get("detail", "").split(" ")[0] for _, r in words).most_common(5)
        st["masked"] = {(r.get("word") or "").lower(): r.get("detail", "").split(" ")[0] for _, r in words}
        langs = Counter(r.get("detail", "")[-3:-1] for _, r in words)
        st["langs"] = {"sv": langs.get("sv", 0), "en": langs.get("en", 0)}
        st["word_day"] = Counter(d for d, _ in words).most_common(1)[0]
    return st


def persona(st: dict) -> tuple[str, str]:
    """A silly title for the period."""
    if not st["episodes"] and not st["words"]:
        return "The Monk", "Not a single outburst. Are you even human?"
    if st.get("worst_hour") is not None and st["worst_hour"] < 5:
        return "The Night Goblin", "Your rage peaks while everyone else is asleep."
    if st["words"] > 3 * max(1, st["episodes"]):
        return "The Sailor", "You don't shout much. You just swear. A lot."
    if st.get("longest") and st["longest"][2] >= 60:
        return "The Volcano", "Rare, but when you blow, you really blow."
    if st["episodes"] >= 20:
        return "The Pressure Cooker", "Constantly simmering, regularly hissing."
    if st.get("peak") and st["peak"][2] >= 95:
        return "The Air Raid Siren", "Your top volume can be heard from space."
    return "The Grumbler", "Short little bursts of grump. Mostly harmless."


def build_html(st: dict, fun_state: dict, currency: str, show_words: bool, titles: dict, version: str) -> str:
    e = html.escape
    title, sub = persona(st)
    cards = []

    def card(color: str, big: str, small: str, extra: str = "") -> None:
        cards.append(f'<section class="card" style="--c1:{color}"><div class="big">{big}</div>'
                     f'<div class="small">{small}</div>{extra}</section>')

    card("#7b2ff7", e(title), e(sub), f'<div class="tag">Your {e(st["label"].lower())} in rage</div>')
    card("#f72585", f'{st["episodes"]}', "anger episodes",
         f'<div class="tag">{_dur(st["rage_seconds"])} of alarm in total</div>')
    if st.get("longest"):
        d, t, dur, pk = st["longest"]
        card("#ff6d00", _dur(dur), "your longest meltdown",
             f'<div class="tag">{d.strftime("%A %d %B")} at {e(t[:5])}, peaking at {pk:.0f}</div>')
    if st.get("peak"):
        d, t, pk = st["peak"]
        card("#e63946", f"{pk:.0f}/100", "your loudest moment", f'<div class="tag">{d.strftime("%A %d %B")} at {e(t[:5])}</div>')
    if st.get("worst_day"):
        d, n = st["worst_day"]
        bars = "".join(f'<i style="height:{4 + 96 * v / max(1, max(st["hours"]))}%" title="{h}:00 - {v}"></i>'
                       for h, v in enumerate(st["hours"]))
        card("#3a86ff", d.strftime("%A %d %B"), f"your angriest day ({n} episodes)",
             f'<div class="tag">Most dangerous hour: {st["worst_hour"]:02d}:00. Worst weekday: {DAYS[st["worst_weekday"]]}s.</div>'
             f'<div class="hours">{bars}</div><div class="axis"><span>00</span><span>06</span><span>12</span><span>18</span><span>23</span></div>')
    if st.get("calm_days") is not None and st["episodes"]:
        card("#06d6a0", f'{st["calm_days"]}', "days without a single episode")
    if st["words"]:
        top = ""
        for w, n in st.get("top_words", []):
            shown = w if show_words else st.get("masked", {}).get(w, w[:1] + "*" * max(1, len(w) - 1))
            top += f"<li><b>{e(shown)}</b><span>{n}×</span></li>"
        langs = st.get("langs", {})
        card("#8338ec", f'{st["words"]}', "bad words caught",
             f'<ol class="top">{top}</ol><div class="tag">Swedish {langs.get("sv", 0)} · English {langs.get("en", 0)}</div>')
    jar, jar_paid = fun_state.get("jar", 0.0), fun_state.get("jar_paid", 0.0)

    def money(v: float) -> str:
        t = f"{v:.0f}" if abs(v - round(v)) < 1e-9 else f"{v:.2f}"
        return f"{t} {currency}".strip()
    if jar or jar_paid:
        card("#ffbe0b", money(jar), "still owed to the swear jar", f'<div class="tag">Paid so far: {money(jar_paid)}</div>')
    best = fun_state.get("best_streak", 0.0)
    unlocked = fun_state.get("unlocked", {})
    in_period = [a for a, d in unlocked.items() if d and st["from"].isoformat() <= d <= st["to"].isoformat()]
    ach = "".join(f"<li>{e(titles.get(a, a))}</li>" for a in in_period) or "<li>None this time</li>"
    card("#118ab2", _dur(best), "your best calm streak ever", f'<div class="tag">Achievements unlocked:</div><ul class="ach">{ach}</ul>')

    period = f'{st["from"].strftime("%d %b %Y")} - {st["to"].strftime("%d %b %Y")}'
    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Rage Wrapped - {e(st["label"])}</title>
<style>
*{{box-sizing:border-box}} body{{margin:0;background:#111216;color:#fff;font-family:"Segoe UI",system-ui,sans-serif}}
header{{text-align:center;padding:48px 16px 8px}} header h1{{font-size:56px;margin:0;letter-spacing:-1px;
background:linear-gradient(90deg,#f72585,#ffbe0b,#06d6a0);-webkit-background-clip:text;background-clip:text;color:transparent}}
header p{{color:#9a9ca5;margin:6px 0 0}}
main{{display:grid;grid-template-columns:repeat(auto-fill,minmax(300px,1fr));gap:18px;padding:28px;max-width:1100px;margin:auto}}
.card{{border-radius:22px;padding:28px;min-height:220px;background:linear-gradient(145deg,var(--c1),#111216 140%);
box-shadow:0 10px 30px rgba(0,0,0,.4);display:flex;flex-direction:column;justify-content:center}}
.big{{font-size:44px;font-weight:800;line-height:1.05}} .small{{font-size:18px;opacity:.9;margin-top:6px}}
.tag{{margin-top:14px;font-size:14px;opacity:.85}}
.hours{{display:flex;align-items:flex-end;gap:2px;height:60px;margin-top:14px}} .hours i{{flex:1;background:rgba(255,255,255,.75);border-radius:2px}}
.axis{{display:flex;justify-content:space-between;font-size:11px;opacity:.7}}
.top{{margin:12px 0 0;padding-left:22px}} .top li{{font-size:18px;margin:2px 0}} .top span{{opacity:.75;margin-left:10px}}
.ach{{margin:6px 0 0;padding-left:20px;font-size:14px}}
footer{{text-align:center;color:#6c6f78;font-size:12px;padding:10px 0 30px}}
</style></head><body>
<header><h1>Rage Wrapped</h1><p>{e(st["label"])} · {e(period)}</p></header>
<main>{"".join(cards)}</main>
<footer>Made by Anger Management {e(version)} on this computer. Nothing was uploaded.</footer>
</body></html>"""
