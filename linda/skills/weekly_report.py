"""The Sunday "how you did" part of the weekly review: tasks done / added / overdue and the share done, against the
week before; ideas and goals you saved; notes you removed; your practice. Read from the tasks table, the audit log
(every action Linda took) and the index of your files."""
import datetime
import json


def _audit(store, start, end):
    """[(date, tool, args)] of Linda's actions in [start, end]."""
    rows = store.db.execute("SELECT timestamp, tool, arguments FROM audit_log WHERE timestamp >= ? AND timestamp < ?",
                            (f"{start}T00:00", f"{end + datetime.timedelta(days=1)}T00:00")).fetchall()
    out = []
    for ts, tool, args in rows:
        try:
            out.append((datetime.date.fromisoformat(str(ts)[:10]), tool, json.loads(args or "{}")))
        except ValueError:
            continue
    return out


def tasks(store, start, end, today=None):
    today = today or end
    day = lambda ts: datetime.date.fromtimestamp(float(ts)) if ts else None
    rows = store.db.execute("SELECT title, due, status, created, done_ts FROM tasks").fetchall()
    done = [t for t, _, st, _, dts in rows if st == "done" and dts and start <= day(dts) <= end]
    added = [t for t, _, _, c, _ in rows if c and start <= day(c) <= end]
    due_week = [(t, st) for t, due, st, _, _ in rows if due and start <= datetime.date.fromisoformat(due[:10]) <= end]
    overdue = [t for t, due, st, _, _ in rows if st == "open" and due and due[:10] < str(today)]
    share = round(100 * sum(1 for _, st in due_week if st == "done") / len(due_week)) if due_week else None
    return {"done": done, "added": added, "overdue": overdue, "share": share, "due": len(due_week)}


def sections(agent, start, end):
    """The report as card sections."""
    from linda.skills import practice_stats
    esc = lambda s: str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    store = agent.store
    t = tasks(store, start, end)
    p = tasks(store, start - datetime.timedelta(days=7), start - datetime.timedelta(days=1))
    trend = lambda a, b: "" if b == a else (f" (↑ from {b})" if a > b else f" (↓ from {b})")
    lines = [f"✅ Done <b>{len(t['done'])}</b>{trend(len(t['done']), len(p['done']))} · ➕ added <b>{len(t['added'])}</b>"
             + (f" · ⚠️ overdue <b>{len(t['overdue'])}</b>" if t["overdue"] else "")]
    if t["share"] is not None:
        lines.append(f"Of the {t['due']} tasks due this week you finished <b>{t['share']}%</b>"
                     + (" 👏" if t["share"] >= 80 else ""))
    if t["overdue"]:
        lines += [f"• still open: {esc(x[:90])}" for x in t["overdue"][:4]]
    out = [("📊 How you did", lines)]
    try:                                                  # the weekly plan's goals: reached / how far
        from linda.skills import weekly_goals
        wg = weekly_goals.week_lines(agent, end)
        if wg:
            out.append(("🎯 Weekly goals", wg))
    except Exception as e:
        print("[weekly report] weekly goals:", repr(e)[:100])
    acts = _audit(store, start, end)
    ideas, goals = [], []
    try:                                                  # what is in your files NOW (a save taken back is not counted)
        from linda.memory import index
        ideas = [r["title"] for k in ("idea", "project_idea") for r in index.items(agent, k)
                 if r.get("added") and str(start) <= r["added"] <= str(end)]
        now = {r["title"].lower() for r in index.items(agent, "goal")}
        goals = [a.get("text", "") for _, tool, a in acts if tool == "save_note"
                 and str(a.get("file", "")).startswith("goal") and str(a.get("text", "")).lower() in now]
    except Exception as e:
        print("[weekly report] index:", repr(e)[:100])
    removed = [f"{a.get('file', '')}: {a.get('text', '')}" for _, tool, a in acts if tool == "remove_note"]
    saved = []
    if ideas:
        saved.append(f"💡 Ideas: <b>{len(ideas)}</b>" + "".join(f"\n• {esc(x[:80])}" for x in ideas[:4]))
    if goals:
        saved.append(f"🎯 Goals: <b>{len(goals)}</b>" + "".join(f"\n• {esc(x[:80])}" for x in goals[:3]))
    if removed:
        saved.append(f"🗑 Removed: <b>{len(removed)}</b>" + "".join(f"\n• {esc(x[:80])}" for x in removed[:3]))
    if saved:
        out.append(("Saved this week", saved))
    try:                                                  # is Linda getting smarter? (linda/skills/lessons.py)
        from linda.skills import lessons
        from linda.skills import evals
        learn = [esc(x) for x in (lessons.week_line(agent, start, end), evals.week_line(agent)) if x]
        if learn:
            out.append(("🧠 Learning", learn))
    except Exception as e:
        print("[weekly report] lessons:", repr(e)[:100])
    w = practice_stats.week(store, start, end)
    if w["total"]:
        s = practice_stats.streak(store, end)
        out.append(("🎹 Practice", [f"<b>{w['total']} min</b> on {w['days']} days" + (f" · 🔥 {s} days in a row" if s > 1
                                                                                     else "")]
                    + [f"• {esc(k)}: {v} min" for k, v in sorted(w["per_song"].items(), key=lambda x: -x[1])[:4]]))
    return out
