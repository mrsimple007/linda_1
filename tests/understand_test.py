"""The one message path (linda/channels/telegram/understand.py), offline with a fake AI:
questions skip the reader, filed items are saved once, the rest goes to the agent loop told what is saved, one card,
the topic of what was saved, undo for the whole message. Run: python tests/understand_test.py"""
import json
import pathlib
import sys
import tempfile

ROOT = next(p for p in pathlib.Path(__file__).resolve().parents if (p / "main.py").exists())
sys.path.insert(0, str(ROOT))
from linda import agent as agent_mod  # noqa: E402
from linda.agent import Agent  # noqa: E402
from linda.brain import Brain  # noqa: E402
from linda.config import defaults_only  # noqa: E402
from linda.store import Store  # noqa: E402
from linda.channels.telegram import common, understand  # noqa: E402
from linda.channels.telegram import telegram as T  # noqa: E402
from linda.skills import digest  # noqa: E402

agent_mod.online = lambda: True


class FakeSpeaker:
    def say(self, text, lang="en"):
        pass


class FakeTG:
    def __init__(self):
        self.out = []

    def send_styled(self, title, sections=(), footer="", icon="", intro=""):
        self.out.append({"title": title, "sections": sections, "footer": footer, "intro": intro,
                         "topic": T.current_topic()})

    def send(self, text):
        self.out.append({"intro": text, "topic": T.current_topic()})


class FakeBrain:
    """The real Brain._call (tools, safety, tool_log); the agent loop answers with a canned line and records what it
    was asked, and can call one tool when told to."""
    _call = Brain._call

    def __init__(self, ag):
        self.agent, self.providers, self.tool_log, self.read_only, self.extra_rules = ag, [1], [], False, ""
        self.history, self.cfg, self.calls, self.act = [], ag.cfg, [], None

    def _agent_loop(self, text):
        self.calls.append((text, self.read_only))
        if self.act:
            self._call(*self.act, text)
        self.agent.say("Here is the answer.")
        return True


tmp = pathlib.Path(tempfile.mkdtemp())
cfg = defaults_only()
cfg.update(data_dir=str(tmp / "data"), db_path=str(tmp / "t.db"), downloads_dir=str(tmp))
(tmp / "data").mkdir()
from linda.memory import memory_files  # noqa: E402
memory_files.init(cfg)
ag = Agent(cfg, Store(cfg["db_path"]), FakeSpeaker(), None, None, tg=None)
ag.brain = FakeBrain(ag)
PLAN = {"items": [], "questions": [], "act": []}
planned = []


def fake_llm(agent, system, user, temp=0.2, **kw):
    if "file ONE long message" in system:
        planned.append(user)
        return json.dumps(PLAN)
    return ""


common.llm_text = fake_llm

# ---- 1. a plain question: no reader call, the agent loop gets the message itself, read-only
assert understand.direct("what projects do i have?") and understand.direct("salom")
assert understand.direct("Qancha vazifam bor") and not understand.direct("call Aziz tomorrow")
assert not understand.direct("what about piano?", here="music")                  # in a filing topic: filed
assert not understand.direct("line one\nline two?")
assert not understand.direct("Renew the gym membership. How many tasks do I have?")   # files AND asks
tg = FakeTG()
assert understand.handle(ag, tg, "what projects do i have?")
assert planned == [] and ag.brain.calls[-1] == ("what projects do i have?", True)
assert tg.out[-1]["intro"] == "Here is the answer." and tg.out[-1]["topic"] is None

# ---- 2. a one-liner that files something: saved once, no agent loop needed, one card in the topic of the item
PLAN.update(items=[{"tool": "practice_log", "args": {"minutes": 20, "song": "Idea 10", "already_done": True}, "label": "Idea 10, 20 min"}])
n_calls = len(ag.brain.calls)
tg = FakeTG()
assert understand.handle(ag, tg, "Today I practiced Idea 10 for 20 mins on piano")
assert len(ag.brain.calls) == n_calls                                            # nothing left to answer
card = tg.out[-1]
assert card["topic"] == "music" and card["sections"][0][0] == "Saved 1 of 1", card
assert "undo" in card["footer"]

# ---- 3. a message that files AND asks / acts: the loop gets only the rest, told what is already saved
PLAN.update(items=[{"tool": "task_add", "args": {"title": "Renew gym membership"}, "label": "Gym membership"}],
            questions=["How many tasks do I have?"], act=[])
tg = FakeTG()
assert understand.handle(ag, tg, "Renew the gym membership. How many tasks do I have?")
prompt, ro = ag.brain.calls[-1]
assert "ALREADY SAVED" in prompt and "- Gym membership" in prompt and "How many tasks do I have?" in prompt and ro
card = tg.out[-1]
assert card["intro"] == "Here is the answer." and card["topic"] == "tasks"
assert any("Gym membership" in x for x in card["sections"][0][1])
assert [r[1] for r in ag.store.open_tasks()].count("Renew gym membership") == 1   # saved once

# ---- 4. a request to act is not read-only; what the loop saves shows on the card too
PLAN.update(items=[], questions=[], act=["write a birthday greeting for Siroj"])
tg = FakeTG()
assert understand.handle(ag, tg, "write a birthday greeting for Siroj")
assert ag.brain.calls[-1][1] is False                                            # it may act

# ---- 5. nothing to file and nothing asked (chit-chat the reader skipped): the loop replies
PLAN.update(items=[], questions=[], act=[])
tg = FakeTG()
assert understand.handle(ag, tg, "it was a long day, the weather is cold today")
assert tg.out[-1]["intro"] == "Here is the answer."

# ---- 6. undo still works for what the reader saved
PLAN.update(items=[{"tool": "task_add", "args": {"title": "Call the bank"}, "label": "Call the bank"},
                   {"tool": "task_add", "args": {"title": "Buy milk"}, "label": "Buy milk"}], questions=[], act=[])
assert understand.handle(ag, FakeTG(), "call the bank\nbuy milk")
assert "Buy milk" in [r[1] for r in ag.store.open_tasks()]
out = digest.undo(ag, [2])
assert "Buy milk" not in [r[1] for r in ag.store.open_tasks()] and "Call the bank" in [r[1] for r in ag.store.open_tasks()], out

# ---- 7. every model busy (no JSON): nothing half-done; the message waits and is retried, the answer comes later
import json, time  # noqa: E401,E402
common.llm_text = lambda agent, system, user, temp=0.2, **kw: ""
tg = FakeTG()
n = len(ag.brain.calls)
assert understand.handle(ag, tg, "call Aziz tomorrow")
assert len(ag.brain.calls) == n and "busy right now" in str(tg.out[-1]["intro"])          # not sent to the loop
assert json.loads(ag.store.get("understand:queue"))[0]["text"] == "call Aziz tomorrow"
assert understand.retry(ag, tg, now=time.time() + 200) == 0                              # still busy: kept
common.llm_text = fake_llm
PLAN.update(items=[{"tool": "task_add", "args": {"title": "Call Aziz"}, "label": "Call Aziz"}], questions=[], act=[])
assert understand.retry(ag, tg, now=time.time() + 500) == 1                              # the AI is back: done
assert "Call Aziz" in [r[1] for r in ag.store.open_tasks()] and json.loads(ag.store.get("understand:queue")) == []
common.llm_text = lambda agent, system, user, temp=0.2, **kw: ""

common.llm_text = fake_llm
# ---- 8. the weekly plan rule still applies (undated tasks: this Sunday)
common.llm_text = fake_llm
PLAN.update(items=[{"tool": "task_add", "args": {"title": "Vojdenie 3 hours"}, "label": "Vojdenie"}],
            questions=[], act=[], week_plan=True)
assert understand.handle(ag, FakeTG(), "Weekly plan:\nVojdenie 3 hours")
due = [r[2] for r in ag.store.open_tasks() if r[1] == "Vojdenie 3 hours"][0]
assert due == str(digest.week_end()), due
# ---- a tool that asks for a second look ("error: ... call task_done ..."): the agent loop handles that item
PLAN.update(items=[{"tool": "log_progress", "args": {"text": "Studied tickets 4-8", "project": "General"},
                    "label": "Tickets 4-8"}], questions=[], act=[], week_plan=False)
ag.brain.calls.clear()
tg = FakeTG()
assert understand.handle(ag, tg, "On monday I studied tickets 4,5,6,7,8 for the driving licence")
prompt, ro = ag.brain.calls[-1]
assert "Not saved yet: Tickets 4-8. The tool said: error: not logged yet" in prompt and ro is False   # it may write
card = tg.out[-1]
assert "↪️ Tickets 4-8" in card["sections"][0][1][0] and "Compare the user's update" not in str(card)
# ---- progress: the same words on another day are new work; on the same day, a duplicate
args = {"text": "40 minutes of driving practice", "project": "Driving", "no_matching_task": True, "new_project": True}
r1 = ag.brain._call("log_progress", {**args, "date": "2026-12-22"}, "x")
r2 = ag.brain._call("log_progress", {**args, "date": "2026-12-23"}, "x")
r3 = ag.brain._call("log_progress", {**args, "date": "2026-12-23"}, "x")
log = next((tmp / "data" / "projects").glob("driving*.md")).read_text()
assert log.count("40 minutes of driving practice") == 2 and "already in the log" in r3, (r1, r2, r3)
print("all understand tests passed")
