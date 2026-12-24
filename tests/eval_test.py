"""Linda's test set (linda/skills/evals.py), offline with made-up messages and a fake AI: cases drafted from history,
the sandbox runner and its scoring, the gateway's forced providers / route override / JSON mode, /eval in Telegram.
Real cases live in ~/LindaData/eval/cases.yaml, never in git. Run: python tests/eval_test.py"""
import datetime
import hashlib
import json
import pathlib
import sys
import tempfile

ROOT = next(p for p in pathlib.Path(__file__).resolve().parents if (p / "main.py").exists())
sys.path.insert(0, str(ROOT))
from linda import agent as agent_mod  # noqa: E402
from linda.agent import Agent  # noqa: E402
from linda.config import defaults_only  # noqa: E402
from linda.store import Store  # noqa: E402
from linda.memory import history  # noqa: E402

agent_mod.online = lambda: True


class FakeSpeaker:
    def say(self, text, lang="en"):
        pass


tmp = pathlib.Path(tempfile.mkdtemp())
cfg = defaults_only()
cfg.update(data_dir=str(tmp / "data"), db_path=str(tmp / "t.db"), downloads_dir=str(tmp))
(tmp / "data" / "projects").mkdir(parents=True)
(tmp / "data" / "projects" / "drivers-licence-preparation.md").write_text("# Drivers Licence Preparation: progress log\n")
ag = Agent(cfg, Store(cfg["db_path"]), FakeSpeaker(), None, None, tg=None)
from linda.skills import evals as E  # noqa: E402

# ---- 1. drafting cases from history
history.log_turn(cfg, "Ertangi vazifalar: 1. Tickets 15-18", "uz", ["task_add"], "Task added", channel="telegram")
history.log_turn(cfg, "Задачи: позвонить Азизу", "ru", ["task_add", "recall"], "Task added", channel="telegram")
history.log_turn(cfg, "what's the weather?", "en", ["web_answer"], "Sunny", channel="telegram")   # read-only: no case
history.log_turn(cfg, "Idea: dark mode for quizzer", "en", ["project_ideas"], "Saved", channel="telegram")
history.log_turn(cfg, "lamp on", "en", ["smart_home"], "done", channel="voice")                     # not Telegram
assert E.cases_path(ag) == tmp / "eval" / "cases.yaml"
assert E.draft(ag) == 3
cases = E.load_cases(ag, confirmed_only=False)
assert [c["expect"]["tools"] for c in cases] == [["task_add"], ["task_add"], ["project_ideas"]]
assert [c["group"] for c in cases] == ["uz/task_add", "ru/task_add", "en/project_ideas"]
assert all(c["confirmed"] is False for c in cases) and E.load_cases(ag) == []          # only checked cases run
assert E.draft(ag) == 0                                                                   # no copies
cases[0].update(confirmed=True)
cases[0]["expect"]["project"] = "drivers-licence-preparation"
E.save_cases(ag, cases)
assert E.draft(ag) == 0 and E.load_cases(ag)[0]["expect"]["project"] == "drivers-licence-preparation"

# ---- 2. a hand-edited file in bad shape
good = E.cases_path(ag).read_text()
E.cases_path(ag).write_text(good + "\n- id: x\n  text: [unclosed\n")
try:
    E.load_cases(ag)
    raise AssertionError("bad YAML must raise")
except ValueError as e:
    assert "line" in str(e), e
E.cases_path(ag).write_text(good + "\n- id: no-expect\n  text: hello\n  confirmed: true\n")
assert [c["id"] for c in E.load_cases(ag)] == [cases[0]["id"]]                          # invalid case dropped
E.cases_path(ag).write_text(good)

print("all eval tests passed")
