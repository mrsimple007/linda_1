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
with T.topic(tg, "finance"):                                                     # written in a topic: stays there
    assert tg._dest()["message_thread_id"] == 9
snap, seen = T.snapshot(), {}


def other():
    seen["before"] = tg._dest()
    with T.restore(snap):
        seen["inside"] = tg._dest()


th = threading.Thread(target=other)
th.start()
th.join()
assert seen["before"] == {"chat_id": GROUP} and seen["inside"] == {"chat_id": GROUP, "message_thread_id": 9}
T._where.origin = (OWNER, None)                                                  # private chat: answered there...
assert tg._dest() == {"chat_id": OWNER}
assert tg._dests() == [{"chat_id": OWNER}, {"chat_id": GROUP, **T.SILENT}]     # ...and silently in the group
with T.topic(tg, "finance"):
    assert tg._dest() == {"chat_id": OWNER}
    assert tg._dests() == [{"chat_id": OWNER}, {"chat_id": GROUP, "message_thread_id": 7, **T.SILENT}]
with T.topic(tg, "general"):
    assert tg._dests() == [{"chat_id": OWNER}, {"chat_id": GROUP, **T.SILENT}]
T._where.origin = (GROUP, 9)                                                     # written in the group: only there
assert tg._dests() == [{"chat_id": GROUP, "message_thread_id": 9}]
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
with T.topic(tg, "tasks"):                                                       # Linda on her own (no origin):
    tg.send("plain words")                                                       # private chat AND the topic
    tg.send_html("<b>x</b>")
    tg.send_status("working")                                                    # status / typing: one place
    tg.typing()
got = [(u.rsplit("/", 1)[1], d["chat_id"], d.get("message_thread_id")) for u, d in sent]
assert got == [("sendMessage", OWNER, None), ("sendMessage", GROUP, 11), ("sendMessage", OWNER, None),
               ("sendMessage", GROUP, 11), ("sendMessage", GROUP, 11), ("sendChatAction", GROUP, 11)], got

# ---- written privately: your message is copied into the topic once, then every answer goes to both places
sent.clear()
T._where.origin, T._where.question, T._where.copied = (OWNER, None), (555, "+50000 salary"), set()
with T.topic(tg, "finance"):
    tg.send_html("<b>Saved</b>")
    tg.send("second answer")
calls = [(u.rsplit("/", 1)[1], d.get("chat_id"), d.get("message_thread_id")) for u, d in sent]
assert calls == [("sendMessage", OWNER, None), ("forwardMessage", GROUP, 7), ("sendMessage", GROUP, 7),
                 ("sendMessage", OWNER, None), ("sendMessage", GROUP, 7)], calls
sent.clear()
T._where.question, T._where.copied = (556, "4821"), set()                       # a PIN is never copied
with T.topic(tg, "finance"):
    tg.send("ok")
assert [u.rsplit("/", 1)[1] for u, _ in sent] == ["sendMessage", "sendMessage"]
snap = T.snapshot()
T._where.origin = T._where.question = None
seen = {}


def in_thread():
    with T.restore(snap):
        seen["d"] = tg._dests()


th = threading.Thread(target=in_thread)
th.start()
th.join()
assert seen["d"] == [{"chat_id": OWNER}, {"chat_id": GROUP, **T.SILENT}], seen   # the PhD job thread: both places, one sound
# ---- the user's 11 topics: names match, General is the default, saved items pick their topic
tg4 = T.Telegram("tok", OWNER, topics_file=str(pathlib.Path(tmp) / "t4.json"))
tg4.learned = {"group": GROUP, "names": {n: i for i, n in enumerate(
    ["Chess", "Ideas", "Projects", "Clients", "PhD", "Finance", "Piano/Guitar", "Notes", "Goals", "Reminders",
     "✅ Tasks"], 2)}}
want = {"chess": 2, "ideas": 3, "projects": 4, "clients": 5, "phd": 6, "finance": 7, "music": 8, "notes": 9,
        "goals": 10, "reminders": 11, "tasks": 12, "practice": 8}
assert {k: tg4.topic_id(k) for k in want} == want, {k: tg4.topic_id(k) for k in want}
T._where.origin = None
assert tg4._dest() == {"chat_id": GROUP}                                         # nothing fits: General
T._where.origin = (GROUP, 4)
assert tg4._dest() == {"chat_id": GROUP, "message_thread_id": 4}                 # a reply stays where you wrote
T._where.origin = None
I = T.item_topic
assert I("idea") == "ideas" and I("goal") == "goals" and I("journal") == "notes" and I("note") == "notes"
assert I("save_note", {"file": "ideas"}) == "ideas" and I("save_note", {"file": "profile"}) == "notes"
assert I("task_add", {"title": "Call Aziz"}) == "tasks" and I("task_done") == "tasks"
assert I("task_add", {"title": "Post a reel", "project": "SimpleQuizzer"}) == "projects"
assert I("task", {"text": "Prep phds for Norway", "project": ""}) == "phd"
assert I("log_progress", {"project": "SimpleSlides"}) == "projects" and I("finance_entry") == "finance"
assert I("practice_log") == "music" and I("something_new") == "notes"
assert T.items_topic([("task_add", {}), ("save_note", {"file": "ideas"}), ("save_note", {"file": "ideas"})]) == "ideas"
assert T.items_topic([("idea", {}), ("goal", {})]) == "ideas" and T.items_topic([]) is None

# ---- only("private") / only("group")
T._where.origin = None
with T.topic(tg, "finance"):
    with T.only("private"):
        assert tg._dests() == [{"chat_id": OWNER}]
    with T.only("group"):
        assert tg._dests() == [{"chat_id": GROUP, "message_thread_id": 7}]
    assert len(tg._dests()) == 2
T._where.origin = (GROUP, 9)                                                     # written in the group: answered there
with T.only("private"):
    assert tg._dests() == [{"chat_id": GROUP, "message_thread_id": 9}]
T._where.origin = None
print("all telegram topic tests passed")
