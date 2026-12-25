"""Tool handlers used by voice (news, birthday list) and the /commands."""
import datetime
import pathlib
import re
from linda import tools
from linda.i18n import fmt_date, fmt_today
from linda.memory import reference
from linda.channels.telegram.telegram import esc

# ============================ voice / tool handlers ==============================
def run_news(agent, a, text):
    """Voice: speaks the top headlines. 'send ... telegram': sends the full card with links. Never uses Gemini first."""
    lang = agent.lang if agent.lang in M else "en"
    m = M[lang]
    digest = get_news(agent, 8, lang)
    if not digest:
        return agent.say(m["news_fail"])
    want_tg = bool(a.get("telegram")) or bool(TG_WORDS.search(text))
    a.pop("telegram", None)                       # we send ourselves; stop execute() from also sending the spoken text
    tasks = [r[1] for r in _open_today(agent)[:8]] if PLAN_WORDS.search(text) else None
    if want_tg:
        tg = getattr(agent, "tg", None)
        if not tg:
            return agent.say(m["no_tg"])
        sections = news_sections(digest)
        if tasks:
            sections.append((S[lang]["tasks"], [f"• {esc(x)}" for x in tasks]))
        tg.send_styled(S[lang]["news"], sections, icon="📰")
        return agent.say(m["news_sent"].format(n=len(digest)))
    agent.say(". ".join(d["title"].rstrip(".") for d in digest[:3]) + ".")
    if tasks is not None:
        agent.say(m["plans_say"].format(x=", ".join(tasks)) if tasks else m["plans_none"])


def run_birthday_list(agent, a, text):
    """The FULL list straight from the database (never typed out by the model, so it cannot be cut short)."""
    lang = agent.lang if agent.lang in M else "en"
    m = M[lang]
    rows = sorted(agent.store.upcoming(366), key=lambda b: b.n)
    want_tg = bool(a.pop("telegram", None)) or bool(TG_WORDS.search(text))
    if not rows:
        return agent.say(m["bd_none"])
    nxt = rows[0]
    if not want_tg:
        return agent.say(m["bd_say"].format(n=len(rows), name=nxt.name, date=fmt_date(nxt.date, lang), d=nxt.n))
    tg = getattr(agent, "tg", None)
    if not tg:
        return agent.say(m["no_tg"])
    groups = {}
    for b in rows:
        when = m["today"] if b.n == 0 else m["tomorrow"] if b.n == 1 else m["in"].format(d=b.n)
        rel = f" ({esc(b.relation)})" if getattr(b, "relation", "") else ""
        age = f" · {m['turns'].format(a=b.age)}" if getattr(b, "age", 0) else ""
        groups.setdefault(b.date.strftime("%B %Y"), []).append(
            f"🎂 <b>{esc(b.name)}</b>{rel}\n     {b.date:%b} {b.date.day} · {when}{age}")
    tg.send_styled(f'{m["bd_title"]} ({len(rows)})', list(groups.items()), icon="🎂")
    agent.say(m["bd_sent"].format(n=len(rows)))

# ============================ commands ===========================================
def _due_label(d, today):
    if not d:
        return ""
    d = str(d)
    return ("today" if d == str(today) else "tomorrow" if d == str(today + datetime.timedelta(days=1))
            else f"⚠️ {d}" if d < str(today) else d)


def _welcome(agent, tg):
    t, user = S[_lang(agent)], agent.cfg.get("user_name") or ""
    return tg.send_styled(t["hello"].format(user=user).strip(", "),
                          [(t["can"], [esc(x) for x in t["can_lines"]]), (t["just"], [esc(t["just_line"])])],
                          footer=t["start_footer"], icon="👋", intro=t["welcome"])


def _tasks(agent, tg):
    t, today = S[_lang(agent)], datetime.date.today()
    rows = agent.store.open_tasks()
    if not rows:
        return tg.send_styled("Tasks", icon="✅", intro=t["no_tasks"])
    sections = [(head, [f"• {esc(title)}" + (f" <i>({esc(extra)})</i>" if extra else "") for title, extra in items])
                for head, items in tools.task_groups(agent, today, rows[:40])]
    return tg.send_styled(f"Tasks ({len(rows)})", sections, icon="✅")


def _news(agent, tg):
    t, lang = S[_lang(agent)], _lang(agent)
    tg.typing()
    digest = get_news(agent, 8, lang)
    if not digest:
        return tg.send_styled(t["news"], icon="📰", intro=t["news_fail"])
    return tg.send_styled(t["news"], news_sections(digest), icon="📰")


def _today(agent, tg, limit=15):
    """/today: news + open tasks due today (or overdue/undated, same as the morning card) + today's birthdays.
    Each part fails on its own, so a dead news feed still leaves the tasks and birthdays."""
    lang = _lang(agent)
    t, today = S[lang], datetime.date.today()
    tg.typing()
    sections = []
    try:
        digest = get_news(agent, 6, lang)
    except Exception as e:
        print("[today news]", repr(e)[:100])
        digest = []
    sections += news_sections(digest) if digest else [(t["news"], [esc(t["news_fail"])])]
    try:
        rows = _open_today(agent)
        tt = tools.task_times(agent.cfg)
        lines = []
        for r in rows[:limit]:
            when = " ".join(x for x in (_due_label(r[2], today), tt.get(tools._norm(r[1]), "")) if x)
            lines.append(f"• {esc(r[1])}" + (f" <i>({esc(when)})</i>" if when else ""))
        if len(rows) > limit:
            lines.append(f"<i>{esc(t['more'].format(n=len(rows) - limit))}</i>")
        sections.append((f"{t['today_tasks']} ({len(rows)})" if rows else t["today_tasks"],
                         lines or [esc(t["no_today_tasks"])]))
    except Exception as e:
        print("[today tasks]", repr(e)[:100])
    try:
        bdays = [b for b in agent.store.upcoming(366) if b.n == 0]
        lines = []
        for b in bdays:
            rel = f" ({esc(b.relation)})" if getattr(b, "relation", "") else ""
            age = f" · {esc(M[lang]['turns'].format(a=b.age))}" if getattr(b, "age", 0) else ""
            lines.append(f"🎂 <b>{esc(b.name)}</b>{rel}{age}")
        sections.append((t["bday"], lines or [esc(t["no_bday"])]))
    except Exception as e:
        print("[today birthdays]", repr(e)[:100])
    return tg.send_styled(f"{t['today']} · {fmt_today(today, lang)}", sections, icon="📅")


def _pieces(text, n=3500):
    out, cur = [], ""
    for line in text.splitlines(keepends=True):
        if cur and len(cur) + len(line) > n:
            out.append(cur)
            cur = ""
        while len(line) > n:                          # one huge line
            out.append(line[:n])
            line = line[n:]
        cur += line
    return out + ([cur] if cur else [])


def _open_ideas(agent, project):
    """Open product ideas of one project, from the index."""
    from linda.memory import index
    return [r["title"] for r in index.items(agent, "project_idea", active=True, project=project)]


def _project_files(agent):
    folder = pathlib.Path(agent.cfg.get("data_dir", "data")).expanduser() / "projects"
    hidden = {"readme", "general"} | {h.lower() for h in (agent.cfg.get("projects") or {}).get("hidden", [])}
    return [p for p in sorted(folder.glob("*.md")) if p.stem.lower() not in hidden] if folder.is_dir() else []


def _ideas_list(agent, tg):
    """/ideas: your ideas (active ones in ideas.md) and the open ideas of each product."""
    from linda.skills import proactive
    sections = []
    own = proactive._entries(agent, "ideas")
    if own:
        sections.append(("💡 Your ideas", [f"• {esc(t)} <i>({esc(st or 'open')})</i>" for t, _, st in own[:20]]))
    for p in _project_files(agent):
        ideas = _open_ideas(agent, p.stem)
        if ideas:
            sections.append((f"🚀 {p.stem} ({len(ideas)} open)", [f"• {esc(x[:120])}" for x in ideas[:8]]
                             + ([f"<i>…and {len(ideas) - 8} more</i>"] if len(ideas) > 8 else [])))
    return tg.send_styled("Ideas", sections, icon="💡", intro="" if sections else "No ideas saved yet.",
                          footer="Send a new one in the Ideas topic, or: /idea …")


def _goals_list(agent, tg):
    """/goals: the active goals of goals.md: the big ones (with a status) and the checklist ones."""
    from linda.memory import index
    rows = index.items(agent, "goal", active=True)
    big = [f"• {esc(r['title'])} <i>({esc(r['status'])}" + (f", priority {r['priority']}" if r["priority"] else "")
           + ")</i>" for r in rows if r["status"] != "open"]
    small = [f"• {esc(r['title'])}" for r in rows if r["status"] == "open"]
    sections = ([("🎯 Goals", big)] if big else []) + ([("Smaller goals", small)] if small else [])
    return tg.send_styled("Goals", sections, icon="🎯", intro="" if sections else "No goals saved yet.",
                          footer="Add one with /goal …")


def _projects_list(agent, tg):
    """/projects: every project, its open tasks, open ideas and last progress (from the index)."""
    import re as _re
    from linda.memory import index
    open_tasks = agent.store.open_tasks()
    lines = []
    for p in _project_files(agent):
        progress = index.items(agent, "progress", project=p.stem)
        last = max((r["added"] for r in progress if r["added"]), default="")
        ideas = _open_ideas(agent, p.stem)
        key = lambda x: _re.sub(r"[^a-z]|bot$", "", _re.sub(r"[^a-z]", "", str(x).lower()))   # "simple quizzer bot"
        tasks = sum(1 for r in open_tasks if r[4] and key(r[4]) and key(r[4]) == key(p.stem))
        parts = [f"{tasks} open task{'s' * (tasks != 1)}" if tasks else "",
                 f"{len(ideas)} open idea{'s' * (len(ideas) != 1)}" if ideas else "",
                 f"last progress {last}" if last else ""]
        lines.append(f"• <b>{esc(p.stem)}</b>" + (": " + ", ".join(x for x in parts if x) if any(parts) else ""))
    return tg.send_styled("Projects", [("", lines)] if lines else [], icon="🚀",
                          intro="" if lines else "No projects yet.", footer="Add one in the Projects topic: "
                                                                            "\"add LingoMatch to projects\"")


def _payments(agent, tg, rest):
    """/payments [month]: the bots' payments of the month into my_finance; /payments undo takes it back."""
    import calendar
    from linda.business import bot_payments as B
    from linda.channels.telegram.telegram import Html, topic
    with topic(tg, "finance"):
        if getattr(agent, "finance", None) is None:
            return tg.send_styled("Bot payments", icon="💰", intro="Finance is not set up.")
        if rest.strip().lower() == "undo":
            return tg.send_styled("Bot payments", icon="↩️", intro=B.undo(agent))
        dry = bool(re.match(r"\s*(check|show|look|tekshir|проверь)\b", rest, re.I))   # /payments check: read only
        if dry:
            rest = re.sub(r"^\s*\S+\s*", "", rest)
        ym = B.month_of(rest)
        if ym is None:
            return tg.send_styled("Bot payments", icon="💰", intro="Which month? /payments, /payments november, "
                                                                  "/payments last month")
        sums = B.totals(agent, *ym)
        changes = {c["name"]: c for c in B.update_sheet(agent, *ym, sums, dry=dry)}
        lines = []
        for name, n, uzs in sums:
            c = changes.get(B.row_name(name))
            what = (("would add a new row" if dry else "added a new row") if c and c["new"] else
                    f"row {c['row']}: {B.fmt(c['before'])} → {B.fmt(uzs)}" if c else "already right in the sheet")
            lines.append(f"• <b>{esc(name)}</b>: {n} payments · {B.fmt(uzs)} UZS <i>({what})</i>")
        if len(sums) > 1:                                 # all bots together
            lines.append(f"\n<b>All bots: {sum(n for _, n, _ in sums)} payments · "
                         f"{B.fmt(sum(u for _, _, u in sums))} UZS</b>")
        title = f"Bot payments · {calendar.month_name[ym[1]]} {ym[0]}"
        if dry:
            intro = ("Check only: nothing was written. The sheet differs:" if changes else
                     "Check only: the sheet already matches the bots.")
            foot = f"/payments {calendar.month_name[ym[1]].lower()} writes it" if changes else ""
        else:
            intro = "Updated in <b>my_finance</b>." if changes else "Nothing to change in my_finance."
            foot = "/payments undo puts the old numbers back" if changes else ""
        return tg.send_styled(title, [("", lines)], icon="🔍" if dry else "💰", intro=Html(intro), footer=foot)


def _inbox(agent, tg, rest):
    """/inbox: read new application emails now; /inbox undo: take back the last change made from an email."""
    import threading
    from linda.skills import inbox
    from linda.channels.telegram.telegram import only, restore, snapshot, topic
    if rest.strip().lower() == "undo":
        with topic(tg, "phd"):
            return tg.send_styled("From your email", icon="↩️", intro=inbox.undo(agent))
    if not inbox.configured():
        with only("private"):
            return tg.send_styled("Inbox", icon="📬", intro="Not set up yet. Add GMAIL_ADDRESS and GMAIL_APP_PASSWORD "
                                  "to Linda's .env (Google Account → Security → 2-Step Verification → App passwords), "
                                  "then restart me.")
    where = snapshot()

    def run():
        with restore(where):
            try:
                n = inbox.check(agent, tg)
            except Exception as e:
                print("[inbox]", repr(e)[:200])
                from linda import health
                health.record(agent, "inbox", e)
                with only("private"):
                    tg.send_styled("Inbox", icon="📬", intro=f"I couldn't read the mailbox: {str(e)[:150]}")
                return
            if not n:
                with only("private"):
                    tg.send_styled("Inbox", icon="📬", intro="No new replies about your applications.")
    threading.Thread(target=run, daemon=True).start()


def _notes_command(agent, tg, rest):
    """/notes: every quick note in full + the reference files. /notes <name>: that file in full."""
    if rest:
        p = reference.find(agent, rest)
        if p is None:
            have = reference.names(agent) or "none yet"
            return tg.send_styled("Notes", icon="📚", intro=f"No saved note matches '{rest}'. Saved: {have}")
        body = p.read_text(encoding="utf-8", errors="ignore").strip()
        head = f"<b>📚 {esc(reference.rel(agent, p))}</b>\n\n"
        for i, chunk in enumerate(_pieces(body)):
            tg.send_html((head if i == 0 else "") + esc(chunk))
        return
    try:
        notes = [str(n) for n in (agent.store.notes(200) or [])]
    except Exception as e:
        print("[notes]", repr(e)[:100])
        notes = []
    sections = []
    for i in range(0, len(notes), 12):
        sections.append((f"Quick notes ({len(notes)}) · saved in linda.db" if i == 0 else "",
                         [f"• {esc(n)}" for n in notes[i:i + 12]]))
    files = reference.listing(agent)
    if files:
        sections.append(("Reference files (/notes <name> shows one in full)",
                         [f"📚 <code>{esc(r)}</code> · {n} characters" for r, n in files]))
    if not sections:
        return tg.send_styled("Notes", icon="🧠", intro="Nothing saved yet.")
    return tg.send_styled("What I remember", sections, icon="🧠")


DIRECT = {"idea": "idea", "goal": "goal", "profile": "profile", "task": "task", "journal": "journal", "note": "note"}


CMD_TOPIC = {"norway": "phd", "phd": "phd", "germany": "phd", "letter": "phd", "applied": "phd", "deadlines": "phd", "result": "phd", "prep": "phd", "email": "phd", "docs": "phd", "tasks": "tasks", "week": "tasks", "weekly": "tasks", "done": "tasks", "plan": "tasks",
             "plans": "tasks", "task": "tasks", "reminders": "tasks", "today": "tasks",
             "birthdays": "tasks", "review": "general", "goal": "goals", "goals": "goals", "idea": "ideas", "ideas": "ideas",
             "projects": "projects", "note": "notes",
             "notes": "notes", "memory": "notes", "journal": "notes", "profile": "notes", "summary": "finance",
             "stats": "projects", "payments": "finance", "business": "finance", "spending": "finance", "client": "clients", "clients": "clients", "client_undo": "clients",
             "followups": "clients", "chess": "chess", "puzzle": "chess", "songs": "music"}


def _command(agent, tg, cmd, rest):
    from linda.channels.telegram.telegram import topic
    if cmd in ("topics", "topics_setup"):                    # the menu can't hold "/topics setup", so both work
        return _topics(tg, "setup" if cmd == "topics_setup" else rest)
    with topic(tg, CMD_TOPIC.get(cmd)):
        return _command_in_topic(agent, tg, cmd, rest)


def _topics(tg, rest=""):
    """/topics: which topics Linda knows and where each kind of message goes. /topics setup: create the missing ones."""
    from linda.channels.telegram.telegram import TOPICS, esc
    g = getattr(tg, "group_id", None)
    if not g:
        return tg.send_styled("Topics", icon="🧵", intro="No group yet. Make me an admin of your group (so I can read "
                              "it and create topics), then write anything there.")
    made, problems = tg.create_topics() if rest.strip().lower() in ("setup", "create") else ([], [])
    lines = [f"• {esc(name)}: " + ("✅" if tg.topic_id(k) else "<i>missing</i>") for k, (name, _) in TOPICS.items()]
    sections = [("Where messages go", lines)]
    if made:
        sections.append(("Created now", [f"• {esc(n)}" for n in made]))
    if problems:
        sections.append(("Could not create", [f"• {esc(p)}" for p in problems]))
    missing = [name for k, (name, _) in TOPICS.items() if not tg.topic_id(k)]
    foot = ("Missing ones: write /topics setup and I create them (I need the admin right to manage topics), or write "
            "one message in a topic you made yourself. " if missing else "") + \
        "Anything that fits no topic goes to Notes, and I answer where you wrote."
    return tg.send_styled("Topics", sections, icon="🧵", footer=foot)


def _command_in_topic(agent, tg, cmd, rest):
    t = S[_lang(agent)]
    if cmd in ("start", "help"):
        return _welcome(agent, tg)
    if cmd == "today":
        return _today(agent, tg)
    if cmd == "stats":
        from linda.business import bot_stats, clients
        q = rest or "new users and active users today, yesterday and this month"
        return clients._run(agent, tg, bot_stats.bot_stats, {"question": q}, q)
    if cmd in ("client", "clients", "client_undo"):
        from linda.business import clients
        return clients.telegram_command(agent, tg, cmd, rest)
    if cmd in ("reminders", "followups", "review"):
        from linda.skills import proactive
        if cmd == "reminders":
            return proactive.send_reminders(agent, tg, quiet=False)
        if cmd == "followups":
            return proactive.send_followups(agent, tg, quiet=False)
        return proactive.send_weekly_review(agent, tg)
    if cmd in ("norway", "phd", "germany", "letter", "applied", "deadlines", "result", "prep", "email"):
        from linda.skills import phd
        return phd.telegram_command(agent, tg, rest, cmd)
    if cmd in ("chess", "puzzle"):
        from linda.skills import chess_coach
        return chess_coach.telegram_command(agent, tg, cmd, rest)
    if cmd == "songs":
        from linda.skills import songs
        return songs.send_card(agent, tg)
    if cmd == "news":
        return _news(agent, tg)
    if cmd == "friend":
        from linda.skills import friend
        return friend.command(agent, tg, rest)
    if cmd == "check":
        from linda.skills import selfcheck
        return selfcheck.command(agent, tg, rest)
    if cmd == "about":
        from linda.skills import about
        return about.command(agent, tg, rest)
    if cmd == "eval":
        from linda.skills import evals
        return evals.command(agent, tg, rest)
    if cmd == "lessons":
        from linda.skills import lessons
        return lessons.command(agent, tg, rest)
    if cmd == "tasks":
        return _tasks(agent, tg)
    if cmd in ("week", "weekly"):                         # the weekly plan: each goal and how far
        from linda.skills import weekly_goals
        return weekly_goals.send_card(agent, tg)
    if cmd == "birthdays":
        with muted(agent):
            return run_birthday_list(agent, {"telegram": True}, "send")
    if cmd in ("plan", "plans"):
        items = parse_plans(rest)
        return _plans_reply(agent, tg, items) if items else \
            tg.send_styled(t["hint_title"], icon="🗓", intro=t["usage"].format(ex="/plans gym; read 20 pages"))
    if cmd in ("notes", "memory"):
        return _notes_command(agent, tg, rest)
    if cmd == "done":
        return _done_command(agent, tg, rest) if rest else \
            tg.send_styled(t["hint_title"], icon="💬", intro="Write it after the command, like: /done exam")
    if cmd in ("ideas", "idea") and not rest:
        return _ideas_list(agent, tg)
    if cmd in ("goals", "goal") and not rest:
        return _goals_list(agent, tg)
    if cmd == "projects":
        return _projects_list(agent, tg)
    if cmd == "docs":
        from linda.skills.applications import documents
        if rest.lower().startswith("remove "):
            k = rest.split(None, 1)[1].strip().lower().replace(" ", "_")
            n = documents.remove(agent.cfg, k)
            return tg.send_styled("Documents", icon="📎", intro=f"Removed {n} file(s) of kind {esc(k)}.")
        lines = [esc(x) for x in documents.summary(agent.cfg)]
        return tg.send_styled("Documents", [("Stored", lines)] if lines else [], icon="📎",
                              intro="" if lines else "No documents yet. Send your CV, diplomas and transcripts to me "
                                                     "as files, with a caption like \"my CV\" or \"master transcript\".",
                              footer="Remove one: /docs remove cv")
    if cmd in ("admin", "commands"):
        from linda.channels.telegram.common import APPLY_GUIDE, GROUPS
        from linda.channels.telegram.telegram import only
        sections = [(head, [f"<code>/{esc(c)}</code> · {esc(d)}" for c, d in items]) for head, items in GROUPS]
        sections.append(("🧭 How to apply, start to finish", APPLY_GUIDE))
        with only("private"):
            return tg.send_styled("All commands", sections, icon="🧭",
                                  footer="Plain words work too: \"norway 3 applied\", \"+50000 salary\", a voice note…")
    if cmd == "payments":
        return _payments(agent, tg, rest)
    if cmd == "spending":                                  # /spending [month]: top categories vs the usual
        import calendar
        from linda.business import bot_payments, spending
        from linda.channels.telegram.telegram import topic
        with topic(tg, "finance"):
            if getattr(agent, "finance", None) is None:
                return tg.send_styled("Spending", icon="💸", intro="Finance is not set up.")
            ym = bot_payments.month_of(rest) or bot_payments.month_of("")
            es = agent.finance._adapter("my_finance").read_all()
            rows = spending.overview(es, *ym)
            lines = [f"• {esc(d)}: <b>{bot_payments.fmt(a)}</b>" + (f" <i>(usually {bot_payments.fmt(u)}"
                     + (f", {round(a / u, 1)}×" if u and a > 1.2 * u else "") + ")</i>" if u else " <i>(new)</i>")
                     for d, a, u in rows]
            total = sum(a for _, a, _ in rows)
            return tg.send_styled(f"Spending · {calendar.month_name[ym[1]]} {ym[0]}", [("Biggest", lines)],
                                  icon="💸", intro=f"Top {len(rows)} categories: {bot_payments.fmt(total)} UZS")
    if cmd == "business":                                  # /business [month]: revenue, costs, profit
        from linda.business import bot_payments, business_report
        from linda.channels.telegram.telegram import topic
        with topic(tg, "finance"):
            if getattr(agent, "finance", None) is None:
                return tg.send_styled("Business", icon="📊", intro="Finance is not set up.")
            ym = bot_payments.month_of(rest)
            if ym is None:
                return tg.send_styled("Business", icon="📊", intro="Which month? /business, /business november")
            title, sections, foot = business_report.card(agent, *ym)
            return tg.send_styled(title, sections, icon="📊", footer=foot)
    if cmd == "inbox":
        return _inbox(agent, tg, rest)
    if cmd == "status":
        from linda import health
        from linda.channels.telegram.telegram import only
        title, sections = health.status_sections(agent)
        with only("private"):
            return tg.send_styled(title, sections, icon="🩺")
    if cmd in DIRECT:
        if not rest:
            return tg.send_styled(t["hint_title"], icon="💬", intro=t["usage"].format(ex=f"/{cmd} …"))
        item = {"type": DIRECT[cmd], "text": rest[:400], "due": "", "time": "", "project": ""}
        if item["type"] == "task":
            item["due"] = str(datetime.date.today()) if re.search(r"\btoday\b", rest, re.I) else ""
        return _save_items(agent, tg, [item], rest)
    return tg.send_styled(t["hint_title"], icon="💬", intro=t["unknown"])


# names from the sibling modules (imported last, so mutual use works)
from linda.channels.telegram.common import M, PLAN_WORDS, S, TG_WORDS, _lang  # noqa: E402
from linda.channels.telegram.news import _open_today, get_news, muted, news_sections  # noqa: E402
from linda.channels.telegram.filing import _done_command, _plans_reply, _save_items, parse_plans  # noqa: E402
