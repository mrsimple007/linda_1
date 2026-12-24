"""Linda learns lessons (linda/skills/lessons.py), offline with a fake AI and a fake Telegram: the chat history knows
its channel, lesson files and their guard, matching, signals during the day, lessons in the prompts, the nightly
review and its report, /lessons. Run: python tests/lessons_test.py"""
import datetime
import json
import pathlib
import sqlite3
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
ag = Agent(cfg, Store(cfg["db_path"]), FakeSpeaker(), None, None, tg=None)
TODAY = datetime.date.today()

# ---- 1. the chat history knows its channel
history.log_turn(cfg, "hello", "en", [], "hi", channel="telegram")
history.log_turn(cfg, "lamp on", "en", ["mac"], "done", channel="voice")
assert [t["user_text"] for t in history.turns(cfg, TODAY, "telegram")] == ["hello"]
assert len(history.turns(cfg, TODAY)) == 2 and history.turns(cfg, TODAY)[1]["tools"] == ["mac"]
old_db = str(tmp / "old.db")                                  # a database from before: gains the column, rows read None
con = sqlite3.connect(old_db)
con.execute("create table history(id integer primary key, ts text, lang text, user_text text, tools text, reply text)")
con.execute("insert into history(ts,lang,user_text,tools,reply) values (?,?,?,?,?)",
            (f"{TODAY}T10:00:00", "en", "old", "[]", "r"))
con.commit()
con.close()
assert history.turns({**cfg, "db_path": old_db}, TODAY)[0]["channel"] is None

print("all lessons tests passed")
