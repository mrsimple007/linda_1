"""The Telegram router (linda/channels/telegram/routing.py): real messages and the handler that must catch each.
Skills are stubbed, so only the routing is tested: fast, offline. Add a line here for every misrouted message you
find. Run: python tests/router_test.py"""
import pathlib
import sys
import time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from linda.channels.telegram import routing as R  # noqa: E402
from linda.channels.telegram import telegram as T  # noqa: E402
from linda.channels.telegram import understand  # noqa: E402
from linda.skills import phd, chess_coach  # noqa: E402
from linda.business import clients, bot_stats  # noqa: E402
from linda.skills.applications import documents  # noqa: E402

calls = []
phd.mark = lambda agent, tg, ref: calls.append(("applied", ref))
phd.mark_result = lambda agent, tg, ref, result, day=None: calls.append(("result", ref, result))
understand.handle = lambda agent, tg, t, where="", here=None, hints="": calls.append(("understand", t, here)) or True
chess_coach.telegram_text = lambda agent, tg, t: t.strip() in ("Nf3", "hint")
clients.telegram_text = lambda agent, tg, t: t.lower().startswith("client ")
bot_stats.telegram_text = lambda agent, tg, t: "users in quizzer" in t.lower()
R.finance_gate = lambda agent, tg, t: "my balance" in t.lower() or t == "/summary"
R.fin_refine = lambda agent, tg, t: False
R._command = lambda agent, tg, cmd, rest: calls.append(("command", cmd, rest))
R._free_text = lambda agent, tg, t: calls.append(("free", t))
documents.find_names = lambda cfg, text: [n for n in ("CV_old.pdf", "diploma-translate.pdf") if n.lower() in (text or "").lower()]
documents.classify = lambda agent, name, caption="", data=b"": ("bachelor_diploma", True)
documents.refile = lambda cfg, name, kind: calls.append(("refile", name, kind)) or "path"


class FC:
    def awaiting(self):
        return False

    def matches(self, t):
        return False

    def handle(self, t):
        return "saved" if R.TX_ENTRY.match(t) else None


class Fin:
    def as_entry(self, t):
        return "-83000 taxi" if t == "83000 taxi" else t


class TG:
    def send_styled(self, *a, **k):
        calls.append(("card", k.get("intro", "")))

    def send(self, t):
        calls.append(("card", t))


class Store:
    def get(self, k):
        return None


class Agent:
    cfg = {"phd": {}}

    def __init__(self):
        self.finance_chat, self.finance, self.store, self._digest = FC(), Fin(), Store(), None
        self._last_msg = 0


def route(text, here=None, digest_batch=False, store=None):
    calls.clear()
    ag = Agent()
    if digest_batch:
        ag._digest = {"ts": time.time(), "items": []}
    if store:
        ag.store = store
    T._where.origin = (-100, {"music": 25, "ideas": 23, None: None}[here]) if here else None
    tg = TG()
    tg.topic_id = lambda key: {"music": 25, "ideas": 23}.get(key)
    m = R.route(ag, tg, text)
    T._where.origin = None
    return m.handled_by


# (message, written in topic, expected handler)
CASES = [
    ("norway 2 - applied", None, "applications"),            # row first: was sent to the chat AI, closed a task
    ("sheet2 2 - applied", None, "applications"),
    ("applied norway 2", None, "applications"),
    ("norway 3 interview 20.12", None, "applications"),
    ("117 rejected", None, "applications"),
    ("/tasks", None, "command_first"),
    ("/letter norway 2", None, "command_first"),
    ("/payments november", None, "command_first"),        # was caught by the finance PIN question ("payment")
    ("/payments", None, "command_first"),
    ("Idea 10 - Learning stage", "music", "read_and_file"),  # a song stage in Piano/Guitar: was saved as an idea
    ("add the lingo match to projects", "ideas", "read_and_file"),
    ("call the bank\nbuy milk and bread", None, "read_and_file"),
    ("what projects do i have?", None, "free_text"),
    ("Today I practiced Idea 10 for 20 mins on piano", None, "free_text"),
    ("+50000 salary", None, "finance_entries"),
    ("/summary", None, "finance_questions"),                # finance commands still go to the finance handlers
    ("83000 taxi", None, "finance_entries"),                  # unsigned: rewritten to -83000 taxi first
    ("what is my balance", None, "finance_questions"),
    ("I want to apply for this", None, "pointer"),
    ("Nf3", None, "chess"),
    ("client Ali paid the visa fee", None, "clients_text"),
    ("how many new users in quizzer today", None, "bot_stats"),
    ("diploma-translate.pdf - this is my bachelor diploma", None, "document_fix"),   # was filed as master's
]
bad = [(t, here, want, got) for t, here, want in CASES if (got := route(t, here)) != want]
assert not bad, "\n".join(f"{t!r} in {here}: expected {want}, got {got}" for t, here, want, got in bad)

# details
route("norway 2 - applied")
assert calls == [("applied", ("Norway", 2))], calls
route("Idea 10 - Learning stage", "music")
assert calls == [("understand", "Idea 10 - Learning stage", "music")], calls
route("83000 taxi")
assert ("card", "saved") in calls
assert route("undo 2", digest_batch=True) == "undo" and route("undo 2") == "free_text"   # undo needs something saved
assert route("applied") == "free_text"                                           # no letter written lately: chat
assert [n for _, n, _ in R.HANDLERS][:6] == ["lesson_signal", "pointer", "project_file_reply", "lesson_edit_reply", "finance_answer", "finance_answer_free"]
assert "ai_first" in [n for _, n, _ in R.HANDLERS]                                 # the AI decides after the exact rules
assert R.HANDLERS[-1][1] == "free_text"


# a handler that crashes is skipped, the message still gets handled
def broken(m):
    raise RuntimeError("boom")


R.HANDLERS.insert(0, (1, "broken", broken))
assert route("what projects do i have?") == "free_text"
R.HANDLERS.pop(0)
# ---- a voice note: transcribed, shown as one line, then routed like the same words typed
sent = []
tg = TG()
tg.download = lambda fid: b"ogg"
tg.send = lambda t: sent.append(t)
R._typing = lambda tg_, status=None: __import__("contextlib").nullcontext()
R.transcribe_voice = lambda agent, data: "norway 2 applied"
routed = []
real_on_text = R.on_telegram_text
R.on_telegram_text = lambda agent, tg_, text: routed.append(text)
R.on_telegram_voice(Agent(), tg, "fid", 12)
assert sent == ["🎙 norway 2 applied"] and routed == ["norway 2 applied"], (sent, routed)
R.transcribe_voice = lambda agent, data: ""
sent.clear(); routed.clear()
R.on_telegram_voice(Agent(), tg, "fid", 3)
assert routed == [] and "couldn't hear" in sent[0]
R.on_telegram_voice(Agent(), tg, "fid", 3600)
assert "min long" in sent[-1]                                                    # too long: not transcribed
R.on_telegram_text = real_on_text

# a copied Telegram message ("> M. A, [date]:" and a media mark) is the command it contains, never a client
COPIED = ("> M. A, [24 Dec 2026 at 18:19:47]:\n🖼 /letter phd\n\nOffer Description\nFRESCI is seeking a Doctoral "
          "Candidate.\nWhere to apply\nE-mail\ninfo@fre-sci.com\nRequirements\nResearch Field\nComputer science\n"
          "Education Level\nMaster Degree or equivalent\nEligibility criteria\n")
assert R._strip_copied_sender(COPIED).startswith("/letter phd"), R._strip_copied_sender(COPIED)[:40]
assert R._strip_copied_sender("MrSimple's Assistant - Linda, [24 Dec 2026 at 21:38:31]:\nhello") == "hello"
from linda.business import clients as CL  # noqa: E402
assert not CL.looks_like_client(COPIED) and not CL.looks_like_client(COPIED.split("\n", 1)[1])
assert CL.looks_like_client("Aziz Karimov\naziz@example.com\n12.03.1999")                   # a real client still is
print("all router tests passed")
