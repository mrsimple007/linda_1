"""Piano / guitar practice numbers from practice_logs: the streak (days in a row), minutes per day and per song.
Used by the practice log reply ("🔥 4 days in a row"), the weekly practice chart and the Sunday report."""
import datetime


def _days(store):
    rows = store.db.execute("SELECT day, minutes, coalesce(nullif(focus, ''), instrument, '') FROM practice_logs "
                            "WHERE minutes > 0").fetchall()
    out = []
    for day, minutes, what in rows:
        try:
            out.append((datetime.date.fromisoformat(str(day)[:10]), int(minutes or 0), str(what or "")))
        except ValueError:
            continue
    return out


def streak(store, today=None):
    """Days in a row with practice, ending today (or yesterday, when today has none yet)."""
    today = today or datetime.date.today()
    days = {d for d, _, _ in _days(store)}
    d = today if today in days else today - datetime.timedelta(days=1)
    n = 0
    while d in days:
        n += 1
        d -= datetime.timedelta(days=1)
    return n


def week(store, start, end):
    """-> {"per_day": {date: minutes}, "per_song": {name: minutes}, "total": minutes, "days": days practiced}."""
    per_day, per_song = {}, {}
    for d, m, what in _days(store):
        if start <= d <= end:
            per_day[d] = per_day.get(d, 0) + m
            key = what.strip() or "practice"
            per_song[key] = per_song.get(key, 0) + m
    return {"per_day": per_day, "per_song": per_song, "total": sum(per_day.values()), "days": len(per_day)}


def chart(per_day, start, end, width=12):
    """Text bars, one line a day: 'Mon ████████ 35'."""
    top = max(per_day.values(), default=0) or 1
    lines, d = [], start
    while d <= end:
        m = per_day.get(d, 0)
        bar = "█" * max(1, round(m * width / top)) if m else "·"
        lines.append(f"{d:%a} {bar} {m or ''}".rstrip())
        d += datetime.timedelta(days=1)
    return lines
