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

# ---- 3. the questions, the message, the buttons
class TG:
    def __init__(self):
        self.out, self.edits = [], []

    def send(self, text):
        self.out.append((text, []))

    def send_buttons(self, html, rows, chat_id=None, here=False):
        self.out.append((html, rows))
        return 77

    def edit_message(self, chat_id, mid, html, buttons=None):
        self.edits.append((html, buttons))

    def topic_id(self, key):
        return None


SC.fix(ag, TODAY)
v = add("Vojdenie - 40 mins")                                                # fits the driving log: asked
inbox = P / ".inbox"
inbox.mkdir()
(inbox / "abc123").write_bytes(b"x")
old = time.time() - 2 * 86400
import os  # noqa: E402
os.utime(inbox / "abc123", (old, old))
ag.store.set("pf:abc123", json.dumps({"name": "notes.md", "text": "t", "a": {"tasks": []}, "at": old,
                                       "projects": []}))
PLAN_META = {"name": "your message", "text": "plan", "typed": True, "at": time.time() - 20 * 3600,
             "a": {"tasks": [{"title": "Reel 3", "due": str(TODAY + datetime.timedelta(days=5))}], "title": "Plan"},
             "saved": {"stem": "simple-quizzer-bot", "md": str(P / "simple-quizzer-bot.md"), "file": "",
                       "created": False, "before": ""}, "projects": []}
ag.store.set("pf:plan1", json.dumps(PLAN_META))
ag.store.set("pf:plan2", json.dumps({**PLAN_META, "tasks_made": [5]}))         # made already: no question
qs = SC.questions(ag, time.time())
kinds = sorted(q["key"].split(":")[0] for q in qs)
assert kinds == ["inbox", "link", "plan"], qs
tg = TG()
assert SC.run(ag, tg) is True
html, rows = tg.out[-1]
assert html.startswith("🧹 Daily check:") and "3 questions" in html and "Vojdenie" in html, html
assert len(rows) == 3 and all(r[0][1].startswith("sc:y:") and r[1][1].startswith("sc:n:") for r in rows), rows
by = {SC._q(ag, r[0][1][5:])["kind"]: r for r in rows}
SC.button(ag, tg, by["link"][0][1], 1, 77)
assert ag.store.q("SELECT project FROM tasks WHERE id=?", (v,))[0][0] != ""
assert len(tg.edits[-1][1]) == 2 and "✓" in tg.edits[-1][0]                     # that row gone, the rest stay
SC.button(ag, tg, by["plan"][0][1], 1, 77)
assert "Reel 3" in [t for (t,) in ag.store.q("SELECT title FROM tasks WHERE status='open'")]
assert json.loads(ag.store.get("pf:plan1"))["tasks_made"]
SC.button(ag, tg, by["inbox"][1][1], 1, 77)                                   # ✖: dismissed, file kept
assert (inbox / "abc123").exists() and tg.edits[-1][1] == []
n = len(tg.out)
assert SC.run(ag, tg) is False and len(tg.out) == n                           # asked once; clean: no message
# the fixes' Undo button
ag.store.x("INSERT INTO tasks(title, due, priority, project, status, created) VALUES ('Dup task', NULL, 2, '', 'open', 1)")
ag.store.x("INSERT INTO tasks(title, due, priority, project, status, created) VALUES ('Dup task', NULL, 2, '', 'open', 2)")
assert SC.run(ag, tg) is True
html, rows = tg.out[-1]
assert "fixed 1" in html and rows[-1][0][1].startswith("sc:u:")
SC.button(ag, tg, rows[-1][0][1], 1, 77)
assert ag.store.q("SELECT count(*) FROM tasks WHERE title='Dup task'")[0][0] == 2
# /check, the nightly job, the wiring
tg2 = TG()
SC.command(ag, tg2, "")
assert tg2.out and ("look right" in tg2.out[-1][0] or tg2.out[-1][0].startswith("🧹"))
ag.tg = tg2
assert SC.job(ag) is True
from linda import config as C, scheduler as S  # noqa: E402
assert S.JOB_ACTIONS["selfcheck"] == "selfcheck"
assert {"id": "selfcheck", "at": "00:45", "action": "selfcheck", "grace_h": 11} in C._fix_schedule([])
from linda.channels.telegram import common as CM, routing  # noqa: E402
assert "check" in CM._DESC and routing.on_telegram_button(ag, tg, "sc:n:zz", 1, 2) is not None
print("all selfcheck tests passed")
