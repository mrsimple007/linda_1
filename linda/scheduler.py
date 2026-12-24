"""Time-based triggers (morning briefing, practice reminder, evening check-in, birthdays, Telegram morning message).
Each job runs at most once per day; if Linda starts late it still runs inside the job's grace window."""
import datetime, time

JOB_ACTIONS = {"morning": "morning_briefing", "practice": "practice_reminder",
               "evening": "evening_checkin", "birthdays": "birthdays",
               "telegram_morning": "telegram_morning", "reminders": "reminders",
               "client_followups": "client_followups", "weekly_review": "weekly_review",
               "chess_coach": "chess_coach", "backup": "backup", "nudge": "nudge",
               "find_norway": "find_norway", "find_germany": "find_germany", "payments": "payments",
               "whats_new": "whats_new", "practice_week": "practice_week",
               "business_report": "business_report", "spending": "spending", "lessons": "lessons", "eval": "eval", "about": "about", "selfcheck": "selfcheck", "friend": "friend"}
RETRY = ("telegram_morning", "backup")   # + PROACTIVE: failures are retried on the next pass (30 s)
PROACTIVE = {"reminders": "send_reminders", "client_followups": "send_followups", "weekly_review": "send_weekly_review",
             "nudge": "send_nudge", "practice_week": "send_practice_week"}
DAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
MAX_TRIES = 5          # telegram_morning: attempts per day (e.g. no internet right after the Mac wakes up)


def due_jobs(jobs, store, now):
    for j in jobs:
        if j.get("enabled", True) is False:
            continue
        if j.get("days") and DAYS[now.weekday()] not in j["days"]:
            continue
        h, m = map(int, j["at"].split(":"))
        sched = now.replace(hour=h, minute=m, second=0, microsecond=0)
        if now < sched or now - sched > datetime.timedelta(hours=j.get("grace_h", 3)):
            continue
        if store.get(f"job:{j['id']}") == str(now.date()):
            continue
        yield j


JOB_TOPIC = {"spending": "finance", "business_report": "finance", "practice_week": "music", "payments": "finance", "reminders": "tasks", "nudge": "reminders", "birthdays": "tasks", "evening_checkin": "tasks",
             "weekly_review": "general", "practice_reminder": "music", "client_followups": "clients",
             "chess_coach": "chess"}            # the rest (morning message, news, backup alerts) goes to General


def _run(agent, name):
    """True = done (or nothing to retry), False = failed and worth retrying. Sends go to the job's group topic."""
    from linda.channels.telegram.telegram import topic
    with topic(getattr(agent, "tg", None), JOB_TOPIC.get(name)):
        return _run_job(agent, name)


def _run_job(agent, name):
    if name == "telegram_morning":
        from linda.channels.telegram import briefing
        tg = getattr(agent, "tg", None)
        if tg is None:
            print("[scheduler] telegram_morning: Telegram is not configured")
            return True
        return briefing.send_morning(agent, tg) is not False
    if name in ("practice_reminder", "friend", "evening_checkin") and getattr(agent, "is_bot", False):
        from linda.skills import evening                   # one evening message instead of three
        if evening.enabled(agent):
            if name != "evening_checkin":
                return True                                # folded into the evening message
            tg = getattr(agent, "tg", None)
            return evening.send(agent, tg) if tg is not None else True
    if name == "friend":                                   # evening: one friend message, at most
        from linda.skills import friend
        return friend.job(agent)
    if name == "selfcheck":                                # night: is what was saved right?
        from linda.skills import selfcheck
        return selfcheck.job(agent)
    if name == "about":                                    # Sundays: the owner's About me page, rebuilt
        from linda.skills import about
        return about.job(agent)
    if name == "eval":                                     # Sundays: the test set, quietly (score in the weekly report)
        from linda.skills import evals
        return evals.job(agent)
    if name == "lessons":                                  # night: learn from the day's corrections and successes
        from linda.skills import lessons
        return lessons.job(agent)
    if name == "spending":                                 # evening: spending well above the usual
        from linda.business import spending
        return spending.job(agent)
    if name == "business_report":                          # the 1st: the bots as a business, last month
        from linda.business import business_report
        return business_report.job(agent)
    if name == "whats_new":                                # the week's changes into linda-whats-new.md, Sundays
        from linda.skills import whats_new
        return whats_new.job(agent)
    if name == "payments":                                 # the bots' payments into my_finance, nightly
        from linda.business import bot_payments
        return bot_payments.job(agent)
    if name in ("find_norway", "find_germany"):           # weekly /norway find and /germany find
        from linda.skills import phd
        tg = getattr(agent, "tg", None)
        if tg is None:
            return True
        phd.telegram_command(agent, tg, "find", name.split("_")[1])   # runs in the background, posts the results
        return True
    if name == "backup":                                   # linda/backup.py: db + data folder, rotated
        from linda import backup
        return backup.job(agent)
    if name == "chess_coach":                              # sync new games quietly, send one due puzzle
        from linda.skills import chess_coach
        return chess_coach.daily(agent) is not False
    if name in PROACTIVE:                                  # Linda writes first (linda/skills/proactive.py)
        from linda.skills import proactive
        return getattr(proactive, PROACTIVE[name])(agent) is not False
    job = getattr(agent, "job_" + name)
    tg = getattr(agent, "tg", None)
    if getattr(agent, "is_bot", False) and tg is not None:
        # the bot has no voice: collect what the job would say and send it as one Telegram message. Without this the
        # evening check-in was silent but still took your next message (within 15 min) as the review.
        from linda.channels.telegram.news import muted
        with muted(agent) as m:
            job()
        text = "\n".join(x for x in m.lines if str(x).strip())
        if text:
            tg.send_pretty(text, {"practice_reminder": "plan", "morning_briefing": "morning"}.get(name))
        elif name == "evening_checkin":
            agent.pending_review = 0
        return True
    job()
    return True


def run_due(cfg, store, agent, now, tries):
    for j in list(due_jobs(cfg.get("schedule", []), store, now)):
        key = f"job:{j['id']}"
        store.set(key, str(now.date()))
        name = j.get("action") or JOB_ACTIONS.get(j["id"], j["id"])
        try:
            ok = _run(agent, name)
        except Exception as e:
            print(f"[scheduler] {j['id']}: {e!r}")
            from linda import health
            health.record(agent, f"job {j['id']}", e)
            ok = name not in (*RETRY, *PROACTIVE)   # Telegram jobs and backups are retried; the others never loop
        if not ok and name in (*RETRY, *PROACTIVE):
            tk = f"{j['id']}:{now.date()}"
            tries[tk] = tries.get(tk, 0) + 1
            if tries[tk] < MAX_TRIES:
                store.set(key, "")                   # not marked done: the next pass (30 s) tries again
                print(f"[scheduler] {j['id']} failed, retry {tries[tk]}/{MAX_TRIES - 1}")
            elif name == "backup":                   # gave up for today: tell the user
                from linda import backup
                backup.alert(agent)
    if now.hour * 60 + now.minute >= 9 * 60 + 30:   # the night's messages, if the 09:00 reminders didn't bring them
        try:
            from linda.skills import outbox
            if outbox.pending(agent) and getattr(agent, "tg", None) is not None:
                outbox.flush(agent, agent.tg, now)
        except Exception as e:
            print("[scheduler] outbox:", repr(e)[:100])


def run_loop(cfg, store, agent):
    """Runs the daily jobs. Only one process may do it (the bot and server.py both call this): a file lock."""
    import fcntl
    import pathlib
    lock = pathlib.Path(__file__).resolve().parents[1] / "logs" / ".scheduler.lock"
    lock.parent.mkdir(exist_ok=True)
    fh = lock.open("w")
    try:
        fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        print("[scheduler] another Linda process runs the scheduler: not starting a second one")
        return
    run_loop.lock = fh                                       # keep it open (and locked) while the process lives
    print("[scheduler] running")
    tries = {}
    while True:
        now = datetime.datetime.now()
        run_due(cfg, store, agent, now, tries)
        try:
            from linda.skills import proactive                   # check-ins at random moments of the day
            if proactive.nudge_due(cfg, store, now):
                with _topic(agent, "reminders"):
                    proactive.send_nudge(agent)
        except Exception as e:
            print("[scheduler] check-in:", repr(e)[:150])
        try:
            from linda.channels.telegram import understand          # messages the busy AI could not read yet
            if getattr(agent, "tg", None) is not None:
                understand.retry(agent, agent.tg)
        except Exception as e:
            print("[scheduler] understand retry:", repr(e)[:150])
        try:
            from linda.skills import inbox                         # application replies in your mailbox, hourly
            if getattr(agent, "tg", None) is not None and inbox.due(store):
                inbox.check(agent, agent.tg)
        except Exception as e:
            print("[scheduler] inbox:", repr(e)[:150])
            from linda import health
            health.record(agent, "inbox", e)
        time.sleep(30)


def _topic(agent, name):
    from linda.channels.telegram.telegram import topic
    return topic(getattr(agent, "tg", None), name)


def calendar_watch(cfg, agent, cal):
    """Warns you `remind_minutes` before each event."""
    from linda import system
    from linda.i18n import t
    mins, lang, seen = cfg["calendar"]["remind_minutes"], cfg["default_language"], set()
    while True:
        try:
            now = datetime.datetime.now()
            for e in cal.events(now, now + datetime.timedelta(minutes=mins + 1)):
                left = (e.start - now).total_seconds() / 60
                key = (e.id, e.start.isoformat())
                if not e.all_day and 0 < left <= mins and key not in seen:
                    seen.add(key)
                    line = t("cal_soon", lang, n=max(1, round(left)), title=e.title)
                    system.notify(cfg["name"], line)
                    agent.say(line, lang)
        except Exception as e:
            print("[calendar watcher]", e)
        time.sleep(30)