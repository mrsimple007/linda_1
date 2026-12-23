"""Messages sent while Linda was off are handled after a restart, old ones are skipped with a note, and nothing is
handled twice. Fake Telegram, no network. Run: python tests/telegram_backlog_test.py"""
import json
import pathlib
import sys
import tempfile
import threading
import time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from linda.channels.telegram import telegram as T  # noqa: E402

OWNER = "111"
tmp = pathlib.Path(tempfile.mkdtemp())
now = time.time()
msg = lambda uid, text, age=0: {"update_id": uid, "message": {"message_id": uid, "chat": {"id": 111, "type": "private"},
                                                             "from": {"id": 111}, "date": now - age, "text": text}}
queue = [msg(5, "sent before the first start")]
state = {"calls": []}


class R:
    def __init__(self, data):
        self.data = data

    def json(self):
        return self.data

    def raise_for_status(self):
        pass

    ok = True


def fake_get(url, params=None, timeout=None):
    state["calls"].append(dict(params or {}))
    if params.get("offset") == -1:                       # the very first start looks at what is waiting
        return R({"result": queue[-1:]})
    res = [u for u in queue if u["update_id"] >= params["offset"]]
    if not res:
        time.sleep(0.05)
    return R({"result": res})


sent = []
T.requests.get = fake_get
T.requests.post = lambda url, data=None, json=None, files=None, timeout=None: (sent.append(data), R({"ok": True}))[1]


def run_bot(seconds=0.6):
    got = []
    tg = T.Telegram("tok", OWNER, topics_file=str(tmp / "telegram_topics.json"))
    tg.listen(lambda text: got.append(text))
    time.sleep(seconds)
    return got


# first start ever: what is waiting is skipped (nothing saved yet), the offset is saved
assert run_bot() == []
assert json.loads((tmp / "telegram_offset.json").read_text()) == {"next": 6}

# Linda is off; three messages come in: one fresh, one 2 h old, one 2 days old
queue += [msg(6, "+50000 salary", age=7200), msg(7, "an old one", age=2 * 86400), msg(8, "/tasks")]
got = run_bot()
assert got == ["+50000 salary", "/tasks"], got                   # handled after the restart, the old one is not
assert json.loads((tmp / "telegram_offset.json").read_text()) == {"next": 9}
assert any("1 message(s) older than 12 hours" in (d or {}).get("text", "") for d in sent), sent

# restart again with nothing new: nothing is handled twice
assert run_bot() == []
# ---- button presses: only yours reach the handler
pressed = []
queue += [{"update_id": 20, "callback_query": {"id": "c1", "from": {"id": 999}, "data": "em:a:1",
                                                "message": {"chat": {"id": 111}, "message_id": 5}}},
          {"update_id": 21, "callback_query": {"id": "c2", "from": {"id": 111}, "data": "em:d:2",
                                                "message": {"chat": {"id": 111}, "message_id": 6}}}]
tg = T.Telegram("tok", OWNER, topics_file=str(tmp / "telegram_topics.json"))
tg.listen(lambda text: None, on_button=lambda data, chat, mid: pressed.append((data, chat, mid)) or "ok")
time.sleep(0.6)
assert pressed == [("em:d:2", 111, 6)], pressed                                 # the stranger's press is ignored
# ---- a photo comes like a file (the largest size), with its caption
files = []
queue += [{"update_id": 30, "message": {"message_id": 30, "chat": {"id": 111, "type": "private"}, "from": {"id": 111},
                                        "date": time.time(), "caption": "Zagran passport copy",
                                        "photo": [{"file_id": "small"}, {"file_id": "big"}]}}]
tg = T.Telegram("tok", OWNER, topics_file=str(tmp / "telegram_topics.json"))
tg.listen(lambda text: files.append(("text", text)),
          on_file=lambda name, fid, caption="": files.append((name.endswith(".jpg"), fid, caption)) or True)
time.sleep(0.6)
assert files == [(True, "big", "Zagran passport copy")], files                   # handled as a file, not a note
print("all telegram backlog tests passed")
