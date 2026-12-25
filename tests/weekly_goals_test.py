"""Weekly goals add up their daily parts (linda/skills/weekly_goals.py): minutes summed, numbered items (tickets)
counted once, a goal without a number counts sessions, a reached goal closes itself, unrelated tasks never count;
shown under 'Closed', in /tasks and in the Sunday report. Offline, fake AI, a real Store. Run: python tests/weekly_goals_test.py"""
import datetime
import json
import pathlib
import sys
import tempfile
import time

ROOT = next(p for p in pathlib.Path(__file__).resolve().parents if (p / "main.py").exists())
sys.path.insert(0, str(ROOT))
from linda.store import Store  # noqa: E402
from linda.skills import weekly_goals as W  # noqa: E402
from linda.tools import tasks as T  # noqa: E402

tmp = pathlib.Path(tempfile.mkdtemp())


class Ag:
    pass


ag = Ag()
ag.store, ag.cfg = Store(str(tmp / "l.db")), {"db_path": str(tmp / "l.db")}
TODAY = datetime.date.today()
monday, sunday = W._week(TODAY)


def add(title, due=None, status="open", done_ts=None):
    ag.store.db.execute("INSERT INTO tasks(title, due, priority, project, status, created, done_ts) VALUES "
                        "(?,?,2,'',?,?,?)", (title, str(due) if due else None, status, time.time(), done_ts))
    ag.store.db.commit()
    return ag.store.db.execute("SELECT max(id) FROM tasks").fetchone()[0]


now = time.time()
drive = add("Vojdenie 3 hours driving", sunday)
tickets = add("Learn 16 tickets for prava (Oson prava 4-21 tickets)", sunday)
claude = add("Claude - finance skills check", sunday)
d1 = add("Vojdenie - 40 mins", status="done", done_ts=now - 3600)
d2 = add("Vojdenie - 40 mins.", status="done", done_ts=now - 1800)
t1 = add("Tickets - 15, 16, 17, 18", status="done", done_ts=now - 1200)
t2 = add("Tickets - 18, 19, 20, 21", status="done", done_ts=now - 600)          # 18 again: counted once
c1 = add("Claude skills: tried the finance one", status="done", done_ts=now - 300)
gym = add("Renew gym membership", status="done", done_ts=now - 200)            # not part of any goal
old = add("Vojdenie - 40 mins", status="done", done_ts=time.mktime(monday.timetuple()) - 86400)   # last week
seen = []


def fake(parts):
    def f(agent, system, user):
        seen.append(user)
        return json.dumps({"goals": [{"id": drive, "target": 180, "unit": "min", "range": None},
                                     {"id": tickets, "target": 16, "unit": "tickets", "range": [4, 21]},
                                     {"id": claude, "target": None, "unit": "", "range": None}],
                           "parts": parts})
    return f


PARTS = [{"task": f"T{d1}", "goal": drive, "amount": 40}, {"task": f"T{d2}", "goal": drive, "amount": 40},
         {"task": f"T{t1}", "goal": tickets, "items": [15, 16, 17, 18]}, {"task": f"T{t2}", "goal": tickets, "items": [18, 19, 20, 21]},
         {"task": f"T{c1}", "goal": claude, "amount": None}]
# ---- 1. the count: minutes summed, tickets once each, sessions for the goal without a number
W.AI = fake(PARTS[:5])
st = W.recount(ag, TODAY)
assert "Renew gym" in seen[-1] and f"{old}. " not in seen[-1]                     # last week's task not sent
assert st[str(drive)]["have"] == 80 and W.progress_text(st[str(drive)], bar=False) == "80 of 180 min", st[str(drive)]
assert st[str(tickets)]["items"] == [15, 16, 17, 18, 19, 20, 21] and st[str(tickets)]["have"] == 7
assert W.progress_text(st[str(claude)]) == "worked on it 1 time"
assert W.progress_text(st[str(drive)]).startswith("▓▓░░░░ ")
assert W.progress_text({"target": 180, "unit": "min", "have": 170}).startswith("▓▓▓▓▓░ ")
assert W.progress_text({"target": 180, "unit": "min", "have": 180}).startswith("▓▓▓▓▓▓ ")
assert W.progress_text({"target": 180, "unit": "min", "have": 5}).startswith("▓░░░░░ ")
# ---- 2. closing a daily part: its line under 'Closed'; the goal not reached stays open
closed = []
T.finish_task = lambda agent, tid=None, words="", project="", note="": closed.append((tid, note))
d3 = add("Vojdenie - 40 mins", status="done", done_ts=time.time())
W.AI = fake(PARTS[:5] + [{"task": d3, "goal": drive, "amount": 40}])
lines = W.on_done(ag, "Vojdenie - 40 mins")
assert lines == ["📈 Week: Vojdenie 3 hours driving · 120 of 180 min"], lines
assert not closed
# ---- 3. the fourth drive... and a fifth: 200 of 180: the weekly goal closes itself and says so (once)
d4 = add("Vojdenie - 60 mins", status="done", done_ts=time.time())
W.AI = fake(PARTS[:5] + [{"task": d3, "goal": drive, "amount": 40}, {"task": d4, "goal": drive, "amount": 60}])
lines = W.on_done(ag, "Vojdenie - 60 mins")
assert "🎉 Weekly goal reached: Vojdenie 3 hours driving" in lines and closed == [(drive, "weekly goal reached")], lines
# ---- 4. a task that is not part of a goal: no line; no goals this week: no AI call at all
W.AI = fake(PARTS[:5])
assert W.on_done(ag, "Renew gym membership") == []
n = len(seen)
ag2 = Ag()
ag2.store, ag2.cfg = Store(str(tmp / "empty.db")), {}
assert W.on_done(ag2, "Vojdenie - 40 mins") == [] and len(seen) == n
# ---- 5. no AI answer: nothing counted, nothing broken, the last count kept
W.AI = lambda agent, system, user: (_ for _ in ()).throw(RuntimeError("no model"))
assert W.on_done(ag, "Vojdenie - 40 mins") == [] and W.state(ag, TODAY)
# ---- 6. /tasks shows the progress after the goal; the Sunday report lists every goal
W.AI = fake(PARTS[:5])
W.recount(ag, TODAY)
groups = dict(T.task_groups(ag, TODAY, [(drive, "Vojdenie 3 hours driving", str(sunday))]))
line = [x for lines in groups.values() for x in lines][0]
assert line[0] == "Vojdenie 3 hours driving" and "80 of 180 min" in line[1], line
report = W.week_lines(ag, sunday)
assert any("Learn 16 tickets" in x and "7 of 16 tickets" in x for x in report), report
assert any("Claude - finance" in x and "worked on it 1 time" in x for x in report), report
from linda.skills import weekly_report  # noqa: E402
heads = [h for h, _ in weekly_report.sections(ag, monday, sunday)]
assert "🎯 Weekly goals" in heads, heads
# ---- 7. this week's project log lines count too; the line a closed task wrote itself is not sent twice
proj = tmp / "data" / "projects"
proj.mkdir(parents=True)
day1 = datetime.date.fromtimestamp(now - 3600)
(proj / "drivers-licence-preparation.md").write_text(
    "# Drivers: progress log\n\n"
    f"- {monday - datetime.timedelta(days=3)} · Studied tickets 1, 2 and 3.\n"            # last week: not sent
    f"- {monday} · Studied driver licence tickets 4, 5, 6, 7 and 8.\n"
    f"- {day1} · Completed: Vojdenie - 40 mins\n", encoding="utf-8")                      # what task d1 wrote
ag.data_dir = tmp / "data"
goals, parts = W._rows(ag, monday, sunday)
texts = [t for _, _, t in parts]
assert any("tickets 4, 5, 6, 7 and 8" in t and "(drivers-licence-preparation)" in t for t in texts), texts
assert not any("tickets 1, 2" in t for t in texts) and not any(t.startswith("Completed: Vojdenie") for t in texts)
lid = next(i for i, _, t in parts if "tickets 4, 5" in t)
W.AI = fake(PARTS[:5] + [{"task": lid, "goal": tickets, "items": [4, 5, 6, 7, 8]}])
st = W.recount(ag, TODAY)
assert st[str(tickets)]["have"] == 12, st[str(tickets)]                     # 4-8 and 15-21
# ---- 8. the card ('weekly plan progress?', /week): goals with bars, done ones, tasks finished; reached ones close
closed.clear()
W.AI = fake(PARTS[:5] + [{"task": lid, "goal": tickets, "items": [4, 5, 6, 7, 8]}])
title, sections, intro = W.card(ag, TODAY)
heads = dict(sections)
assert title.startswith("Weekly plan · ") and "of 3</b> weekly goals done" in intro, (title, intro)
todo = "\n".join(heads["🎯 Still to do"])
assert "Vojdenie 3 hours driving" in todo and "80 of 180 min" in todo and "12 of 16 tickets" in todo, todo
assert "worked on it 1 time" in todo
day_heads = [h for h in heads if h.startswith("✅ ") and h.endswith(" done")]
assert day_heads and all(h.split(" · ")[0][2:5] in ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun") for h in day_heads), heads
assert sum(len(heads[h]) for h in day_heads) == len({(d, t) for i, d, t in W._rows(ag, monday, sunday)[1] if i[0] == "T"})   # once per day
assert not closed                                                          # nothing reached: nothing closed


class TG:
    def __init__(self):
        self.out = []

    def send_styled(self, title, sections=(), footer="", icon="", intro=""):
        self.out.append((title, sections, intro))


ag.tg, ag.in_telegram, ag.card_sent, said = TG(), True, False, []
ag.say = lambda x: said.append(x)
W.tool(ag, {}, "weekly plan progress?")
assert ag.tg.out and ag.card_sent and "Do not write anything else" in said[-1]
empty = Ag()
empty.store = Store(str(tmp / "none.db"))
t, secs, intro = W.card(empty, TODAY)
assert secs == [] and "No weekly plan this week" in intro
from linda.tools.registry import SPEC  # noqa: E402
from linda import providers  # noqa: E402
assert "weekly_progress" in SPEC and "weekly_progress" in providers.CORE
# ---- 9. an answer with no target for a measured goal ('3 hours', '16 tickets') is refused; the last count is kept
G3 = [(1, "Vojdenie 3 hours driving", "open"), (2, "Prep reels 4 for Uzbek Europe", "open"), (3, "Claude check", "open")]
ok = {"goals": [{"id": 1, "target": 180}, {"id": 2, "target": None}, {"id": 3, "target": None}], "parts": []}
assert W.usable(ok, G3)
assert not W.usable({"goals": [{"id": 1, "target": None}, {"id": 2}, {"id": 3}], "parts": []}, G3)
assert not W.usable({"goals": [{"id": 1, "target": 180}]}, G3)                       # a goal missing
before = ag.store.get(f"wg:week:{sunday}")
W.AI = lambda agent, system, user: json.dumps({"goals": [{"id": drive, "target": None}, {"id": tickets, "target": None},
                                                         {"id": claude, "target": None}], "parts": []})
assert W.recount(ag, TODAY) == {} and ag.store.get(f"wg:week:{sunday}") == before
# ---- 10. a closed task and the log line it wrote are ONE piece of work (the 250-of-180 double count)
drv = tmp / "data" / "projects" / "drivers-licence-preparation.md"
day = datetime.date.fromtimestamp(now - 3600)
ag.store.db.execute("UPDATE tasks SET project='Drivers Licence Preparation' WHERE id IN (?, ?)", (d1, d2))
ag.store.db.commit()
drv.write_text(drv.read_text() + f"- {day} · Completed 40 minutes of driving practice. Steady progress.\n"
               f"- {day} · A note a closed task wrote\u200b\n"
               f"- {day} · 45 minutes of driving practice (vojdenie).\n", encoding="utf-8")
texts = [t for _, _, t in W._rows(ag, monday, sunday)[1]]
assert not any("Completed 40 minutes" in t for t in texts), texts                # its task (d1/d2) counts instead
assert not any("A note a closed task wrote" in t for t in texts)                 # marked: never counted
assert any(t.startswith("45 minutes of driving practice") for t in texts)        # logged work with no task: counted
assert T.TASK_MARK == W.TASK_MARK
print("all weekly goals tests passed")
