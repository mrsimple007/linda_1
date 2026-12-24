"""Linda writes first: deadline reminders, agency client follow-ups and the Sunday weekly review (Telegram).

Run by the scheduler (config.yaml `schedule`: reminders, client_followups, weekly_review) or by hand with
/reminders, /followups, /review. Every number and date here is computed in code; no LLM is involved.
Settings (config.yaml `proactive`, all optional):
  remind_within_days: 7         list every task due within this many days (today included)
  overdue_days: 3               keep reminding about an overdue task for this many days
  phd_days: 10                  PhD positions (sheet rows without a status) whose deadline is this close
  checkins: [1, 1]              check-ins a day (random count in this range, at random moments; [0, 0] = off)
  checkin_hours: [9, 22]        the part of the day they may come in
  client_idle_days: 7           a client with no progress for this long is listed in the follow-ups
  review_finance: false         add money in / out to the weekly review (finance is PIN-protected in chat)"""
import datetime, html, pathlib, re, sqlite3, time

DEFAULTS = {"remind_within_days": 7, "overdue_days": 3, "phd_days": 10, "checkins": [1, 1], "checkin_hours": [9, 22], "client_idle_days": 7, "review_finance": False}
WEEK_KEY = "weekly_plans_until"        # store key: until when a reply counts as next week's plans
WEEK_HINT = ("The user is answering the weekly review question 'what matters most next week'. Each plan they list "
             "is a NEW task (task_add, one call per plan; due only if they name a day). Never re-add an open task.")


def _cfg(agent):
    return {**DEFAULTS, **(agent.cfg.get("proactive") or {})}


def _esc(s):
    return html.escape(str(s), quote=False)


def _db(agent):
    p = pathlib.Path(agent.cfg["db_path"]).expanduser()
    return sqlite3.connect(p, timeout=10)


def _when(n):
    if n == 0:
        return "today"
    if n == 1:
        return "tomorrow"
    if n < 0:
        return f"overdue by {-n} day" + ("s" if n < -1 else "")
    return f"in {n} days"


# ---------------------------------------------------------------- 1. reminders
def reminders(agent, today=None, phd_rows=None):
    """-> (title, sections) or None, written as things to do: overdue tasks, tasks due soon, PhD deadlines within
    phd_days, today's / tomorrow's birthdays, and one goal and one idea to move forward (a different one each day)."""
    from linda.tools.tasks import split_deadline
    c, today = _cfg(agent), today or datetime.date.today()
    within, overdue = int(c["remind_within_days"]), int(c["overdue_days"])
    soon, late = [], []
    for r in agent.store.open_tasks():
        title, dl, has_time = split_deadline(r[1], agent.cfg)
        try:
            due = dl.date() if dl else (datetime.date.fromisoformat(str(r[2])[:10]) if r[2] else None)
        except ValueError:
            due = None
        if not due:
            continue
        n = (due - today).days
        at = f", until {dl:%H:%M}" if has_time else ""
        if 0 <= n <= within:
            soon.append((n, f"• Do: <b>{_esc(title)}</b> <i>({_when(n)}, {due:%a %d.%m}{at})</i>"))
        elif -overdue <= n < 0:
            late.append((n, f"• Finish: <b>{_esc(title)}</b> <i>({-n} day{'s' * (n != -1)} late, was due "
                            f"{due:%a %d.%m})</i>"))
    sections = []
    if late:
        sections.append(("⚠️ You are late with", [l for _, l in sorted(late)]))
    if soon:
        sections.append(("⏰ You need to do", [l for _, l in sorted(soon)]))
    phd = _phd_lines(agent, today, int(c.get("phd_days", 10)), phd_rows)
    if phd:
        sections.append(("🎓 Apply before the deadline", phd))
    try:
        bdays = [b for b in agent.store.upcoming(1) if b.n in (0, 1)]
    except Exception as e:
        print("[proactive birthdays]", repr(e)[:100])
        bdays = []
    if bdays:
        lines = [f"🎂 Congratulate <b>{_esc(b.name)}</b>" + (f" ({_esc(b.relation)})" if getattr(b, "relation", "") else "")
                 + f" {'today' if b.n == 0 else 'tomorrow'}" for b in bdays]
        lines.append("<i>Write «greeting for NAME» and I'll draft one.</i>")
        sections.append(("Birthdays", lines))
    if not sections:
        return None                                    # nothing due: no daily message just for a goal or an idea
    nudge = []
    g = _pick(_headings(agent, "goals"), today)
    if g:
        nudge.append(f"🎯 Take one step on your goal: <b>{_esc(g)}</b>")
    i = _pick(_headings(agent, "ideas"), today)
    if i:
        nudge.append(f"💡 Spend 10 minutes on the idea: <b>{_esc(i)}</b>")
    if nudge:
        sections.append(("Also today", nudge))
    return "You need to do this", sections


ACTIVE = re.compile(r"status:\**\s*(in_progress|ongoing|exploring|planned|not_started)", re.I)


def memory_file(agent, which):
    """data/<which>.md, the file Linda writes (notes/root_<which>.md is only its search copy, refreshed after
    each write, so a hand edit to the main file would not show there)."""
    d = pathlib.Path(agent.cfg.get("data_dir", "data")).expanduser()
    main = d / f"{which}.md"
    return main if main.exists() else d / "notes" / f"root_{which}.md"


def _headings(agent, which):
    """Titles of the active entries of ideas.md / goals.md (from the index)."""
    return [t for t, _, _ in _entries(agent, which)]


def _pick(items, today):
    return items[today.toordinal() % len(items)] if items else None


def _phd_lines(agent, today, days, rows=None):
    """Open PhD positions (no status yet) whose deadline is within `days`."""
    try:
        from linda.skills import phd
        if rows is None and not (agent.cfg.get("phd") or {}).get("spreadsheet_id"):
            return []
        items = [x for x in phd.deadlines(agent.cfg, n=50, today=today, rows=rows) if (x["date"] - today).days <= days]
    except Exception as e:
        print("[proactive phd]", repr(e)[:120])
        return []
    return [f"• Apply: <b>{_esc(x['title'][:80])}</b> | {_esc(x['uni'])} <i>({phd.when(x['date'], today)}, "
            f"{x['date']:%d %b})</i> " + (f'<a href="{_esc(x["link"])}">link</a>' if x["link"] else "")
            + f" <i>{x.get('label') or 'row ' + str(x['row'])}</i>" for x in items]


# ---------------------------------------------------------------- 2. client follow-ups
def followups(agent, now=None):
    """-> (title, sections) or None: agency clients with steps left and no progress for client_idle_days."""
    now = now or time.time()
    idle_days = int(_cfg(agent)["client_idle_days"])
    con = _db(agent)
    try:
        try:
            clients = con.execute("select id, name, created_ts, updated_ts from clients").fetchall()
            steps = con.execute("select client_id, step_no, step_name, done, done_date from client_steps").fetchall()
        except sqlite3.OperationalError:              # clients base not set up
            return None
    finally:
        con.close()
    by = {}
    for cid, no, name, done, ddate in steps:
        by.setdefault(cid, []).append((no, name, done, ddate))
    rows = []
    for cid, name, created, updated in clients:
        st = sorted(by.get(cid, []))
        left = [s for s in st if not s[2]]
        if not st or not left:
            continue                                   # no steps tracked, or everything done
        last = max(x for x in (created or 0, updated or 0) if x is not None)
        for _, _, done, ddate in st:
            if done and ddate:
                try:
                    last = max(last, datetime.datetime.fromisoformat(str(ddate)[:10]).timestamp())
                except ValueError:
                    pass
        idle = int((now - last) // 86400) if last else 999
        if idle >= idle_days:
            nxt = left[0]
            rows.append((idle, f"• <b>{_esc(name)}</b>: next {nxt[0]} {_esc(nxt[1])} "
                               f"<i>({'no progress yet' if idle >= 999 else f'{idle} days idle'})</i>"))
    if not rows:
        return None
    rows.sort(key=lambda x: -x[0])
    lines = [l for _, l in rows[:15]] + ([f"<i>…and {len(rows) - 15} more</i>"] if len(rows) > 15 else [])
    return (f"Clients waiting ({len(rows)})", [("Need action", lines + ["<i>Update one: «Name: step 4 done».</i>"])])


# ---------------------------------------------------------------- 3. weekly review
def _week(today):
    start = today - datetime.timedelta(days=6)        # the last 7 days, today included
    return start, today


def _done_tasks(agent, start, end):
    con = _db(agent)
    try:
        rows = con.execute("select title, done_ts from tasks where status='done' and done_ts is not null").fetchall()
    finally:
        con.close()
    out = []
    for title, ts in rows:
        try:
            d = datetime.date.fromtimestamp(float(ts))
        except (TypeError, ValueError):
            continue
        if start <= d <= end:
            out.append(title.strip().rstrip(".!"))
    return out


def _progress(agent, start, end):
    """{project: [lines]} from data/projects/*.md lines '- YYYY-MM-DD · text' inside the week."""
    out = {}
    pdir = pathlib.Path(agent.data_dir) / "projects"
    for p in sorted(pdir.glob("*.md")) if pdir.exists() else []:
        if p.name.lower() == "readme.md":
            continue
        head = p.read_text(encoding="utf-8", errors="ignore").splitlines()
        title = head[0].lstrip("# ").split(":")[0].strip() if head and head[0].startswith("#") else p.stem
        for l in head:
            m = re.match(r"\s*-\s*(\d{4}-\d{2}-\d{2})\s*·\s*(.+)", l)
            if m and start <= datetime.date.fromisoformat(m.group(1)) <= end:
                out.setdefault(title, []).append(m.group(2).strip())
    return out


def _bots(agent):
    """[(bot name, new users this week, last week, paid payments, UZS)] for bots with a `weekly` config."""
    bots = ((agent.cfg.get("bot_stats") or {}).get("bots") or {})
    if not any(b.get("weekly") for b in bots.values()):
        return []
    from linda.business import bot_stats
    svc = bot_stats.service(agent)
    out = []
    for key, b in bots.items():
        w = b.get("weekly") or {}
        if not w.get("users"):
            continue
        u, p, paid = w["users"], w.get("payments"), w.get("paid_filter") or "true"
        for t in (u, p):                               # table names come from config: allow plain identifiers only
            if t and not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", t):
                raise ValueError(f"bad table name in bot_stats.{key}.weekly")
        sql = (f"select (select count(*) from {u} where created_at >= now() - interval '7 days') as new_users, "
               f"(select count(*) from {u} where created_at >= now() - interval '14 days' "
               f"and created_at < now() - interval '7 days') as prev_users")
        if p:
            sql += (f", (select count(*) from {p} where {paid} and created_at >= now() - interval '7 days') as payments, "
                    f"(select coalesce(sum(amount), 0) / 100 from {p} where {paid} "
                    f"and created_at >= now() - interval '7 days') as uzs")
        try:
            cols, rows = svc._run(key, sql)
            r = dict(zip(cols, rows[0]))
            out.append((b.get("name") or key, int(r["new_users"]), int(r["prev_users"]),
                        int(r.get("payments") or 0), int(r.get("uzs") or 0)))
        except Exception as e:
            print(f"[proactive bots {key}]", repr(e)[:120])
    return out


def _money(agent, start, end):
    con = _db(agent)
    try:
        rows = con.execute("select sheet, type, sum(amount) from finance where status='active' and tx_date between ? "
                           "and ? group by sheet, type", (str(start), str(end))).fetchall()
    except sqlite3.OperationalError:
        return []
    finally:
        con.close()
    return rows


def _n(x):
    return f"{int(x):,}".replace(",", " ")


def weekly_review(agent, today=None):
    """-> (title, sections, question)."""
    today = today or datetime.date.today()
    start, end = _week(today)
    sections = []
    done = _done_tasks(agent, start, end)
    lines = [f"• {_esc(t)}" for t in done[:12]] + ([f"<i>…and {len(done) - 12} more</i>"] if len(done) > 12 else [])
    sections.append((f"✅ Done ({len(done)})", lines or ["<i>No tasks closed this week.</i>"]))
    try:                                                       # how you did: tasks, saves, practice
        from linda.skills import weekly_report
        sections[:0] = weekly_report.sections(agent, start, end)
    except Exception as e:
        print("[proactive how you did]", repr(e)[:150])
    prog = _progress(agent, start, end)
    if prog:
        lines = []
        for proj, items in prog.items():
            lines.append(f"<b>{_esc(proj)}</b> ({len(items)})")
            tidy = lambda x: re.sub(r"~~|\s*-\s*\d{4}$", "", x)[:140]                   # (no backslash in an f-string: 3.9)
            lines += [f"• {_esc(tidy(x))}" for x in items[:6]]   # a week of daily work
        sections.append(("🛠 Progress", lines))
    try:
        from linda.skills import phd
        if (agent.cfg.get("phd") or {}).get("spreadsheet_id"):
            st = phd.week_stats(agent.cfg, start, end)
            t = st["total"]
            lines = [f"Applied this week: <b>{len(st['applied'])}</b>"] + [f"• {_esc(x[:90])}" for x in st["applied"][:8]]
            lines += [f"{w} this week: <b>{len(st[k])}</b>" + "".join(f"\n• {_esc(x[:90])}" for x in st[k][:5])
                      for k, w in (("interview", "🎉 Interviews"), ("offer", "🏆 Offers"), ("rejected", "📭 Rejections"))
                      if st[k]]
            lines.append(f"<i>All time: {t['applied']} applied, {t['interview']} interviews, {t['offer']} offers, "
                         f"{t['rejected']} rejections</i>")
            sections.append(("🎓 Applications", lines))
    except Exception as e:
        print("[proactive applications]", repr(e)[:120])
    try:
        bots = _bots(agent)
    except Exception as e:
        print("[proactive bots]", repr(e)[:120])
        bots = []
    if bots:
        lines = []
        for name, new, prev, pay, uzs in bots:
            trend = "" if not prev else f" ({'+' if new >= prev else ''}{round((new - prev) * 100 / prev)}% vs last week)"
            lines.append(f"<b>{_esc(name)}</b>: {_n(new)} new users{trend}" + (f" · {pay} payments, {_n(uzs)} UZS" if pay else ""))
        sections.append(("🤖 Bots", lines))
    if _cfg(agent)["review_finance"]:
        money = _money(agent, start, end)
        if money:
            sections.append(("💰 Money", [f"{_esc(s)} · {t}: {_n(v)}" for s, t, v in money]))
    from linda.tools.tasks import split_deadline
    nxt = []
    for r in agent.store.open_tasks():
        title, dl, has_time = split_deadline(r[1], agent.cfg)
        try:
            due = dl.date() if dl else (datetime.date.fromisoformat(str(r[2])[:10]) if r[2] else None)
        except ValueError:
            due = None
        if due and today < due <= today + datetime.timedelta(days=7):
            nxt.append((due, f"• {_esc(title)} <i>({due:%a %d.%m}" + (f", until {dl:%H:%M}" if has_time else "") + ")</i>"))
    sections.append(("📅 Next 7 days", [l for _, l in sorted(nxt)] or ["<i>No deadlines.</i>"]))
    question = "What matters most next week? Reply with your plans and I'll add them as tasks."
    return f"Weekly review · {start:%d %b} – {end:%d %b}", sections, question


# ---------------------------------------------------------------- sending (scheduler + commands)
def _tg(agent):
    tg = getattr(agent, "tg", None)
    if tg is None:
        print("[proactive] Telegram is not configured")
    return tg


def send_reminders(agent, tg=None, quiet=True, now=None):
    tg = tg or _tg(agent)
    card = reminders(agent)
    if tg is None:
        return True
    if card:
        tg.send_styled(card[0], card[1], icon="📌")
    elif not quiet:
        tg.send_styled("Reminders", icon="📌", intro="Nothing due soon, nothing overdue, no PhD deadline close.")
    from linda.skills import outbox                        # what the night kept (lessons, self-check): right after
    outbox.flush(agent, tg, now=now, loud_first=not card)
    return True


def send_followups(agent, tg=None, quiet=True):
    tg = tg or _tg(agent)
    card = followups(agent)
    if tg is None:
        return True
    if card:
        tg.send_styled(card[0], card[1], icon="👥")
    elif not quiet:
        tg.send_styled("Clients", icon="👥", intro="No client has been waiting too long.")
    return True


def send_practice_week(agent, tg=None):
    """Sunday: the week's practice in Piano/Guitar: a bar a day, minutes per song, the streak."""
    from linda.skills import practice_stats
    from linda.channels.telegram.telegram import topic
    tg = tg or _tg(agent)
    if tg is None:
        return True
    start, end = _week(datetime.date.today())
    w = practice_stats.week(agent.store, start, end)
    s = practice_stats.streak(agent.store, end)
    if not w["total"]:
        lines, intro = [], "No practice logged this week. Even 10 minutes tomorrow starts a new streak."
    else:
        lines = [f"<code>{_esc(x)}</code>" for x in practice_stats.chart(w["per_day"], start, end)]
        lines += [""] + [f"• {_esc(k)}: {v} min" for k, v in sorted(w["per_song"].items(), key=lambda x: -x[1])[:6]]
        intro = f"{w['total']} minutes on {w['days']} days" + (f" · 🔥 {s} days in a row" if s > 1 else "")
    with topic(tg, "music"):
        tg.send_styled("Practice this week", [("", lines)] if lines else [], icon="🎹", intro=intro)
    return True


def send_weekly_review(agent, tg=None):
    tg = tg or _tg(agent)
    if tg is None:
        return True
    title, sections, question = weekly_review(agent)
    tg.send_styled(title, sections, icon="🗓", footer=question)
    agent.store.set(WEEK_KEY, str(time.time() + 12 * 3600))     # the bot process reads this (shared database)
    return True


def week_window(agent):
    """True while a reply should be read as next week's plans (12 h after the review, one reply)."""
    try:
        return time.time() < float(agent.store.get(WEEK_KEY) or 0)
    except (TypeError, ValueError):
        return False


def close_week_window(agent):
    agent.store.set(WEEK_KEY, "0")


# ---------------------------------------------------------------- 5. check-ins ("you wrote this on ...")
NUDGE_SYSTEM = (
    "You are Linda, the user's personal assistant. Like a friend walking by, you noticed ONE thing he wrote down "
    "earlier. Write 2 or 3 short sentences in English, addressed to him: name the thing, say when he wrote it (use "
    "the date given, never invent one; if there is no date, do not mention one), suggest one small concrete next "
    "step, and ask whether he wants to continue it or close it. For a saved note, fact or part of his notes, remind "
    "him of it and ask whether it still matters or how he will use it. Open in a casual, surprising way and vary it "
    "(for example 'Random thought:', 'Hey, remember', 'I was looking through your notes and'). Plain text, no "
    "greeting, no list, no emoji, nothing that is not in the item.")
NUDGE_SEEN_DAYS = 14
LATER_DAYS = 3                                                 # "Later": the item comes back after this
WEIGHT = {"phd": 3, "task": 3}                                 # how often a kind is picked, against 1 for the rest
SECRET = re.compile(r"pass(word|wd|code)?\b|parol|пароль|\bpin\b|token|api[ _-]?key|secret|login|card number|"
                    r"karta raqam|cvv|\b\d{12,19}\b", re.I)          # never shown in a check-in (it may go to a group)


def nudge_candidates(agent, today=None):
    """Everything worth a check-in: [(key, kind, text, written date or None, detail)]."""
    today = today or datetime.date.today()
    out = []
    for r in agent.store.q("SELECT id, title, due, created FROM tasks WHERE status='open'"):
        made = datetime.date.fromtimestamp(r[3]) if r[3] else None
        out.append((f"task:{r[0]}", "open task", r[1], made, f"due {r[2]}" if r[2] else "no due date",
                    {"id": r[0], "due": r[2]}))
    for which, kind in (("ideas", "idea"), ("goals", "goal")):
        for title, added, status in _entries(agent, which):
            out.append((f"{which}:{title.lower()}", kind, title, added, f"status {status}"))
    from linda.memory import index
    for r in index.items(agent, "area"):                      # "Areas worth exploring" in ideas.md
        out.append((f"area:{r['title'][:60].lower()}", f"area you wanted to explore ({r['section']})", r["title"],
                    None, "an interest area, not a task"))
    open_by = {}
    for r in index.items(agent, "project_idea", active=True):
        open_by[r["project"]] = open_by.get(r["project"], 0) + 1
    for r in index.items(agent, "project_idea", active=True):
        out.append((f"pidea:{r['project']}:{r['title'][:60].lower()}", f"idea for {r['project']}", r["title"],
                    index.added_date(r), "not done yet", {"project": r["project"], "open": open_by[r["project"]]}))
    try:
        for r in agent.store.q("SELECT id, title, status, added FROM songs WHERE status IN ('learning','polishing')"):
            d = datetime.date.fromtimestamp(r[3]) if r[3] else None
            out.append((f"song:{r[0]}", "song you are " + r[2], r[1], d, f"stage: {r[2]}"))
    except Exception:
        pass
    try:
        for r in agent.store.q("SELECT id, name, course, comment, updated_ts FROM clients ORDER BY updated_ts DESC LIMIT 30"):
            d = datetime.date.fromtimestamp(r[4]) if r[4] else None
            out.append((f"client:{r[0]}", "client", r[1], d, ", ".join(x for x in (r[2], r[3]) if x)[:200] or "no notes"))
    except Exception:
        pass
    try:                                                       # things he asked Linda to remember
        for r in agent.store.q("SELECT id, text, ts FROM notes ORDER BY ts DESC LIMIT 200"):
            if SECRET.search(r[1] or ""):
                continue
            d = datetime.date.fromtimestamp(r[2]) if r[2] else None
            out.append((f"note:{r[0]}", "note you saved", r[1][:300], d, "a fact or note"))
    except Exception:
        pass
    notes = pathlib.Path(agent.cfg.get("data_dir", "data")).expanduser() / "notes"
    for f in sorted(notes.glob("*.md")) if notes.is_dir() else []:  # topic notes: courses, research, plans
        if f.stem.startswith("root_") or f.stem == "welcome":
            continue
        for h in re.findall(r"(?m)^#{2,3}\s+(.+?)\s*$", f.read_text(encoding="utf-8"))[:40]:
            out.append((f"ref:{f.stem}:{h[:50].lower()}", f"part of your notes '{f.stem}'", h, None,
                        "something he wrote down to learn or keep"))
    try:                                                       # positions to apply for, deadline within 21 days
        from linda.skills import phd
        if (agent.cfg.get("phd") or {}).get("spreadsheet_id"):
            for x in phd.deadlines(agent.cfg, n=50, today=today):
                if (x["date"] - today).days <= 21:
                    out.append((f"phd:{x['title'][:60].lower()}", "PhD position to apply for", x["title"], None,
                                "deadline soon", {"ref": phd.ref_arg(agent.cfg, (x["tab"], x["row"])),
                                                  "date": str(x["date"]), "uni": x["uni"], "link": x["link"]}))
    except Exception as e:
        print("[proactive phd]", repr(e)[:120])
    return out


def _entries(agent, which):
    """(title, Added date or None, status) of the active entries of ideas.md / goals.md, from the index
    (linda/memory/index.py: one parser for every reader)."""
    from linda.memory import index
    return [(r["title"], index.added_date(r), r["status"]) for r in index.items(agent, which.rstrip("s"), active=True)]


def pick_nudge(agent, today=None, rng=None):
    """One candidate not shown in the last NUDGE_SEEN_DAYS days: a random kind first, so kinds take turns."""
    import json as _json, random
    rng, today = rng or random.Random(), today or datetime.date.today()
    try:
        seen = _json.loads(agent.store.get("nudge:seen") or "{}")
    except ValueError:
        seen = {}
    seen = {k: v for k, v in seen.items() if (today - datetime.date.fromisoformat(v)).days < NUDGE_SEEN_DAYS}
    fresh = [c for c in nudge_candidates(agent, today) if c[0] not in seen]
    if not fresh:
        return None
    group = lambda c: c[0].split(":")[0]                  # task / ideas / goals / pidea / song / client / phd
    kinds = sorted({group(c) for c in fresh})
    kind = rng.choices(kinds, weights=[WEIGHT.get(k, 1) for k in kinds])[0]   # deadlines and tasks come more often
    c = rng.choice([c for c in fresh if group(c) == kind])
    seen[c[0]] = str(today)
    agent.store.set("nudge:seen", _json.dumps(seen))
    try:                                                   # the real day it was shown ("Later" rewrites nudge:seen)
        shown = _json.loads(agent.store.get("nudge:shown") or "{}")
    except ValueError:
        shown = {}
    shown = {k: v for k, v in shown.items() if (today - datetime.date.fromisoformat(v)).days < NUDGE_SEEN_DAYS}
    shown[c[0]] = str(today)
    agent.store.set("nudge:shown", _json.dumps(shown))
    return c


def nudge_text(agent, c, today=None):
    today = today or datetime.date.today()
    key, kind, text, d, detail = c[:5]
    when = f"{d:%d %B %Y} ({(today - d).days} days ago)" if d else "date not recorded"
    try:
        from linda.channels.telegram.common import llm_text
        out = llm_text(agent, NUDGE_SYSTEM, f"Today: {today}\nKind: {kind}\nItem: {text}\nWritten: {when}\n"
                                            f"Details: {detail}", temp=0.5).strip()
        if 40 < len(out) < 700:
            return out
    except Exception as e:
        print("[nudge] llm:", repr(e)[:120])
    wrote = f"You wrote it on {d:%d %B}, {(today - d).days} days ago. " if d else ""
    return f"Remember your {kind}: “{text}”? {wrote}Do you want to continue it, or shall I close it?"


def nudge_plan(cfg, store, day, rng=None):
    """Today's secret check-in moments: a random count (proactive.checkins) at random minutes inside
    proactive.checkin_hours, at least 75 minutes apart. Made once a day and kept in the store."""
    import json as _json, random
    key = f"nudge:plan:{day}"
    v = store.get(key)
    if v:
        return _json.loads(v)
    c = {**DEFAULTS, **((cfg or {}).get("proactive") or {})}
    rng = rng or random.Random()
    lo, hi = (int(x) for x in c["checkins"])
    start, end = (int(float(h) * 60) for h in c["checkin_hours"])
    n, times = rng.randint(lo, max(lo, hi)), []
    for _ in range(200):
        if len(times) >= n:
            break
        m = rng.randint(start, end)
        if all(abs(m - t) >= 75 for t in times):
            times.append(m)
    plan = {"at": [f"{m // 60:02d}:{m % 60:02d}" for m in sorted(times)], "sent": 0}
    store.set(key, _json.dumps(plan))
    return plan


def nudge_due(cfg, store, now, rng=None):
    """True when one of today's moments has come and was not used yet. Moments missed by more than 2 hours (Mac
    asleep, bot off) are dropped, so they never pile up."""
    import json as _json
    plan = nudge_plan(cfg, store, now.date(), rng)
    hm = now.strftime("%H:%M")
    passed = [t for t in plan["at"] if t <= hm]
    if len(passed) <= plan["sent"]:
        return False
    t = passed[plan["sent"]]
    late = (now - now.replace(hour=int(t[:2]), minute=int(t[3:]), second=0, microsecond=0)).total_seconds()
    plan["sent"] += 1
    store.set(f"nudge:plan:{now.date()}", _json.dumps(plan))
    return late <= 2 * 3600


def _extra(c):
    return c[5] if len(c) > 5 else {}


def _ago(d, today):
    if not d:
        return ""
    n = (today - d).days
    return "today" if n == 0 else "yesterday" if n == 1 else f"{d.day} {d:%b}, {n} days ago"


def render(c, today=None):
    """One check-in as (html, buttons). Plain templates: they never wait for a busy AI model."""
    from linda.skills.phd import when
    today = today or datetime.date.today()
    key, kind, text, d, detail = c[:5]
    x = _extra(c)
    group = key.split(":")[0]
    if group == "phd":
        dl = datetime.date.fromisoformat(x["date"])
        html = (f"⏰ <b>You have to apply for {_esc(text[:110])}</b>" + (f" ({_esc(x['uni'])})" if x.get("uni") else "")
                + f"\n📅 Deadline: {dl.day} {dl:%b} ({when(dl, today)})"
                + (f"\n🔗 {_esc(x['link'])}" if x.get("link") else ""))
        return html, [[("✍️ Write the letter", "nz:letter"), ("✅ Applied", "nz:applied")], [("⏰ Later", "nz:later")]]
    if group == "task":
        due = x.get("due")
        late = due and due < str(today)
        when_txt = (f"\n⚠️ It was due {datetime.date.fromisoformat(due):%d %b}" if late else
                    f"\n📅 Due {datetime.date.fromisoformat(due):%a %d %b}" if due else "")
        html = (f"📌 <b>You had to do this task:</b>\n• {_esc(text)}{when_txt}"
                + (f"\n<i>You wrote it {_ago(d, today)}.</i>" if d and d != today else "") + "\n\nDon't forget about it.")
        return html, [[("✅ Done", "nz:done"), ("⏰ Later", "nz:later")]]
    if group == "pidea":
        html = (f"💡 <b>You had this idea. Do you remember it?</b>\n🚀 {_esc(x.get('project', ''))} "
                f"({x.get('open', 1)} open)\n• {_esc(text)}" + (f"\n<i>Written {_ago(d, today)}.</i>" if d else ""))
        return html, [[("👍 Got it", "nz:ok"), ("⏰ Later", "nz:later")]]
    if group == "ideas":
        html = f"💡 <b>You had this idea. Do you remember it?</b>\n• {_esc(text)} <i>({_esc(detail.replace('status ', ''))})</i>" \
               + (f"\n<i>Written {_ago(d, today)}.</i>" if d else "") + "\n\nWhat is one small next step?"
        return html, [[("👍 Got it", "nz:ok"), ("⏰ Later", "nz:later")]]
    if group == "goals":
        html = f"🎯 <b>Your goal:</b> {_esc(text)}\n\nWhat is one step toward it today?"
        return html, [[("👍 On it", "nz:ok"), ("⏰ Later", "nz:later")]]
    if group == "song":
        html = f"🎹 <b>You are {_esc(kind.replace('song you are ', ''))}:</b> {_esc(text)}\n\nPlay it today, even 10 minutes?"
        return html, [[("👍 Will do", "nz:ok"), ("⏰ Later", "nz:later")]]
    if group == "client":
        html = f"🤝 <b>Client {_esc(text)}</b>" + (f"\n{_esc(detail)}" if detail and detail != "no notes" else "") \
               + "\n\nAnything to follow up?"
        return html, [[("👍 Checked", "nz:ok"), ("⏰ Later", "nz:later")]]
    if group == "area":
        html = f"🧭 <b>Something you wanted to explore:</b>\n• {_esc(text)}\n<i>{_esc(kind.split('(')[-1].rstrip(')'))}</i>"
        return html, [[("👍 Got it", "nz:ok"), ("⏰ Later", "nz:later")]]
    head = {"note": "🧠 <b>You saved this note:</b>", "ref": "📚 <b>From your notes:</b>"}.get(group, "👀 <b>Remember this?</b>")
    html = f"{head}\n• {_esc(text[:300])}" + (f"\n<i>Saved {_ago(d, today)}.</i>" if d else "")
    return html, [[("👍 Got it", "nz:ok"), ("⏰ Later", "nz:later")]]


def send_nudge(agent, tg=None):
    """One check-in: to the Reminders topic (text) and to your private chat (with buttons)."""
    import json as _json
    import time as _time
    tg = tg or _tg(agent)
    c = pick_nudge(agent)
    if tg is None or c is None:
        return True
    html, buttons = render(c)
    from linda.channels.telegram.telegram import Html, only, topic
    with topic(tg, "reminders"), only("group"):
        tg.send_styled("Reminder", icon="🔔", intro=Html(html))
    nid = format(int(_time.time() * 1000) % 0xFFFFFFFF, "x")
    agent.store.set(f"nudge:item:{nid}", _json.dumps({"key": c[0], "text": c[2][:200], "extra": _extra(c)}))
    if hasattr(tg, "send_buttons"):
        tg.send_buttons(html, [[(t, f"{d}:{nid}") for t, d in row] for row in buttons])
    else:
        with only("private"):
            tg.send_styled("Reminder", icon="🔔", intro=Html(html))
    return True


def nudge_button(agent, tg, data, chat_id, message_id):
    """A button on a check-in. -> the short notice Telegram shows."""
    import json as _json
    try:
        _, act, nid = data.split(":", 2)
    except ValueError:
        return ""
    item = _json.loads(agent.store.get(f"nudge:item:{nid}") or "null")
    if not item:
        tg.edit_message(chat_id, message_id, "This reminder is old: nothing to do.")
        return "Old"
    text, x, today = _esc(item["text"]), item.get("extra") or {}, datetime.date.today()
    if act == "later":                                    # back in LATER_DAYS days
        seen = _json.loads(agent.store.get("nudge:seen") or "{}")
        seen[item["key"]] = str(today - datetime.timedelta(days=NUDGE_SEEN_DAYS - LATER_DAYS))
        agent.store.set("nudge:seen", _json.dumps(seen))
        tg.edit_message(chat_id, message_id, f"⏰ Later: <b>{text}</b> comes back in {LATER_DAYS} days.")
        return "Later"
    if act == "done" and x.get("id"):
        db = agent.store.db
        db.execute("UPDATE tasks SET status = 'done', done_ts = ? WHERE id = ? AND status = 'open'",
                   (datetime.datetime.now().timestamp(), x["id"]))
        db.commit()
        try:
            from linda.tools.tasks import sync_tasks_md
            sync_tasks_md(agent)
        except Exception as e:
            print("[nudge] tasks.md:", repr(e)[:100])
        tg.edit_message(chat_id, message_id, f"✅ Done: <b>{text}</b>. Well done!")
        return "Done"
    if act in ("letter", "applied") and x.get("ref"):
        from linda.skills import phd
        tg.edit_message(chat_id, message_id, (f"✍️ Writing the letter for <b>{text}</b>…" if act == "letter"
                                              else f"✅ Marking <b>{text}</b> as applied…"))
        phd.telegram_command(agent, tg, f"{act} {x['ref']}")
        return "On it"
    tg.edit_message(chat_id, message_id, f"👍 <b>{text}</b>")
    return "Noted"