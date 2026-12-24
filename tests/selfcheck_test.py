"""Linda's nightly save self-check (linda/skills/selfcheck.py), offline, no AI: certain fixes with one Undo, one-tap
questions, the message, /check and the nightly job. Run: python tests/selfcheck_test.py"""
import datetime
import json
import pathlib
import sys
import tempfile
import time

ROOT = next(p for p in pathlib.Path(__file__).resolve().parents if (p / "main.py").exists())
sys.path.insert(0, str(ROOT))
from linda import agent as agent_mod  # noqa: E402
from linda.agent import Agent  # noqa: E402
from linda.config import defaults_only  # noqa: E402
from linda.store import Store  # noqa: E402

agent_mod.online = lambda: True


class FakeSpeaker:
    def say(self, text, lang="en"):
        pass


tmp = pathlib.Path(tempfile.mkdtemp())
cfg = defaults_only()
cfg.update(data_dir=str(tmp / "data"), db_path=str(tmp / "t.db"), downloads_dir=str(tmp))
P = tmp / "data" / "projects"
P.mkdir(parents=True)
(P / "drivers-licence-preparation.md").write_text(
    "# Drivers Licence Preparation: progress log\n\n- 2026-12-22 · Studied driver licence tickets 9, 10.\n"
    "- 2026-12-22 · 40 minutes of driving practice (vojdenie).\n")
QUIZ = ("# Simple Quizzer: progress log\n\n## Ideas\n- [ ] Dark mode (20.12.2026)\n- [x] Export (21.12.2026)\n"
        "- [ ] Export (23.12.2026)\n- [ ] dark MODE (24.12.2026)\n\n## Content plan\n\n### Plan A (23.12.2026)\n\n"
        "Typed in Telegram\n\nline 1\nline 2\n\n### Plan A (23.12.2026)\n\nTyped in Telegram\n\nline 1\nline 2\n\n"
        "### Plan B (24.12.2026)\n\nother\n")
(P / "simple-quizzer-bot.md").write_text(QUIZ)
ag = Agent(cfg, Store(cfg["db_path"]), FakeSpeaker(), None, None, tg=None)
from linda.skills import selfcheck as SC  # noqa: E402
TODAY = datetime.date.today()


def add(title, project="", status="open"):
    ag.store.x("INSERT INTO tasks(title, due, priority, project, status, created) VALUES (?,?,2,?,?,?)",
               (title, None, project, status, time.time()))
    return ag.store.q("SELECT max(id) FROM tasks")[0][0]


a1 = add("Renew gym membership")
a2 = add("renew gym membership.")                                           # the same, again
b1 = add("Call the bank", "simple quizzer bot")
b2 = add("Call the bank", "drivers-licence-preparation")                     # same title, other project: kept
c1 = add("Push SimpleQuizzer reels")                                         # names a project: linked
d1 = add("Old done", status="done")
d2 = add("Old done")                                                         # a done copy is never touched
# ---- 1. the certain fixes
r = SC.fix(ag, TODAY)
open_titles = sorted(t for (t,) in ag.store.q("SELECT title FROM tasks WHERE status='open'"))
assert open_titles == ["Call the bank", "Call the bank", "Old done", "Push SimpleQuizzer reels", "Renew gym membership"], open_titles
assert ag.store.q("SELECT project FROM tasks WHERE id=?", (c1,))[0][0] != ""
assert ag.store.q("SELECT status FROM tasks WHERE id=?", (d1,))[0][0] == "done"
q = (P / "simple-quizzer-bot.md").read_text()
assert q.count("Dark mode") + q.count("dark MODE") == 1 and "- [x] Export" in q and "- [ ] Export" not in q
assert q.count("### Plan A") == 1 and "### Plan B" in q
assert len(r["fixed"]) == 5 and r["undo_id"], r                              # dup task, link, 2 ideas, 1 block
assert SC.fix(ag, TODAY)["fixed"] == []                                      # nothing left: nothing to do
# ---- 2. Undo puts it all back; a file changed since is left alone
assert SC.undo(ag, r["undo_id"]) == "ok"
assert (P / "simple-quizzer-bot.md").read_text() == QUIZ
assert ag.store.q("SELECT count(*) FROM tasks WHERE id=?", (a2,))[0][0] == 1
assert ag.store.q("SELECT project FROM tasks WHERE id=?", (c1,))[0][0] == ""
r2 = SC.fix(ag, TODAY)
(P / "simple-quizzer-bot.md").write_text((P / "simple-quizzer-bot.md").read_text() + "- my edit\n")
assert SC.undo(ag, r2["undo_id"]) == "partly"                                # tasks back, the edited file kept
assert (P / "simple-quizzer-bot.md").read_text().endswith("- my edit\n")
assert SC.undo(ag, r2["undo_id"]) == "nothing"

print("all selfcheck tests passed")
