"""Product idea lists, check-ins and topic rules, without network or AI. Run: python tests/topics_features_test.py"""
import datetime
import json
import pathlib
import random
import sqlite3
import sys
import tempfile

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from linda.skills import digest, proactive  # noqa: E402
from linda.channels.telegram import telegram as T  # noqa: E402

tmp = pathlib.Path(tempfile.mkdtemp())
(tmp / "projects").mkdir()
(tmp / "notes").mkdir()
(tmp / "projects" / "simple-slides-bot.md").write_text("# Simple Slides bot\n\n## Progress\n- 2026-12-20 · mini app\n")
(tmp / "projects" / "simple-quizzer-bot.md").write_text("# SimpleQuizzer\n")
(tmp / "projects" / "README.md").write_text("# Projects\n")
(tmp / "notes" / "root_ideas.md").write_text(
    "# Ideas\n\n**Status:** raw | exploring\n\n### LingoMatch\n- **Status:** exploring\n- **Added:** 2026-11-02\n\n"
    "### Old thing\n- **Status:** rejected\n- **Added:** 2026-01-01\n")
(tmp / "notes" / "root_goals.md").write_text("# Goals\n\n## 3. Piano\n\n- **Status:** in_progress\n")


class Store:
    def __init__(self):
        self.db = sqlite3.connect(":memory:")
        self.db.executescript(
            "CREATE TABLE tasks(id INTEGER PRIMARY KEY, title TEXT, due TEXT, priority INT, project TEXT, "
            "status TEXT DEFAULT 'open', created REAL, done_ts REAL);"
            "CREATE TABLE songs(id INTEGER PRIMARY KEY, title TEXT, artist TEXT, instrument TEXT, status TEXT, "
            "priority INT, target_bpm REAL, melody TEXT, notes TEXT, added REAL);"
            "CREATE TABLE clients(id INTEGER PRIMARY KEY, name TEXT, course TEXT, comment TEXT, updated_ts REAL);")
        self.kv = {}

    def q(self, sql, args=()):
        return self.db.execute(sql, args).fetchall()

    def x(self, sql, args=()):
        cur = self.db.execute(sql, args)
        self.db.commit()
        return cur.lastrowid

    def get(self, k):
        return self.kv.get(k)

    def set(self, k, v):
        self.kv[k] = v


class Agent:
    pass


a = Agent()
a.data_dir, a.cfg, a.store = tmp, {"data_dir": str(tmp)}, Store()

# ---- product files: names and file stems both find the file; a new product gets its own file
P = digest.project_file
assert P(a, "simple-slides-bot").name == P(a, "Simple Slides").name == P(a, "SimpleSlides").name == "simple-slides-bot.md"
assert P(a, "SimpleQuizzer").name == "simple-quizzer-bot.md" and P(a, "LingoMatch").name == "lingomatch.md"

# ---- an idea list goes under ## Ideas, done ones as [x], dated; the rest of the file is untouched
r = digest.project_ideas(a, "Simple Slides", [{"text": "Make 16:9 the ppts", "done": True},
                                             {"text": "Add hamyon api for the payment integration", "done": False}])
assert r == "2 ideas in simple-slides-bot (1 done), counted as done tasks", r
t = (tmp / "projects" / "simple-slides-bot.md").read_text()
d = f"{datetime.date.today():%d.%m.%Y}"
assert "## Progress\n- 2026-12-20 · mini app" in t
assert f"## Ideas\n- [x] Make 16:9 the ppts ({d})\n- [ ] Add hamyon api for the payment integration ({d})\n" in t, t
digest.project_ideas(a, "simple-slides-bot", [{"text": "Lesson plan to presentation", "done": False}])
t = (tmp / "projects" / "simple-slides-bot.md").read_text()
assert t.count("## Ideas") == 1 and t.index("Add hamyon") < t.index("Lesson plan to presentation")
assert a.store.q("SELECT title, status FROM tasks") == [("Make 16:9 the ppts", "done")]   # a done idea = a done task
a.store.db.execute("DELETE FROM tasks")                                         # the checks below count from id 1

# ---- topics for saved things
I = T.item_topic
assert I("song_status") == "music" and I("project_ideas") == "projects"
assert I("task_add", {"title": "Learn Alpacer - Idea 10 on piano", "project": "Linda"}) == "music"
assert I("task_add", {"title": "Push the reels", "project": "simple quizzer bot"}) == "projects"
assert I("task_add", {"title": "Learn 16 tickets", "project": "drivers-licence-preparation"}) == "tasks"
assert I("task_add", {"title": "Fix login", "project": "MenVaSen"}) == "projects"

# ---- General on purpose, and which topic a message was written in
tg = T.Telegram("tok", "1")
tg.learned = {"group": -100, "names": {"📝 Notes": 27, "🎹 Piano/Guitar": 25}}
with T.topic(tg, "general"):
    assert tg._dest() == {"chat_id": -100}
T._where.origin = (-100, 25)
assert T.written_in(tg) == "music"
T._where.origin = (-100, None)
assert T.written_in(tg) is None
T._where.origin = None

# ---- check-ins: candidates from every source, dates kept, no repeat within 14 days
now = datetime.datetime(2026, 12, 1).timestamp()
a.store.db.execute("INSERT INTO tasks(title, due, created) VALUES ('Call Aziz', '2026-12-25', ?)", (now,))
a.store.db.execute("INSERT INTO songs(title, status, added) VALUES ('Idea 10', 'learning', ?)", (now,))
a.store.db.execute("INSERT INTO songs(title, status, added) VALUES ('Perfect', 'learned', ?)", (now,))
a.store.db.execute("INSERT INTO clients(name, course, comment, updated_ts) VALUES ('Ali', 'German A1', '', ?)", (now,))
today = datetime.date(2026, 12, 22)
c = {x[0]: x for x in proactive.nudge_candidates(a, today)}
assert c["task:1"][2] == "Call Aziz" and c["task:1"][3] == datetime.date(2026, 12, 1)
assert c["ideas:lingomatch"][3] == datetime.date(2026, 11, 2) and "ideas:old thing" not in c
assert "goals:piano" in c and "song:1" in c and "song:2" not in c and "client:1" in c
assert any(k.startswith("pidea:simple-slides-bot:add hamyon") for k in c)
assert not any("make 16:9" in k for k in c)                                     # done ideas are not nudged
shown = [proactive.pick_nudge(a, today, random.Random(i))[0] for i in range(len(c))]
assert len(set(shown)) == len(shown) == len(c)                                   # every one once, no repeats
assert proactive.pick_nudge(a, today, random.Random(0)) is None
later = today + datetime.timedelta(days=15)
assert proactive.pick_nudge(a, later, random.Random(0)) is not None             # after 14 days they come back
assert proactive.nudge_text(type("X", (), {"providers": []})(), c["task:1"], today).startswith(
    "Remember your open task: “Call Aziz”? You wrote it on 01 December, 21 days ago.")
# ---- random moments: 1 a day by default (config proactive.checkins), inside the hours, 75+ minutes apart
for seed in range(30):
    st = Store()
    plan = proactive.nudge_plan({}, st, today, random.Random(seed))
    mins = [int(t[:2]) * 60 + int(t[3:]) for t in plan["at"]]
    assert len(mins) == 1 and all(540 <= m <= 1320 for m in mins), plan          # 1 a day by default, 09:00-22:00
    assert all(b - a >= 75 for a, b in zip(mins, mins[1:])), plan
    assert proactive.nudge_plan({}, st, today) == plan                           # kept for the whole day
plan = proactive.nudge_plan({"proactive": {"checkins": [3, 5]}}, Store(), today, random.Random(1))
assert 3 <= len(plan["at"]) <= 5                                                 # still configurable
st = Store()
st.set(f"nudge:plan:{today}", json.dumps({"at": ["11:07", "14:40", "19:52"], "sent": 0}))
at = lambda h, m: datetime.datetime(2026, 12, 22, h, m)
assert not proactive.nudge_due({}, st, at(11, 6))
assert proactive.nudge_due({}, st, at(11, 7)) and not proactive.nudge_due({}, st, at(11, 8))
assert not proactive.nudge_due({}, st, at(17, 0))                               # 14:40 missed by 2h20: dropped
assert not proactive.nudge_due({}, st, at(17, 1))
assert proactive.nudge_due({}, st, at(19, 55)) and not proactive.nudge_due({}, st, at(21, 0))
off = Store()
assert proactive.nudge_plan({"proactive": {"checkins": [0, 0]}}, off, today)["at"] == []

# ---- saved notes and topic notes are check-in material too
a.store.db.execute("CREATE TABLE notes(id INTEGER PRIMARY KEY, text TEXT, ts REAL)")
a.store.db.execute("INSERT INTO notes(text, ts) VALUES ('My passport expires in 2028', ?)", (now,))
(tmp / "notes" / "it-course-notes.md").write_text("# IT course\n\n## Week 3: SQL joins\n")
c = {x[0]: x for x in proactive.nudge_candidates(a, today)}
assert c["note:1"][2] == "My passport expires in 2028" and "ref:it-course-notes:week 3: sql joins" in c
a.store.db.execute("INSERT INTO notes(text, ts) VALUES ('x@proton.me and password Abc123 are recorded', ?)", (now,))
a.store.db.execute("INSERT INTO notes(text, ts) VALUES ('Card 8600123412341234 for rent', ?)", (now,))
c = {x[0]: x for x in proactive.nudge_candidates(a, today)}
assert "note:2" not in c and "note:3" not in c                                  # secrets never become a check-in
# ---- "add LingoMatch to projects": a project file, never a task; an existing project is left alone
assert digest.project_add(a, "Lingo Match", "Language exchange app") == "new project: lingo-match"
assert (tmp / "projects" / "lingo-match.md").read_text() == "# Lingo Match: progress log\n\nLanguage exchange app\n"
assert digest.project_add(a, "SimpleQuizzer") == "simple-quizzer-bot is already one of your projects"
assert I("project_add") == "projects"
# ---- the main file (data/ideas.md) wins over its search copy: a hand edit shows at once
(tmp / "ideas.md").write_text("# Ideas\n\n### Edited by hand\n- **Status:** exploring\n- **Added:** 2026-12-20\n")
assert [t for t, _, _ in proactive._entries(a, "ideas")] == ["Edited by hand"]
(tmp / "ideas.md").unlink()
assert "LingoMatch" in [t for t, _, _ in proactive._entries(a, "ideas")]           # no main file: the copy
# ---- the pro check-ins: plain templates with buttons; Later brings it back in 3 days; Done closes the task
html, buttons = proactive.render(c["task:1"], today)
assert "You had to do this task:" in html and "Call Aziz" in html and "Don't forget about it." in html
assert [d for row in buttons for _, d in row] == ["nz:done", "nz:later"]
phd_c = ("phd:akva", "PhD position to apply for", "LLM-operatør", None, "deadline soon",
         {"ref": "norway 3", "date": "2027-01-03", "uni": "AKVA group", "link": "https://x"})
html, buttons = proactive.render(phd_c, today)
assert "You have to apply for LLM-operatør</b> (AKVA group)" in html and "3 Jan (in 12 days)" in html
assert [d for row in buttons for _, d in row] == ["nz:letter", "nz:applied", "nz:later"]
pi = ("pidea:simple-slides-bot:x", "idea for simple-slides-bot", "Finance sheets connection", None, "",
      {"project": "simple-slides-bot", "open": 1})
assert "You had this idea. Do you remember it?" in proactive.render(pi, today)[0]


class TG:
    def __init__(self):
        self.sent, self.buttons, self.edits = [], [], []

    def send_styled(self, title, sections=(), footer="", icon="", intro=""):
        self.sent.append((T.current_topic(), str(intro)))

    def send_buttons(self, html, buttons, chat_id=None):
        self.buttons.append((html, buttons))

    def edit_message(self, chat, mid, text):
        self.edits.append(text)


tg = TG()
a.store.kv.pop("nudge:seen", None)
proactive.pick_nudge = lambda agent: c["task:1"]
proactive.send_nudge(a, tg)
assert tg.sent[0][0] == "reminders" and "Call Aziz" in tg.sent[0][1]                  # the Reminders topic
data = tg.buttons[0][1][0][0][1]
assert data.startswith("nz:done:") and "Call Aziz" in tg.buttons[0][0]               # private, with buttons
assert proactive.nudge_button(a, tg, data, 1, 1) == "Done"
assert a.store.q("SELECT status FROM tasks WHERE title = 'Call Aziz'") == [("done",)]
later = data.replace("nz:done", "nz:later")
assert proactive.nudge_button(a, tg, later, 1, 1) == "Later" and "comes back in 3 days" in tg.edits[-1]
seen = json.loads(a.store.kv["nudge:seen"])
assert (datetime.date.today() - datetime.date.fromisoformat(seen["task:1"])).days == proactive.NUDGE_SEEN_DAYS - proactive.LATER_DAYS
print("all topic feature tests passed")
