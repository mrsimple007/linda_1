"""Linda, quieter: one check-in a day, one notification per message, nothing after midnight (night results wait for
the morning), one evening message. Offline. Run: python tests/quiet_test.py"""
import datetime
import json
import pathlib
import random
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
(tmp / "data" / "projects").mkdir(parents=True)
ag = Agent(cfg, Store(cfg["db_path"]), FakeSpeaker(), None, None, tg=None)


class TG:
    def __init__(self):
        self.out, self.edits = [], []

    def send_buttons(self, html, rows, chat_id=None, here=False, plain=False, silent=False):
        self.out.append({"html": html, "rows": rows, "silent": silent})
        return len(self.out) + 100

    def send_styled(self, title, sections=(), footer="", icon="", intro=""):
        self.out.append({"html": f"{title} {intro}", "rows": [], "silent": False})
        return True

    def send(self, text):
        self.out.append({"html": text, "rows": [], "silent": False})

    def send_pretty(self, text, kind=None):
        self.out.append({"html": text, "rows": [], "silent": False})

    def edit_message(self, *a, **k):
        pass

    def topic_id(self, key):
        return None


# ---- 1. one random check-in a day
from linda.skills import proactive  # noqa: E402
assert proactive.DEFAULTS["checkins"] == [1, 1]
plan = proactive.nudge_plan(cfg, ag.store, datetime.date(2026, 12, 25), rng=random.Random(3))
assert len(plan["at"]) == 1, plan

# ---- 2. one notification per message: the group copy of a message Linda starts is silent
from linda.channels.telegram import telegram as T  # noqa: E402
tg = T.Telegram("tok", "111", topics_file=str(tmp / "topics.json"), group={"group": -999, "topics": {}})
T._where.origin = None
d = tg._dests()
assert d == [{"chat_id": "111"}, {"chat_id": -999, "disable_notification": "true"}], d
with T.only("group"):
    assert tg._dests() == [{"chat_id": -999}]                                     # group only: it notifies there

# ---- 3. nothing after midnight: night results wait for the morning, then come silently
from linda.skills import outbox  # noqa: E402
night = datetime.datetime(2026, 12, 25, 0, 20)
t = TG()
assert outbox.deliver(ag, t, "💾 Learned: x", [[("↩️", "ls:u:x")]], now=night) is None   # queued, not sent
assert t.out == [] and len(outbox.pending(ag)) == 1
outbox.deliver(ag, t, "🧹 Daily check", [[("✅", "sc:y:1")]], now=night, card_key="selfcheck:card:")
assert outbox.flush(ag, t, now=datetime.datetime(2026, 12, 25, 3, 0)) == 0               # still night
assert outbox.flush(ag, t, now=datetime.datetime(2026, 12, 25, 9, 0), loud_first=False) == 2
assert [o["silent"] for o in t.out] == [True, True] and outbox.pending(ag) == []
assert json.loads(ag.store.get(f"selfcheck:card:{102}"))["text"] == "🧹 Daily check"   # its buttons still edit it
day = datetime.datetime(2026, 12, 25, 14, 0)
mid = outbox.deliver(ag, t, "now", [], now=day)
assert mid and t.out[-1]["html"] == "now" and not t.out[-1]["silent"]                 # daytime: sent at once


class DeadTG(TG):
    def send_buttons(self, *a, **k):
        return None


outbox.deliver(ag, t, "keep me", [], now=night)
assert outbox.flush(ag, DeadTG(), now=datetime.datetime(2026, 12, 25, 9, 0)) == 0
assert len(outbox.pending(ag)) == 1                                                  # kept for the next try
outbox.flush(ag, t, now=datetime.datetime(2026, 12, 25, 9, 1))
# the morning reminders job brings them; the first one notifies when there were no reminders
outbox.deliver(ag, t, "night card", [], now=night)
t2 = TG()
proactive.send_reminders(ag, tg=t2, now=datetime.datetime(2026, 12, 25, 9, 0))
assert t2.out and t2.out[-1]["html"] == "night card" and t2.out[-1]["silent"] is False
# lessons and the self-check use it
from linda.skills import lessons, selfcheck  # noqa: E402
assert "outbox" in open(lessons.__file__).read() and "outbox" in open(selfcheck.__file__).read()

# ---- 4. one evening message: practice reminder, friend message and the evening check-in together
from linda import scheduler  # noqa: E402
from linda.skills import evening, friend  # noqa: E402
ag.tg = TG()
ag.is_bot = True
ag.store.x("INSERT INTO tasks(title, due, priority, project, status, created) VALUES ('Call the bank', ?, 2, '', 'open', 1)",
           (str(datetime.date.today() - datetime.timedelta(days=1)),))
assert scheduler._run_job(ag, "practice_reminder") is True and ag.tg.out == []       # folded into the evening
assert scheduler._run_job(ag, "friend") is True and ag.tg.out == []
ag.job_practice_reminder = lambda: ag.say("🎹 Practice plan: 15 min scales")
ag.job_evening_checkin = lambda: (ag.say("How was your day?"), setattr(ag, "pending_review", time.time() + 900))
evening.WORDING_LLM = lambda s, u: ""
assert scheduler._run_job(ag, "evening_checkin") is True
assert len(ag.tg.out) == 1, ag.tg.out
msg = ag.tg.out[0]
assert "Practice plan" in msg["html"] and "Call the bank" in msg["html"] and "How was your day?" in msg["html"]
assert msg["rows"] and msg["rows"][0][0][1].startswith("fr:d:")                       # the follow-up's buttons
assert ag.pending_review > time.time() and ag.store.get("friend:sent") == str(datetime.date.today())
ag.tg = TG()
assert scheduler._run_job(ag, "evening_checkin") is True and len(ag.tg.out) == 1        # no friend part twice

print("all quiet tests passed")
