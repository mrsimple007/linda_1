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
assert r == "2 ideas in simple-slides-bot (1 done)", r
t = (tmp / "projects" / "simple-slides-bot.md").read_text()
d = f"{datetime.date.today():%d.%m.%Y}"
assert "## Progress\n- 2026-12-20 · mini app" in t
assert f"## Ideas\n- [x] Make 16:9 the ppts ({d})\n- [ ] Add hamyon api for the payment integration ({d})\n" in t, t
digest.project_ideas(a, "simple-slides-bot", [{"text": "Lesson plan to presentation", "done": False}])
t = (tmp / "projects" / "simple-slides-bot.md").read_text()
assert t.count("## Ideas") == 1 and t.index("Add hamyon") < t.index("Lesson plan to presentation")

# ---- topics for saved things
I = T.item_topic
assert I("song_status") == "music" and I("project_ideas") == "projects"
assert I("task_add", {"title": "Learn Alpacer - Idea 10 on piano", "project": "Linda"}) == "music"
assert I("task_add", {"title": "Push the reels", "project": "simple quizzer bot"}) == "projects"
assert I("task_add", {"title": "Learn 16 tickets", "project": "drivers-licence-preparation"}) == "reminders"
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
print("all topic feature tests passed")
