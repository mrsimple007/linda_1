"""Group topics (linda/channels/telegram/telegram.py) without network: where each message goes, what is learned
from the owner's group messages, and that the place survives a hop to another thread. Run: python tests/telegram_topics_test.py"""
import json
import pathlib
import sys
import tempfile
import threading

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from linda.channels.telegram import telegram as T  # noqa: E402

OWNER, GROUP = "111", -1001234

tmp = tempfile.mkdtemp()
f = pathlib.Path(tmp) / "telegram_topics.json"
tg = T.Telegram("tok", OWNER, topics_file=str(f))

# ---- no group yet: everything to the private chat, topics change nothing
assert tg._dest() == {"chat_id": OWNER}
with T.topic(tg, "finance"):
    assert tg._dest() == {"chat_id": OWNER}

# ---- the owner writes in General, then creates topics / writes in them
tg.learn({"chat": {"id": GROUP, "type": "supergroup", "title": "LINDA Messages"}, "from": {"id": 111}, "text": "hi"})
assert tg.group_id == GROUP and tg._dest() == {"chat_id": GROUP}                 # default: the group's General
tg.learn({"chat": {"id": GROUP, "type": "supergroup"}, "message_thread_id": 7, "forum_topic_created": {"name": "Finance"}})
tg.learn({"chat": {"id": GROUP, "type": "supergroup"}, "message_thread_id": 9, "is_topic_message": True,
          "reply_to_message": {"forum_topic_created": {"name": "PhD applications"}}, "text": "hello"})
tg.learn({"chat": {"id": GROUP, "type": "supergroup"}, "message_thread_id": 11, "is_topic_message": True,
          "reply_to_message": {"forum_topic_created": {"name": "Tasks ✅"}}, "text": "x"})
assert tg.topic_id("finance") == 7 and tg.topic_id("phd") == 9 and tg.topic_id("tasks") == 11
assert tg.topic_id("clients") is None
with T.topic(tg, "finance"):
    assert tg._dest() == {"chat_id": GROUP, "message_thread_id": 7}
    with T.topic(tg, None):                                                      # None keeps the outer topic
        assert tg._dest()["message_thread_id"] == 7
    with T.topic(tg, "phd"):
        assert tg._dest()["message_thread_id"] == 9
with T.topic(tg, "clients"):                                                     # no such topic: General
    assert tg._dest() == {"chat_id": GROUP}

# ---- renaming a topic replaces its old name
tg.learn({"chat": {"id": GROUP, "type": "supergroup"}, "message_thread_id": 7, "forum_topic_edited": {"name": "Moliya"}})
assert tg.learned["names"] == {"Moliya": 7, "PhD applications": 9, "Tasks ✅": 11} and tg.topic_id("finance") == 7

# ---- learned ids survive a restart
saved = json.loads(f.read_text())
assert saved["group"] == GROUP and saved["names"]["PhD applications"] == 9
tg2 = T.Telegram("tok", OWNER, topics_file=str(f))
assert tg2.group_id == GROUP and tg2.topic_id("phd") == 9

# ---- config wins over learned ids
tg3 = T.Telegram("tok", OWNER, topics_file=str(f), group={"group": -1009, "topics": {"phd": 42}})
assert tg3.group_id == -1009 and tg3.topic_id("phd") == 42

# ---- replies go where the user wrote; the place carries into helper threads
T._where.origin = (GROUP, 9)
assert tg._dest() == {"chat_id": GROUP, "message_thread_id": 9}
with T.topic(tg, "finance"):                                                     # an explicit topic still wins
    assert tg._dest()["message_thread_id"] == 7
snap, seen = T.snapshot(), {}


def other():
    seen["before"] = tg._dest()
    with T.restore(snap):
        seen["inside"] = tg._dest()


th = threading.Thread(target=other)
th.start()
th.join()
assert seen["before"] == {"chat_id": GROUP} and seen["inside"] == {"chat_id": GROUP, "message_thread_id": 9}
T._where.origin = (OWNER, None)                                                  # private chat: replies stay private
assert tg._dest() == {"chat_id": OWNER}
T._where.origin = None

# ---- every send uses the destination (no request leaves with the private chat id by mistake)
sent = []


class R:
    ok = True

    def raise_for_status(self):
        pass

    def json(self):
        return {"ok": True, "result": {"message_id": 5}}


T.requests.post = lambda url, data=None, json=None, files=None, timeout=None: (sent.append((url, data or json)), R())[1]
with T.topic(tg, "tasks"):
    tg.send("plain words")
    tg.send_html("<b>x</b>")
    tg.send_status("working")
    tg.typing()
assert all(d["chat_id"] == GROUP and d["message_thread_id"] == 11 for _, d in sent), sent
print("all telegram topic tests passed")
