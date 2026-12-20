"""'Yesterday' goes to yesterday; work on two projects goes to each project's log. Run: python tests/progress_dates_test.py"""
import datetime, pathlib, sys, tempfile
ROOT = next(p for p in pathlib.Path(__file__).resolve().parents if (p / "main.py").exists())
sys.path.insert(0, str(ROOT))
from linda import agent as agent_mod
from linda.agent import Agent
from linda.brain import Brain
from linda.config import defaults_only
from linda.store import Store

agent_mod.online = lambda: True
TODAY = datetime.date.today()
YDAY = TODAY - datetime.timedelta(days=1)


class FakeSpeaker:
    def __init__(self): self.said = []
    def say(self, text, lang="en"): self.said.append(text)


class FakeBrain:
    _call = Brain._call                                     # real tool call: Capture, so retries are possible
    def __init__(self, ag): self.agent, self.tool_log, self.read_only = ag, [], False


tmp = pathlib.Path(tempfile.mkdtemp())
cfg = defaults_only(); cfg["data_dir"] = str(tmp / "data"); cfg["db_path"] = str(tmp / "t.db"); cfg["downloads_dir"] = str(tmp)
pdir = tmp / "data" / "projects"; pdir.mkdir(parents=True)
for stem, title in (("simple-quizzer-bot", "simple quizzer bot"), ("simple-slides-bot", "simple slides bot"),
                    ("general", "General")):
    (pdir / f"{stem}.md").write_text(f"# {title}: progress log\n\n", encoding="utf-8")
from linda.memory import memory_files  # noqa: E402
memory_files.init(cfg)
ag = Agent(cfg, Store(cfg["db_path"]), FakeSpeaker(), None, None, tg=None)
b = FakeBrain(ag)
log = lambda stem: (pdir / f"{stem}.md").read_text()

# "General" but the sentence names one project: it goes to that project's log
b._call("log_progress", {"project": "General", "text": "Improved the SimpleQuizzer mini app with OTM ranking",
                         "no_matching_task": True}, "")
assert "OTM ranking" in log("simple-quizzer-bot") and "OTM ranking" not in log("general")

# one combined line about two projects: the model is told to split it, nothing is written
r = b._call("log_progress", {"project": "General", "text": "Improved SimpleQuizzer and SimpleSlides mini apps",
                             "no_matching_task": True}, "")
assert "once per project" in r and "mini apps" not in log("general") + log("simple-slides-bot"), r

# yesterday's work is dated yesterday
b._call("log_progress", {"project": "simple slides bot", "text": "Improved the Simple Slides mini app",
                         "date": "yesterday", "no_matching_task": True}, "")
assert f"- {YDAY} · Improved the Simple Slides mini app" in log("simple-slides-bot"), log("simple-slides-bot")
b._call("log_progress", {"project": "simple slides bot", "text": "Fixed the preview", "date": str(TODAY + datetime.timedelta(days=3)),
                         "no_matching_task": True}, "")
assert f"- {TODAY} · Fixed the preview" in log("simple-slides-bot")             # a future date is never used

# the journal: yesterday's evening goes into yesterday's file
b._call("journal_add", {"text": "Tandir Kabob with the family, amazing", "date": str(YDAY)}, "")
yfile = tmp / "data" / "journal" / f"{YDAY}.md"
assert yfile.exists() and "Tandir Kabob" in yfile.read_text() and "(added later)" in yfile.read_text()
assert not (tmp / "data" / "journal" / f"{TODAY}.md").exists()
b._call("journal_add", {"text": "Good day today"}, "")
assert "Good day today" in (tmp / "data" / "journal" / f"{TODAY}.md").read_text()
from linda.memory import reference  # noqa: E402
assert reference.where_saved(ag, "journal_add", {"date": str(YDAY)}).endswith(f"{YDAY}.md")

# practice yesterday: the reply says which day
r = b._call("practice_log", {"minutes": 30, "focus": "Alpacer - Idea 10", "date": "yesterday", "already_done": True}, "")
assert f"{YDAY:%d.%m.%Y}" in r, r
assert ag.store.db.execute("SELECT day FROM practice_logs ORDER BY rowid DESC LIMIT 1").fetchone()[0] == str(YDAY)
print("all progress/date tests passed")
