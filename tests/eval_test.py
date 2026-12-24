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

print("all eval tests passed")
