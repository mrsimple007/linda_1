"""Linda as a friend: one warm message a day at most, about the most meaningful thing.

  follow-up   an open task that was due yesterday: "How did it go?" (✅ Done / 📅 Tomorrow)
  celebrate   tasks he finished in the last 24 hours
  streak      practice days in a row reaching a milestone (3, 7, 14, 21, 30, 50, 100)
  slump       a project with progress in the last weeks, quiet for 7-21 days: a gentle question

Facts are computed in code; one free-model call only words them (a template when it is busy). Never the same thing
twice in 7 days, nor something a random check-in (proactive.py) showed in the last 3 days. /friend off stops it.
Design: docs/superpowers/specs/2026-12-24-linda-friend-design.md"""
import datetime
import json
import pathlib
import re
import time

MILESTONES = (3, 7, 14, 21, 30, 50, 100)
SLUMP_MIN, SLUMP_MAX = 7, 21
SEEN_DAYS, NUDGE_DAYS = 7, 3
MAX_LEN = 300
PRIO = {"followup": 3, "streak": 2, "celebrate": 2, "slump": 1}
WORD = ("You are Linda, his personal assistant and a warm friend. Write ONE short message (1-2 sentences, under 250 "
        "characters) about the fact below, the way a friend texts: {how}. Use only the given facts; never invent "
        "names, numbers or events. Plain text, no greeting line, no list, at most one emoji.")
HOW = {"followup": "ask how it went, kindly, no guilt",
       "celebrate": "notice what he finished and be glad with him",
       "streak": "cheer the streak and say why it matters",
       "slump": "ask gently what the next small step could be, no guilt"}
DATED = re.compile(r"^- (\d{4}-\d\d-\d\d) · (.*)$", re.M)


def _kv(agent, key, default):
    try:
        v = json.loads(agent.store.get(key) or "null")
    except (ValueError, TypeError):
        v = None
    return default if v is None else v


def candidates(agent, today, now=None) -> list:
    """Everything a friend could mention today: [{key, kind, prio, facts, title?, task?}]."""
    now = now or time.time()
    out = []
    y = str(today - datetime.timedelta(days=1))
    for tid, title, due in agent.store.q("SELECT id, title, due FROM tasks WHERE status='open' AND due IS NOT NULL"):
        if str(due)[:10] == y:
            out.append({"key": f"fu:{tid}:{y}", "kind": "followup", "task": tid, "title": title,
                        "facts": f"His task “{title}” was due yesterday ({y}) and is still open."})
    done = [t for (t,) in agent.store.q("SELECT title FROM tasks WHERE status='done' AND done_ts >= ? ORDER BY done_ts",
                                        (now - 86400,))]
    if done:
        out.append({"key": f"cel:{today}", "kind": "celebrate", "title": done[0],
                    "facts": "He finished in the last day: " + ", ".join(f"“{t}”" for t in done[:5])
                             + (f" and {len(done) - 5} more" if len(done) > 5 else "") + "."})
    try:
        from linda.skills import practice_stats
        n = practice_stats.streak(agent.store, today)
        if n in MILESTONES:
            out.append({"key": f"streak:{n}:{today}", "kind": "streak", "title": f"{n} days",
                        "facts": f"He has practiced music {n} days in a row, up to today."})
    except Exception as e:
        print("[friend] streak:", repr(e)[:100])
    d = pathlib.Path(agent.data_dir) / "projects"
    for f in sorted(d.glob("*.md")) if d.is_dir() else []:
        if f.stem.lower() in ("readme", "general"):
            continue
        dated = DATED.findall(f.read_text(encoding="utf-8", errors="ignore"))
        if not dated:
            continue
        last, what = max(dated)
        try:
            gap = (today - datetime.date.fromisoformat(last)).days
        except ValueError:
            continue
        if SLUMP_MIN <= gap <= SLUMP_MAX:
            out.append({"key": f"slump:{f.stem}:{last}", "kind": "slump", "title": f.stem,
                        "facts": f"Project {f.stem}: the last progress was {gap} days ago ({last}: {what[:120]})."})
    for c in out:
        c["prio"] = PRIO[c["kind"]]
    return out


def pick(agent, today, now=None):
    """The one thing for today, or None: highest priority, not mentioned in SEEN_DAYS, not just in a check-in."""
    seen, nudged = _kv(agent, "friend:seen", {}), _kv(agent, "nudge:seen", {})

    def recent(table, key, days):
        try:
            return (today - datetime.date.fromisoformat(table.get(key, "1970-01-01"))).days < days
        except ValueError:
            return False
    left = [c for c in candidates(agent, today, now)
            if not recent(seen, c["key"], SEEN_DAYS)
            and not (c.get("task") and recent(nudged, f"task:{c['task']}", NUDGE_DAYS))]
    left.sort(key=lambda c: -c["prio"])
    return left[0] if left else None


def _template(c):
    t = c.get("title", "")
    return {"followup": f"Hey, how did “{t}” go? It was due yesterday.",
            "celebrate": f"Nice work today: you finished “{t}”. 🎉",
            "streak": f"{t} of practice in a row. That's how it sticks, keep it going.",
            "slump": f"{t} has been quiet for a bit. What's one small next step you'd like to take?"}[c["kind"]]


def wording(agent, c, llm=None) -> str:
    """The message: the AI's words when they are usable, else a fixed template. Scrubbed like the About me page."""
    from linda.skills.about import scrub
    if llm is None:
        from linda.channels.telegram.common import llm_text
        llm = lambda s, u: llm_text(agent, s, u, temp=0.7)                    # noqa: E731
    try:
        text = " ".join((llm(WORD.format(how=HOW[c["kind"]]), "FACTS: " + c["facts"]) or "").split())
    except Exception as e:
        print("[friend] wording:", repr(e)[:100])
        text = ""
    if not (10 <= len(text) <= MAX_LEN):
        text = _template(c)
    return scrub(text)[:MAX_LEN]
