"""Linda as a friend (linda/skills/friend.py), offline with a fake AI: follow-ups on yesterday's due tasks,
celebrations, practice streaks, gentle slump questions; one message a day; the wording. Run: python tests/friend_test.py"""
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
TODAY = datetime.date(2026, 12, 24)
Y = TODAY - datetime.timedelta(days=1)
(P / "uzbek-europe.md").write_text(f"# Uzbek Europe: progress log\n\n- {TODAY - datetime.timedelta(days=40)} · reel 1\n"
                                   f"- {TODAY - datetime.timedelta(days=10)} · reel 4 done\n")      # quiet 10 days: slump
(P / "linda.md").write_text(f"# Linda\n\n- {TODAY - datetime.timedelta(days=2)} · lessons shipped\n")   # active: no
(P / "old-thing.md").write_text(f"# Old\n\n- {TODAY - datetime.timedelta(days=200)} · started\n")   # long dead: no
(P / "nodates.md").write_text("# No dates\n\nJust text, no dated lines.\n")                          # never
ag = Agent(cfg, Store(cfg["db_path"]), FakeSpeaker(), None, None, tg=None)
from linda.skills import friend as F  # noqa: E402


def task(title, due=None, status="open", done_ts=None):
    ag.store.x("INSERT INTO tasks(title, due, priority, project, status, created, done_ts) VALUES (?,?,2,'',?,?,?)",
               (title, str(due) if due else None, status, time.time(), done_ts))
    return ag.store.q("SELECT max(id) FROM tasks")[0][0]


fu = task("Apply to the FRESCI PhD", due=Y)
task("Send the IT course slides", due=Y, status="done", done_ts=time.time() - 3600)   # done: celebrated, no follow-up
for i in range(7):                                                                    # practice 7 days in a row
    ag.store.x("INSERT INTO practice_logs(ts, day, instrument, minutes) VALUES (?,?,?,?)",
               (time.time(), str(TODAY - datetime.timedelta(days=i)), "piano", 20))
now = datetime.datetime.combine(TODAY, datetime.time(20, 0)).timestamp()

# ---- 1. the candidates
cs = F.candidates(ag, TODAY, now=now)
kinds = {c["kind"]: c for c in cs}
assert set(kinds) == {"followup", "celebrate", "streak", "slump"}, [c["kind"] for c in cs]
assert kinds["followup"]["task"] == fu and "FRESCI" in kinds["followup"]["facts"]
assert "Send the IT course slides" in kinds["celebrate"]["facts"]
assert "7" in kinds["streak"]["facts"]
assert "uzbek-europe" in kinds["slump"]["facts"] and "10 days" in kinds["slump"]["facts"]
assert not any("nodates" in c["facts"] or "old-thing" in c["facts"] or "linda:" in c["key"] for c in cs)
ag.store.x("DELETE FROM practice_logs WHERE day=?", (str(TODAY - datetime.timedelta(days=6)),))
assert "streak" not in {c["kind"] for c in F.candidates(ag, TODAY, now=now)}          # 6 days: not a milestone
# ---- 2. the pick: follow-up first; seen or just nudged: skipped
assert F.pick(ag, TODAY, now=now)["kind"] == "followup"
ag.store.set("friend:seen", json.dumps({kinds["followup"]["key"]: str(TODAY - datetime.timedelta(days=2))}))
assert F.pick(ag, TODAY, now=now)["kind"] == "celebrate"
ag.store.set("nudge:seen", json.dumps({f"task:{fu}": str(TODAY)}))
ag.store.set("friend:seen", "{}")
assert F.pick(ag, TODAY, now=now)["kind"] == "celebrate"                               # just in a check-in
ag.store.set("nudge:seen", "{}")
# ---- 3. the wording: the AI's when good, the template otherwise
c = F.pick(ag, TODAY, now=now)
calls = []
good = F.wording(ag, c, llm=lambda s, u: calls.append((s, u)) or "Hey, how did the FRESCI application go?")
assert good == "Hey, how did the FRESCI application go?" and "FRESCI" in calls[-1][1]
assert "invent" in calls[-1][0].lower()
for bad in ("", "x" * 400):
    t = F.wording(ag, c, llm=lambda s, u, b=bad: b)
    assert t and len(t) <= F.MAX_LEN and "FRESCI" in t, t

print("all friend tests passed")
