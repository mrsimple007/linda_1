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

assert E.draft(ag, limit=0) == 0
history.log_turn(cfg, "Kitob o'qish 20 bet ertaga", "uz", ["task_add"], "ok", channel="telegram")
history.log_turn(cfg, "Ertaga sport zal 1 soat", "uz", ["task_add"], "ok", channel="telegram")
assert E.draft(ag, limit=2) == 2                                                          # the limit is what it says

# ---- 3. the sandbox runner and its rules
from linda.channels.telegram import common, understand  # noqa: E402
from linda.memory import memory_files  # noqa: E402
memory_files.init(cfg)
PLAN = {"items": [], "questions": [], "act": []}
common.llm_text = lambda agent, system, user, temp=0.2, **kw: json.dumps(PLAN) if "file ONE long message" in system else ""


def tree_hash(root):
    h = hashlib.sha1()
    for p in sorted(pathlib.Path(root).rglob("*")):
        if p.is_file():
            h.update(p.name.encode() + p.read_bytes())
    return h.hexdigest()


ag.providers = ["fake-provider"]                                                          # the live chain, shared
real_db, real_data = hashlib.sha1(pathlib.Path(cfg["db_path"]).read_bytes()).hexdigest(), tree_hash(cfg["data_dir"])
ok_case = {"id": "t1", "text": "Ertangi vazifalar:\n1. Tickets 15-18\n2. Vojdenie 40 min", "here": "projects",
           "group": "uz/task_add", "confirmed": True,
           "expect": {"tools": ["task_add"], "not_tools": ["project_ideas"], "project": "drivers-licence-preparation",
                      "args": {"title": "Tickets"}}}
PLAN.update(items=[{"tool": "task_add", "args": {"title": "Tickets 15-18", "project": "drivers-licence-preparation",
                                                  "due": "2027-01-02"}, "label": "Tickets"}])
with E.sandbox(ag) as sb:
    r = E.run_case(sb, ok_case)
    assert r["passed"], r
    PLAN.update(items=[{"tool": "task_add", "args": {"title": "Tickets 15-18", "due": "2027-01-02"}, "label": "T"}])
    r = E.run_case(sb, dict(ok_case, id="t2", text=ok_case["text"] + " "))
    assert not r["passed"] and "project" in r["why"], r
    PLAN.update(items=[{"tool": "project_ideas", "args": {"project": "drivers-licence-preparation",
                                                         "ideas": [{"text": "x", "done": False}]}, "label": "I"}])
    r = E.run_case(sb, dict(ok_case, id="t3", text="other text 3"))
    assert not r["passed"] and "project_ideas" in r["why"], r
    import linda.tools as LT                                                              # noqa: E402
    ran = []
    real_exec, LT.execute = LT.execute, lambda *a, **k: ran.append(a[1])
    sb.brain.tool_log = []
    assert sb.brain._call("smart_home", {"device": "lamp"}, "lamp on") == "done (sandbox: not run)"
    sb.brain._call("task_add", {"title": "x"}, "x")
    LT.execute = real_exec
    assert ran == ["task_add"] and [n for n, _, _ in sb.brain.tool_log] == ["smart_home", "task_add"]   # lamp: recorded, never run
    r = E.run_case(sb, dict(ok_case, id="t5", text="x5", expect={"tools": ["task_add"], "project": "gone-project"}))
    assert r.get("stale"), r
assert hashlib.sha1(pathlib.Path(cfg["db_path"]).read_bytes()).hexdigest() == real_db    # the real data untouched
assert tree_hash(cfg["data_dir"]) == real_data
assert memory_files._dir == pathlib.Path(cfg["data_dir"])                                  # the global put back
# ---- 4. a whole run and its score line; the live agent's state is never touched
ag._digest = {"marker": 1}
PLAN.update(items=[{"tool": "task_add", "args": {"title": "Tickets 15-18", "project": "drivers-licence-preparation",
                                                  "due": "2027-01-02"}, "label": "Tickets"}])
res = E.run(ag, [ok_case, dict(ok_case, id="t9", text="y", group="en/task_add", expect={"tools": ["project_add"]}),
                 dict(ok_case, id="t10", text="z", expect={"tools": ["task_add"], "project": "gone-project"})])
assert (res["total"], res["passed"]) == (2, 1) and res["by_group"] == {"uz/task_add": [1, 1], "en/task_add": [0, 1]}
assert [f["id"] for f in res["failures"]] == ["t9"] and [s["id"] for s in res["stale"]] == ["t10"]
assert E.score_line(res) == "1/2 right · worst: en/task_add 0/1 · 1 stale case", E.score_line(res)
assert ag._digest == {"marker": 1}

# ---- 5. /eval in Telegram
class TG:
    def __init__(self):
        self.out, self.edits = [], []

    def send(self, text):
        self.out.append((text, []))

    def send_buttons(self, html, rows, chat_id=None, here=False):
        self.out.append((html, rows))
        return 1

    def edit_message(self, chat_id, mid, html, buttons=None):
        self.edits.append((html, buttons))


E._spawn = lambda fn: fn()                                                                   # no thread in the test
empty = Agent({**cfg, "data_dir": str(tmp / "empty" / "data")}, ag.store, FakeSpeaker(), None, None, tg=None)
(tmp / "empty" / "data").mkdir(parents=True)
tg = TG()
E.command(empty, tg, "")
assert "No checked cases yet" in tg.out[-1][0] and "/eval draft" in tg.out[-1][0]
E.command(ag, tg, "")
html, rows = tg.out[-1]
n_ok = len(E.load_cases(ag))
assert f"runs {n_ok} cases" in html and "AI calls" in html and rows == [[("▶️ Run", "ev:g")]]
E.button(ag, tg, "ev:g", 1, 2)
assert tg.out[-1][0].startswith("🧪 Test set: ") and "right" in tg.out[-1][0]
last = json.loads(ag.store.get("eval:last"))
assert last["date"] == str(datetime.date.today()) and "right" in last["line"]
E.command(ag, tg, "draft")
assert "cases.yaml" in tg.out[-1][0]
E.cases_path(ag).write_text("- id: x\n  text: [bad\n")
E.command(ag, tg, "")
assert "line" in tg.out[-1][0]                                                             # says where the file is broken
E.save_cases(ag, cases)

# ---- 6. /eval models: one score per free model, and the best order applied
class Prov:
    def __init__(self, name, model):
        self.name, self.model, self.base_url, self.enabled = name, model, "https://x/", True

    def ready(self):
        return True


ag.providers = [Prov("gemini-1", "flash"), Prov("gemini-2", "flash"), Prov("groq", "oss"), Prov("openrouter-1", "big:free")]
groups = E.model_groups(ag)
assert groups == [["gemini-1", "gemini-2"], ["groq"], ["openrouter-1"]], groups
scores = {"gemini-1": 1, "groq": 0, "openrouter-1": 1}
_real_run = E.run
E.run = (lambda real: (lambda agent, cases=None, force=None:
                       {"total": 2, "passed": scores[force[0]] + (1 if force[0] != "groq" else 0), "by_group": {},
                        "failures": [], "stale": [], "calls": 2}))(E.run)
E.command(ag, tg, "models")
html, rows = tg.out[-1]
assert "3 models" in html and "OpenRouter" in html and rows == [[("▶️ Compare", "ev:m"), ("▶️ Without OpenRouter", "ev:n")]]
E.button(ag, tg, "ev:m", 1, 2)
html, rows = tg.out[-1]
assert html.splitlines()[1].startswith("1. gemini-1") and "groq 0/2" in html, html
assert rows == [[("✅ Use this order", "ev:r")]]
E.button(ag, tg, "ev:r", 1, 2)
assert json.loads(ag.store.get("llm:route:reader")) == ["gemini-1", "gemini-2", "groq", "openrouter-1"]   # OpenRouter last
E.run = _real_run
# ---- 7. wired in: the Sunday job, the weekly report, the commands
from linda import config as C, scheduler as S  # noqa: E402
assert S.JOB_ACTIONS["eval"] == "eval"
assert {"id": "eval", "at": "18:00", "action": "eval", "days": ["sun"], "grace_h": 6} in C._fix_schedule([])
ag.store.set("eval:last", json.dumps({"date": str(datetime.date.today()), "line": "5/6 right"}))
from linda.skills import weekly_report  # noqa: E402
secs = dict(weekly_report.sections(ag, datetime.date.today() - datetime.timedelta(days=6), datetime.date.today()))
assert "🧪 Test set: 5/6 right" in secs["🧠 Learning"]
from linda.channels.telegram import common as CM, routing  # noqa: E402
assert "eval" in CM._DESC and routing.on_telegram_button(ag, tg, "ev:r", 1, 2) is not None

# ---- 8. fixes from the review
import threading  # noqa: E402
import time as _t  # noqa: E402
ag.providers = ["fake-provider"]
# I1: the Sunday job never blocks the scheduler: it starts the run in the background and returns
spawned = []
E._spawn = lambda fn: spawned.append(fn)
assert E.job(ag) is True and len(spawned) == 1
E._spawn = lambda fn: fn()
# I6: only tools known to be safe run in the sandbox; anything else (chess, lamp, new tools) is recorded
assert "task_add" in E.SAFE and "chess" not in E.SAFE and "smart_home" not in E.SAFE
import linda.tools as LT  # noqa: E402
with E.sandbox(ag) as sb:
    ran, real_exec = [], LT.execute
    LT.execute = lambda *a, **k: ran.append(a[1])
    for name in ("chess", "chess_coach", "some_new_tool", "save_note"):
        sb.brain._call(name, {"text": "x", "file": "ideas"}, "x")
    LT.execute = real_exec
    assert ran == ["save_note"], ran
    # I4: nothing carries over from one case to the next
    sb.brain.history = [("user", "old"), ("model", "old")]
    sb.pending_actions = [("risky", {})]
    sb.lang = "ru"
    PLAN.update(items=[{"tool": "task_add", "args": {"title": "Tickets 15-18", "project": "drivers-licence-preparation",
                                                      "due": "2027-01-02"}, "label": "Tickets"}])
    seen_state = []
    real_handle = understand.handle
    understand.handle = lambda a, *x, **k: seen_state.append((list(a.brain.history), list(a.pending_actions or []), a.lang)) or real_handle(a, *x, **k)
    E.run_case(sb, dict(ok_case, id="s1", text="state check"))
    understand.handle = real_handle
    assert seen_state == [([], [], "en")], seen_state
    # I5: no answer from a busy model is not scored as a wrong answer
    common.llm_text = lambda agent, system, user, temp=0.2, **kw: ""                       # every model busy
    r = E.run_case(sb, dict(ok_case, id="s2", text="busy check"))
    assert r.get("no_answer") and not r["passed"], r
    common.llm_text = lambda agent, system, user, temp=0.2, **kw: json.dumps(PLAN) if "file ONE long message" in system else ""
# I3: the sandbox's memory folder is for its own thread only: a real save meanwhile lands in the real folder
real_dir = memory_files._dir
inside = threading.Event()
release = threading.Event()
def hold():                                                                                  # noqa: E306
    with E.sandbox(ag) as sb2, E._isolated(sb2):
        inside.set()
        release.wait(5)
th = threading.Thread(target=hold)
th.start()
inside.wait(5)
assert memory_files._path("ideas").parent == real_dir                                        # another thread: real
release.set()
th.join()
assert memory_files._dir == real_dir
# I2: an eval waits between cases while a real message is waiting for its turn
from linda.channels.telegram import routing  # noqa: E402
done = []
routing.REAL_WAITING.add()
t2 = threading.Thread(target=lambda: done.append(E.run(ag, [ok_case])))
t2.start()
_t.sleep(0.8)
assert not done                                                                              # held back
routing.REAL_WAITING.done()
t2.join(20)
assert done and done[0]["total"] == 1
# I5: in a model comparison the chat loop uses the same forced models too
with E.sandbox(ag, force=["fake-provider"]) as sb3:
    assert sb3.brain.providers == ["fake-provider"]
# I7: OpenRouter can be left out of a comparison, and never goes first by itself when an order is applied
class Prov:                                                                                  # noqa: E306
    def __init__(self, name, model):
        self.name, self.model, self.base_url, self.enabled = name, model, "https://x/", True
ag.providers = [Prov("gemini-1", "flash"), Prov("groq", "oss"), Prov("openrouter-1", "big:free")]
tg = TG()
E.command(ag, tg, "models")
assert tg.out[-1][1] == [[("▶️ Compare", "ev:m"), ("▶️ Without OpenRouter", "ev:n")]], tg.out[-1][1]
assert [g[0] for g in E.model_groups(ag, openrouter=False)] == ["gemini-1", "groq"]
ag.store.set("eval:order", json.dumps(["openrouter-1", "gemini-1", "groq"]))
E.button(ag, tg, "ev:r", 1, 2)
assert json.loads(ag.store.get("llm:route:reader")) == ["gemini-1", "groq", "openrouter-1"]
assert "OpenRouter" in tg.edits[-1][0]

print("all eval tests passed")
