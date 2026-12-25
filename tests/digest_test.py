"""Long messages: plan -> save each item -> answer -> undo per item. Offline, fake LLM. Run: python tests/digest_test.py"""
import datetime, json, pathlib, sys, tempfile, time
ROOT = next(p for p in pathlib.Path(__file__).resolve().parents if (p / "main.py").exists())
sys.path.insert(0, str(ROOT))
from linda import agent as agent_mod
from linda.agent import Agent
from linda.brain import Brain
from linda.config import defaults_only
from linda.store import Store
from linda.skills import digest

agent_mod.online = lambda: True
TODAY = datetime.date.today()


class FakeSpeaker:
    def __init__(self): self.said = []
    def say(self, text, lang="en"): self.said.append(text)


class FakeTG:
    def __init__(self): self.out = []
    def send_styled(self, title, sections=(), footer="", icon="", intro=""):
        self.out.append({"title": title, "sections": sections, "footer": footer, "intro": intro})
    def send(self, text): self.out.append({"intro": text})


class FakeBrain:
    """The real Brain._call (Capture, safety, tool_log); a canned answer instead of the provider loop."""
    _call = Brain._call
    def __init__(self, ag): self.agent, self.providers, self.tool_log, self.read_only, self.extra_rules = ag, [1], [], False, ""
    def _agent_loop(self, text):
        self.seen = (text, self.read_only, self.extra_rules)
        self.agent.say("You have one call planned for tomorrow. Advice: book the gym first, it fits your goal.")
        return True


class StubFinance:
    """Enough of FinanceService for the long-message path."""
    def __init__(self): self.rows, self.undone = {}, []
    def parse(self, entry):
        from linda.business.finance import parse_message
        return parse_message(entry)
    def needs_confirmation(self, tx): return tx.sheet == "company"
    def add(self, tx, confirmed=False, source="", merge=None):
        tx.db_id, tx.row = len(self.rows) + 1, 10 + len(self.rows); self.rows[tx.db_id] = tx; return tx
    def undo_last(self, sheet=None, db_id=None): self.undone.append(db_id); return self.rows.pop(db_id)


tmp = pathlib.Path(tempfile.mkdtemp())
cfg = defaults_only(); cfg["data_dir"] = str(tmp / "data"); cfg["db_path"] = str(tmp / "t.db")
cfg["downloads_dir"] = str(tmp)
(tmp / "data").mkdir()
from linda.memory import memory_files  # noqa: E402
memory_files.init(cfg)
ag = Agent(cfg, Store(cfg["db_path"]), FakeSpeaker(), None, None, tg=None)
ag.brain, ag.finance = FakeBrain(ag), StubFinance()
from linda.business.finance_chat import FinanceChat  # noqa: E402
ag.finance_chat = FinanceChat(ag.finance)

# ---- small parts
assert digest.is_long("x" * 700) and digest.is_long("\n".join(["line one here"] * 8 + ["x" * 200]))
assert not digest.is_long("call Aziz tomorrow") and not digest.is_long("/notes " + "x" * 900)
WEEK = ("Weekly plan:\n\n• Open instagram profile for simple quizzer and push the videos of it.\n"
        "• Learn 16 tickets for prava (Oson prava 4-21 tickets)\n• Make 2 reels for uzbek europe\n"
        "• Improve Simple Quizzer - add new universities, badges and etc.\n• Vojdenie - 3 hours\n"
        "• Prep phds for Norway and apply 3 of them")
assert digest.is_long(WEEK) and digest.is_long("Today:\n1. call the bank about the card\n2. buy milk and bread\n"
                                                "3. send the invoice to the new client")
mon, sun = datetime.date(2026, 12, 21), datetime.date(2026, 12, 27)
assert digest.week_deadline(WEEK, mon) == sun and digest.week_deadline(WEEK, sun) == datetime.date(2027, 1, 3)
assert digest.week_deadline("План на неделю:\n- a", mon) == sun and digest.week_deadline("Bu hafta:\n- a", mon) == sun
assert digest.week_deadline("Today:\n- call the bank", mon) is None
assert digest.week_deadline("Ideas\nline\nline\nthis week I was tired", mon) is None   # only the heading counts
assert not digest.is_long("- 83000 taxi\n- 12000 coffee") and not digest.is_long("-83000 taxi\n-12000 coffee\n-5000 bus")
# a weekly plan with plain lines (no bullets) is a list too: it was answered as chat and lost its Sunday deadline
PLAIN = ("Weekly plan:\nVojdenie 3 hours driving\nChorshanba bollar bn yig'ilish - Vaucher\nClaude - travel skills "
         "install and check, finance skills check, create a video for instagram (a new historical niche)")
assert digest.is_long(PLAIN) and digest.is_long("Weekly plan:\nfinish the report")
assert not digest.is_long("Note: buy milk") and not digest.is_long("call Aziz tomorrow")
# any 2+ line message goes to the reader (the LLM decides what is in it); money lists and one-liners do not
assert digest.is_long("call the bank\nbuy milk and bread") and digest.is_long("Haftalik reja\nkitob o'qish")
assert not digest.is_long("83000 taxi\n12000 coffee") and not digest.is_long("ok\nthanks")
assert digest.week_end(mon) == sun and digest.week_end(sun) == datetime.date(2027, 1, 3)

# ---- a task keeps a project only when it fits
from linda.tools.tasks import _task_add  # noqa: E402
(tmp / "data" / "projects").mkdir(exist_ok=True)
(tmp / "data" / "projects" / "simple-quizzer-bot.md").write_text("# SimpleQuizzer: quiz bot for universities\n")
_task_add(ag, {"title": "Learn 16 tickets for prava", "project": "simple-quizzer-bot"}, "")
_task_add(ag, {"title": "Open instagram profile for simple quizzer", "project": ""}, "")
from linda.tools.tasks import _task_project  # noqa: E402
assert _task_project(ag, "Learn 16 tickets") == "", "prava task must not go to SimpleQuizzer"
assert _task_project(ag, "Open instagram profile") == "SimpleQuizzer"       # named in the title
assert digest.undo_command("undo 3") == [3] and digest.undo_command("undo 2, 5") == [2, 5]
assert digest.undo_command("undo all") == "all" and digest.undo_command("bekor qil hammasini") == "all"
assert digest.undo_command("undo") is None and digest.undo_command("undo the last task please") is None
assert digest._amount_in("-83000 taxi", "taksiga 83 000 berdim") and digest._amount_in("-1200000 x", "1.2 mln")
assert not digest._amount_in("-830000 taxi", "taksiga 83 000 berdim")       # an amount the user never wrote

LONG = ("Bugun ko'p ish qildim. Ertaga Aziz bilan uchrashishim kerak, soat 10da. Also I need to renew the gym "
        "membership. I feel tired but happy with the progress on the thesis. Idea: make a Telegram bot for "
        "driving theory. Taksiga 83 000 berdim. Kompaniyaga reklama uchun 500 000 to'ladim, company. "
        "Qancha vazifam bor? " + "Bu yerda yana uzun matn davom etadi. " * 15)
PLAN = {"items": [
    {"tool": "task_add", "args": {"title": "Meet Aziz at 10", "due": str(TODAY + datetime.timedelta(days=1))},
     "label": "Aziz bilan uchrashuv"},
    {"tool": "task_add", "args": {"title": "Renew gym membership"}, "label": "Gym membership"},
    {"tool": "journal_add", "args": {"text": "Tired but happy with the thesis progress"}, "label": "Feeling"},
    {"tool": "save_note", "args": {"file": "ideas", "text": "Telegram bot for driving theory"}, "label": "Idea: bot"},
    {"tool": "finance_entry", "args": {"entry": "-83000 taksi"}, "label": "Taksi 83 000"},
    {"tool": "finance_entry", "args": {"entry": "-500000 reklama company"}, "label": "Reklama 500 000"},
    {"tool": "finance_entry", "args": {"entry": "-9000000 invented"}, "label": "made up"},   # dropped: not in text
    {"tool": "mac", "args": {"action": "lock"}, "label": "not allowed"},                   # dropped: not a filing tool
    {"tool": "task_add", "args": {"title": "x", "telegram": True, "bogus": 1}, "label": ""},
], "questions": ["Qancha vazifam bor?"]}
from linda.channels.telegram import common  # noqa: E402
common.llm_text = lambda agent, system, user, temp=0.2, **kw: json.dumps(PLAN) if "file ONE long message" in system else ""

p = digest.plan(ag, LONG, lambda s, u: json.dumps(PLAN))
assert [i["tool"] for i in p["items"]] == ["task_add", "task_add", "journal_add", "save_note", "finance_entry",
                                           "finance_entry", "task_add"], p["items"]
assert p["items"][-1]["args"] == {"title": "x"} and p["items"][-1]["label"] == "x"    # unknown args stripped

tg = FakeTG()
PLAN["items"] = PLAN["items"][:6]
assert digest.handle(ag, tg, LONG)
card = tg.out[-1]
lines = card["sections"][0][1]
assert card["sections"][0][0] == "Saved 6 of 6", card
assert "Advice" in card["intro"] and "undo 3" in card["footer"] and "Company entries (1) wait" in card["footer"], card
assert ag.brain.seen[1] is True and "Qancha vazifam bor?" in ag.brain.seen[0]       # answered read-only
titles = [r[1] for r in ag.store.open_tasks()]
assert "Meet Aziz at 10" in titles and "Renew gym membership" in titles, titles
journal = (tmp / "data" / "journal" / f"{TODAY}.md").read_text()
assert "Tired but happy" in journal
assert "Telegram bot for driving theory" in (tmp / "data" / "ideas.md").read_text()
assert len(ag.finance.rows) == 1 and "row 10" in lines[4], lines                        # personal: written
assert isinstance(ag.finance_chat.pending[0], list) and ag.finance_chat.pending[0][0].sheet == "company"

# ---- undo one item, then the rest
assert "↩️ Feeling" in "\n".join(digest.undo(ag, [3]))
assert "Tired but happy" not in (tmp / "data" / "journal" / f"{TODAY}.md").read_text() \
    if (tmp / "data" / "journal" / f"{TODAY}.md").exists() else True
assert "already undone" in digest.undo(ag, [3])[0]
out = digest.undo(ag, "all")
assert any("Gym membership" in x for x in out) and any("Taksi" in x for x in out), out
assert not [r for r in ag.store.open_tasks() if r[1] in ("Meet Aziz at 10", "Renew gym membership")]
ideas = tmp / "data" / "ideas.md"                                                           # created by item 4: removed
assert not ideas.exists() or "Telegram bot for driving theory" not in ideas.read_text()
assert ag.finance.undone == [1] and not ag.finance.rows
assert any("nothing was saved" in x or "Reklama" in x for x in out)                       # held entry: nothing yet
r = ag.finance_chat.handle("yes")                                                           # one yes writes the batch
assert "Reklama" in r and len(ag.finance.rows) == 1, r

# ---- a weekly plan: its tasks get this Sunday, /tasks shows them as "this week"
from linda.tools.tasks import task_groups  # noqa: E402
PLAN["items"] = [{"tool": "task_add", "args": {"title": "Make 2 reels for uzbek europe"}, "label": "Reels"},
                 {"tool": "task_add", "args": {"title": "Prep phds for Norway", "due": "2027-01-15"}, "label": "PhD"}]
PLAN["questions"] = []
PLAN["week_plan"] = True                     # the reader says it is a weekly plan, whatever the wording
assert digest.handle(ag, FakeTG(), "Things for these days:\n• Make 2 reels for uzbek europe\n• Prep phds for Norway")
assert str({r[1]: r[2] for r in ag.store.open_tasks()}["Make 2 reels for uzbek europe"])[:10] == str(digest.week_end())
ag.store.x("DELETE FROM tasks")
PLAN["week_plan"] = False                    # the reader forgot: the plain "Weekly plan" heading still counts
assert digest.handle(ag, FakeTG(), WEEK)
week_end = digest.week_deadline(WEEK)
due = {r[1]: r[2] for r in ag.store.open_tasks()}
assert str(due["Make 2 reels for uzbek europe"])[:10] == str(week_end), due
assert str(due["Prep phds for Norway"])[:10] == "2027-01-15"                 # its own date wins
heads = [h for h, ls in task_groups(ag) if any("Make 2 reels" in t for t, _ in ls)]
assert heads and str(week_end.strftime("%d.%m.%Y")) in heads[0], heads
assert "this week" in heads[0] or week_end == datetime.date.today() + datetime.timedelta(days=1) \
    or datetime.date.today().weekday() == 6, heads

# ---- an LLM that finds nothing: the normal flow takes the message
common.llm_text = lambda agent, system, user, temp=0.2, **kw: '{"items": [], "questions": []}'
assert digest.handle(ag, FakeTG(), LONG) is False
common.llm_text = lambda agent, system, user, temp=0.2, **kw: ""
assert digest.handle(ag, FakeTG(), LONG) is False

# ---- Telegram splits a long message: parts are joined
got = []
part1, part2 = "a" * 4000, "b" * 4000
assert digest.join_parts(part1, got.append) is None and digest.join_parts(part2, got.append) is None
assert digest.join_parts("tail", got.append) == f"{part1}\n{part2}\ntail" and not got
assert digest.join_parts("c" * 4000, got.append, wait=0.2) is None
time.sleep(0.5)
assert got == ["c" * 4000], got                                                             # no more parts: flushed
assert digest.join_parts("short", got.append) == "short"

# ---- a copied /ideas list + "done": the ideas are ticked, never added a second time
F = "Add connection with my finance sheets with the payments. it will be auto updated in my finance sheets"
pf = digest.project_file(ag, "simple-quizzer-bot")
pf.parent.mkdir(parents=True, exist_ok=True)
pf.write_text(f"# Simple Quizzer\n\n## Ideas\n- [ ] {F} (22.12.2026)\n- 2026-12-23 · Opened Instagram\n"
              f"- [ ] {F} (23.12.2026)\n- [ ] Dark mode (20.12.2026)\n\n## Log\nx\n")
COPIED = f"🚀 simple-quizzer-bot (1 open)\n• {F}\n🚀 simple-slides-bot (1 open)\n• {F}\n\ndone"
IDEAS = {"items": [{"tool": "project_ideas", "args": {"project": p, "ideas": [{"text": F, "done": False}]},
                    "label": "Idea"} for p in ("simple-quizzer-bot", "simple-slides-bot")]}
got = digest.plan(ag, COPIED, lambda s, u: json.dumps(IDEAS))                   # the reader missed the "done"
assert all(i["done"] for it in got["items"] for i in it["args"]["ideas"])
assert not digest.DONE_TAIL.search("Make it done\nAdd dark mode") and digest.DONE_TAIL.search("a\nb\n\nDone ✅")
r = digest.project_ideas(ag, "simple-quizzer-bot", [{"text": F, "done": True}])
body = pf.read_text()
assert r == "1 marked done in simple-quizzer-bot, counted as done tasks", r
done_rows = ag.store.q("SELECT title, status, done_ts FROM tasks WHERE title=?", (F,))
assert len(done_rows) == 1 and done_rows[0][1] == "done"                          # the week's report counts it
from linda.skills import weekly_report  # noqa: E402
assert F in weekly_report.tasks(ag.store, TODAY - datetime.timedelta(days=6), TODAY)["done"]
assert digest.project_ideas(ag, "simple-quizzer-bot", [{"text": F, "done": True}]).startswith("already in")
assert len(ag.store.q("SELECT 1 FROM tasks WHERE title=?", (F,))) == 1           # ticked again: no second task
assert body.count(f"- [x] {F}") == 2 and "- [ ] Dark mode" in body and "## Log\nx" in body   # both copies ticked
r = digest.project_ideas(ag, "simple-quizzer-bot", [{"text": "dark MODE", "done": False}])
assert r == "already in simple-quizzer-bot: nothing new" and pf.read_text() == body             # nothing new: unchanged
r = digest.project_ideas(ag, "simple-quizzer-bot", [{"text": "Dark mode", "done": False}, {"text": "Export", "done": False}])
assert r == "1 ideas in simple-quizzer-bot, 1 already there", r
assert pf.read_text().count("Dark mode") == 1 and "- [ ] Export" in pf.read_text()
# ---- an idea marked done closes its open task (not a second, done copy)
ag.store.add_task("Add payme payments", None, project="simple-quizzer-bot")
digest.project_ideas(ag, "simple-quizzer-bot", [{"text": "Add Payme payments", "done": False}])
digest.project_ideas(ag, "simple-quizzer-bot", [{"text": "Add Payme payments", "done": True}])
rows = ag.store.q("SELECT status FROM tasks WHERE lower(title) LIKE 'add payme payments'")
assert rows == [("done",)], rows
r = digest.project_ideas(ag, "simple-quizzer-bot", [{"text": "Share button", "done": True}])   # new and done at once
assert r.endswith("counted as done tasks") and ag.store.q("SELECT status FROM tasks WHERE title='Share button'") == [("done",)]

# ---- a short task under the driving licence keeps its project (one shared word is enough for a short title)
from linda.tools import tasks as TT  # noqa: E402
dl = digest.project_file(ag, "drivers-licence-preparation")
dl.write_text("# Drivers Licence Preparation: progress log\n\n- 2026-12-22 · Studied driver licence tickets 9, 10.\n"
              "- 2026-12-22 · 40 minutes of driving practice (vojdenie).\n")
assert TT._belongs(ag, "drivers-licence-preparation", "Tickets - 15, 16, 17, 18")
assert TT._belongs(ag, "drivers-licence-preparation", "Vojdenie - 40 mins")
assert not TT._belongs(ag, "drivers-licence-preparation", "PhD - apply 2 positions")
assert not TT._belongs(ag, "drivers-licence-preparation", "Buy a new laptop bag")
# ---- the same idea done in two products: a done task in each
G2 = "Hook payments to the finance sheet"
digest.project_ideas(ag, "simple-slides-bot", [{"text": G2, "done": True}])
digest.project_ideas(ag, "simple-quizzer-bot", [{"text": G2, "done": True}])
assert len(ag.store.q("SELECT 1 FROM tasks WHERE title=? AND status='done'", (G2,))) == 2
# a log_progress the reader left without its text: one short call writes that day's sentence (never an empty save)
MSG = "23.12.2026 and 22.12.2026 also had 45 mins each vojdenie. Save it as well"
NOTEXT = {"items": [{"tool": "log_progress", "args": {"date": "2026-12-23", "project": "drivers-licence-preparation",
                                                      "no_matching_task": True}},
                    {"tool": "log_progress", "args": {"date": "2026-12-22", "project": "drivers-licence-preparation",
                                                      "no_matching_task": True}}]}


def reader(s, u):
    if "ONE short English sentence" in s:
        return "45 minutes of driving practice (vojdenie)."
    return json.dumps(NOTEXT)


got = digest.plan(ag, MSG, reader)
assert [it["args"]["text"] for it in got["items"]] == ["45 minutes of driving practice (vojdenie)."] * 2, got
got = digest.plan(ag, MSG, lambda s, u: json.dumps(NOTEXT) if "ONE short" not in s else "")   # no answer: his words
assert got["items"][0]["args"]["text"].startswith("23.12.2026 and 22.12.2026 also had 45 mins"), got
print("all digest tests passed")
