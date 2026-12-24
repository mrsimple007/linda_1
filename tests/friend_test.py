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
ag.store.set("nudge:shown", json.dumps({f"task:{fu}": str(TODAY)}))
ag.store.set("friend:seen", "{}")
assert F.pick(ag, TODAY, now=now)["kind"] == "celebrate"                               # just in a check-in
ag.store.set("nudge:shown", "{}")
# ---- 3. the wording: the AI's when good, the template otherwise
c = F.pick(ag, TODAY, now=now)
calls = []
good = F.wording(ag, c, llm=lambda s, u: calls.append((s, u)) or "Hey, how did the FRESCI application go?")
assert good == "Hey, how did the FRESCI application go?" and "FRESCI" in calls[-1][1]
assert "invent" in calls[-1][0].lower()
for bad in ("", "x" * 400):
    t = F.wording(ag, c, llm=lambda s, u, b=bad: b)
    assert t and len(t) <= F.MAX_LEN and "FRESCI" in t, t

# ---- 4. sending: one a day, the follow-up's buttons, /friend, the job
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


F_LLM = lambda s, u: "Hey, how did the FRESCI application go? <3"                    # noqa: E731
ag.store.set("friend:seen", "{}")
tg = TG()
assert F.send(ag, tg, today=TODAY, now=now, llm=F_LLM) is True
html, rows = tg.out[-1]
assert "FRESCI" in html and "&lt;3" in html                                          # escaped for Telegram
assert rows == [[("✅ Done", f"fr:d:{fu}"), ("📅 Tomorrow", f"fr:t:{fu}")]]
assert F.send(ag, tg, today=TODAY, now=now, llm=F_LLM) is False and len(tg.out) == 1   # one a day
F.button(ag, tg, f"fr:t:{fu}", 1, 2)
assert ag.store.q("SELECT due FROM tasks WHERE id=?", (fu,))[0][0][:10] == str(datetime.date.today() + datetime.timedelta(days=1))
assert "tomorrow" in tg.edits[-1][0].lower()
F.button(ag, tg, f"fr:d:{fu}", 1, 2)
assert ag.store.q("SELECT status FROM tasks WHERE id=?", (fu,))[0][0] == "done" and "done" in tg.edits[-1][0].lower()
# /friend
F.command(ag, tg, "", today=TODAY, llm=F_LLM)
assert "already" in tg.out[-1][0].lower()
F.command(ag, tg, "off")
assert F.is_off(ag) and F.send(ag, tg, today=TODAY + datetime.timedelta(days=1), now=now, llm=F_LLM) is False
F.command(ag, tg, "on")
assert not F.is_off(ag)
# a day with nothing meaningful: no message
empty = Agent({**cfg, "data_dir": str(tmp / "e" / "data"), "db_path": str(tmp / "e.db")}, Store(str(tmp / "e.db")),
              FakeSpeaker(), None, None, tg=None)
(tmp / "e" / "data").mkdir(parents=True)
assert F.send(empty, TG(), today=TODAY, now=now, llm=F_LLM) is False
t3 = TG()
F.command(empty, t3, "", today=TODAY, llm=F_LLM)
assert "nothing" in t3.out[-1][0].lower()
# the job, the wiring
ag.tg = TG()
assert F.job(ag, today=TODAY, llm=F_LLM) is True
from linda import config as C, scheduler as S  # noqa: E402
assert S.JOB_ACTIONS["friend"] == "friend"
assert {"id": "friend", "at": "20:00", "action": "friend", "grace_h": 2} in C._fix_schedule([])
from linda.channels.telegram import common as CM, routing  # noqa: E402
assert "friend" in CM._DESC and routing.on_telegram_button(ag, tg, "fr:d:999999", 1, 2) is not None
# ---- 5. fixes from the review
def fresh_agent(name):
    d = tmp / name
    (d / "data" / "projects").mkdir(parents=True)
    a = Agent({**cfg, "data_dir": str(d / "data"), "db_path": str(d / "t.db")}, Store(str(d / "t.db")),
              FakeSpeaker(), None, None, tg=None)
    return a


def practice(a, days):
    for day in days:
        a.store.x("INSERT INTO practice_logs(ts, day, instrument, minutes) VALUES (?,?,?,?)",
                  (time.time(), str(day), "piano", 20))


# I1: a streak is not cheered again the next day, and its facts say "yesterday" when today has no practice yet
a1 = fresh_agent("s1")
practice(a1, [TODAY - datetime.timedelta(days=i) for i in range(7)])
t = TG()
assert F.send(a1, t, today=TODAY, now=now, llm=lambda s, u: "") and "7" in t.out[-1][0]
D1 = TODAY + datetime.timedelta(days=1)
assert F.send(a1, t, today=D1, now=now + 86400, llm=lambda s, u: "") is False             # same streak: not again
a1b = fresh_agent("s1b")
practice(a1b, [TODAY - datetime.timedelta(days=i) for i in range(1, 8)])                  # 7 days up to yesterday
c = [x for x in F.candidates(a1b, TODAY, now) if x["kind"] == "streak"][0]
assert "yesterday" in c["facts"] and "up to today" not in c["facts"]
# I2: a streak milestone beats a celebration
a2 = fresh_agent("s2")
practice(a2, [TODAY - datetime.timedelta(days=i) for i in range(7)])
a2.store.x("INSERT INTO tasks(title, due, priority, project, status, created, done_ts) VALUES ('X', NULL, 2, '', 'done', 1, ?)",
           (now - 100,))
assert F.pick(a2, TODAY, now)["kind"] == "streak"
# I3 / I4: check-ins and friend messages never talk about the same task within days, whatever "Later" did
a3 = fresh_agent("s3")
a3.store.x("INSERT INTO tasks(title, due, priority, project, status, created) VALUES ('Call the bank', ?, 2, '', 'open', 1)",
           (str(Y),))
tid = a3.store.q("SELECT max(id) FROM tasks")[0][0]
a3.store.set("nudge:shown", json.dumps({f"task:{tid}": str(TODAY)}))                     # shown at 15:00 today
a3.store.set("nudge:seen", json.dumps({f"task:{tid}": str(TODAY - datetime.timedelta(days=11))}))   # "Later"
assert F.pick(a3, TODAY, now) is None
a3.store.set("nudge:shown", "{}")
t = TG()
assert F.send(a3, t, today=TODAY, now=now, llm=lambda s, u: "")
assert json.loads(a3.store.get("nudge:seen"))[f"task:{tid}"] == str(TODAY)               # hidden from check-ins now
from linda.skills import proactive  # noqa: E402
a3.store.set("nudge:seen", "{}")
proactive.pick_nudge(a3, TODAY, rng=__import__("random").Random(1))
assert json.loads(a3.store.get("nudge:shown") or "{}")                                    # check-ins record the real day
# I5: a message that could not be sent does not use up the day
a5 = fresh_agent("s5")
a5.store.x("INSERT INTO tasks(title, due, priority, project, status, created) VALUES ('Pay rent', ?, 2, '', 'open', 1)",
           (str(Y),))


class DeadTG(TG):
    def send_buttons(self, *a, **k):
        return None


assert F.send(a5, DeadTG(), today=TODAY, now=now, llm=lambda s, u: "") is False
assert not a5.store.get("friend:sent") and not json.loads(a5.store.get("friend:seen") or "{}")
assert F.send(a5, TG(), today=TODAY, now=now, llm=lambda s, u: "") is True               # the retry works
# I6: what goes to the model is scrubbed, and a slump carries no log text
a6 = fresh_agent("s6")
(tmp / "s6" / "data" / "projects" / "shop.md").write_text(
    f"# Shop\n\n- {TODAY - datetime.timedelta(days=9)} · paid 2 500 000 to Aziz, call +998 90 123 45 67\n")
a6.store.x("INSERT INTO tasks(title, due, priority, project, status, created, done_ts) VALUES "
           "('Email a@b.uz the 12500000 invoice', NULL, 2, '', 'done', 1, ?)", (now - 100,))
seen_in = []
for c in F.candidates(a6, TODAY, now):
    F.wording(a6, c, llm=lambda s, u: seen_in.append(u) or "")
joined = " ".join(seen_in)
for bad in ("+998", "2 500 000", "Aziz", "a@b.uz", "12500000"):
    assert bad not in joined, (bad, joined)
assert "shop" in joined
# M4: several things done: "N things", not only the oldest one
a7 = fresh_agent("s7")
for tt in ("A1", "B2", "C3"):
    a7.store.x("INSERT INTO tasks(title, due, priority, project, status, created, done_ts) VALUES (?, NULL, 2, '', 'done', 1, ?)",
               (tt, now - 100))
c = F.pick(a7, TODAY, now)
assert "3 things" in F.wording(a7, c, llm=lambda s, u: "")
# M5: a typo or a future date in a project log never hides a real slump
a8 = fresh_agent("s8")
(tmp / "s8" / "data" / "projects" / "bot.md").write_text(
    f"# Bot\n\n- {TODAY - datetime.timedelta(days=10)} · real\n- 2026-13-40 · typo\n- 2099-01-01 · future\n")
assert [c["kind"] for c in F.candidates(a8, TODAY, now)] == ["slump"]
print("all friend tests passed")
