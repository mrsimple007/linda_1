"""One evening message instead of three: the practice reminder, the friend message and the evening check-in, sent
together at the evening check-in's time (config.yaml `schedule`: evening). The 18:30 practice reminder and the 20:00
friend job then stay silent (scheduler.py). proactive.merge_evening: false brings the three back."""
import datetime

WORDING_LLM = None                     # tests set a fake; None = the free models through the gateway


def enabled(agent) -> bool:
    return ((agent.cfg.get("proactive") or {}).get("merge_evening", True)) is not False


def _collect(agent, job_name):
    """What a voice job would say, as text (the bot has no voice)."""
    from linda.channels.telegram.news import muted
    with muted(agent) as m:
        getattr(agent, "job_" + job_name)()
    return "\n".join(str(x) for x in m.lines if str(x).strip())


def send(agent, tg, today=None) -> bool:
    """The evening message. The check-in part keeps working as before: the next reply is taken as the day's review."""
    from linda.channels.telegram.telegram import esc
    from linda.skills import friend
    today = today or datetime.date.today()
    parts, rows = [], []
    try:
        practice = _collect(agent, "practice_reminder")
    except Exception as e:
        print("[evening] practice:", repr(e)[:100])
        practice = ""
    if practice:
        parts.append(esc(practice))
    part = None
    try:
        part = friend.prepare(agent, today, llm=WORDING_LLM)
    except Exception as e:
        print("[evening] friend:", repr(e)[:100])
    if part:
        parts.append(part["text"])
        rows = part["rows"]
    checkin = _collect(agent, "evening_checkin")
    if checkin:
        parts.append(esc(checkin))
    if not parts:
        agent.pending_review = 0
        print("[evening] nothing to say tonight")
        return True
    mid = tg.send_buttons("🌙 " + "\n\n".join(parts), rows)
    names = [n for n, x in (("practice", practice), ("friend", part), ("check-in", checkin)) if x]
    print(f"[evening] one message ({', '.join(names)}): " + ("sent" if mid else "NOT sent"))
    if mid and part:
        friend.mark_sent(agent, today, part["pick"])
    return bool(mid)
