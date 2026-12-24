"""Linda understands first (linda/channels/telegram/airoute.py): one AI call reads the message with the message he
replies to and his last turns, and decides what it is for; exact rules (commands, buttons, money, answers to her own
questions) never reach it; AI down → the old rules, with the ad guard. Offline, fake AI. Run: python tests/airoute_test.py"""
import json
import pathlib
import sys

ROOT = next(p for p in pathlib.Path(__file__).resolve().parents if (p / "main.py").exists())
sys.path.insert(0, str(ROOT))
from linda.channels.telegram import airoute as A, routing as R  # noqa: E402


class KV(dict):
    def get(self, k):
        return dict.get(self, k)

    def set(self, k, v):
        self[k] = v


class Ag:
    pass


class TG:
    def __init__(self):
        self.out = []

    def send(self, text):
        self.out.append(text)

    def send_buttons(self, html, rows, chat_id=None, **kw):
        self.out.append(html)
        return 1

    def topic_id(self, key):
        return None


ag = Ag()
ag.store, ag.cfg, ag._fin_pending = KV(), {"db_path": "/nonexistent/x.db"}, None
DEADLINES = ("🎓 Applications\nNext open deadlines\n1. 31 Dec (in 7 days) | Spain | Doctoral Candidate (PhD Student) — "
             "MSCA Employment Contract | link (row 233)\n2. 3 Jan | AKVA group | LLM-operatør | link (Norway row 3)")


def msg(text, reply=""):
    m = R.Msg.__new__(R.Msg)
    m.agent, m.tg, m.t, m.here, m.reply, m.where, m.handled_by = ag, TG(), text, None, reply, "", None
    return m


seen = []


def ai(answer):
    def f(agent, system, user):
        seen.append((system, user))
        return json.dumps(answer) if isinstance(answer, dict) else answer
    return f


# ---- 1. the reply to the deadlines card: "1" is row 233, and "prep" means the application
A.AI = ai({"route": "letter", "target": "233"})
m = msg("Lets prep for 1 MSCA 233", DEADLINES)
assert R.ai_first(m) is False and m.t == "/letter 233", m.t                         # handed on to the command
system, user = seen[-1]
assert "row 233" in user and "Lets prep for 1 MSCA 233" in user                      # it saw the card he replied to
for route in ("letter", "interview_prep", "applied", "deadlines", "file", "chat", "client", "ask"):
    assert route in system, route
# ---- 2. a pasted ad with a wish: the ad goes to the letter
AD = ("> M. A, [24 Dec 2026 at 18:19:47]:\n🖼 /letter phd\n\nOffer Description\nFRESCI is seeking a Doctoral Candidate.\n"
      "Where to apply\nE-mail\ninfo@fre-sci.com\nRequirements\nResearch Field\nComputer science\nEducation Level\n"
      "Master Degree\nEligibility criteria\nno PhD yet\n" + "More details. " * 30 + "\nLetter")
A.AI = ai({"route": "letter", "target": "pasted"})
m = msg(AD)
assert R.ai_first(m) is False and m.t.startswith("/letter ") and "FRESCI" in m.t and not m.t.rstrip().endswith("Letter")
# ---- 3. other routes go straight to their flow
calls = []
from linda.channels.telegram import understand, chat  # noqa: E402
from linda.business import clients  # noqa: E402
understand.handle = lambda agent, tg, text, where="", here=None, hints="": calls.append(("file", text)) or True
R._free_text = lambda agent, tg, text: calls.append(("chat", text)) or True
clients.telegram_text = lambda agent, tg, text: calls.append(("client", text)) or True
for route, text in (("file", "Renew the gym membership tomorrow"), ("chat", "what's the weather in Tashkent"),
                    ("client", "Aziz Karimov\naziz@example.com\n12.03.1999")):
    A.AI = ai({"route": route})
    m = msg(text)
    assert R.ai_first(m) is True and calls[-1] == (route, text), (route, calls[-1:])
A.AI = ai({"route": "ask", "say": "Do you want the letter for row 233, or interview prep?"})
m = msg("233 pls")
assert R.ai_first(m) is True and "row 233" in m.tg.out[-1]
# ---- 4. exact rules never reach the AI
seen.clear()
A.AI = ai({"route": "file"})
for text in ("/tasks", "+50000 taxi", "undo 2"):
    m = msg(text)
    assert R.ai_first(m) is False and not seen, text
# ---- 5. AI down: the old rules, with the ad guard (an ad is never a client)
A.AI = ai("")
m = msg(AD.replace("/letter phd", "").replace("\nLetter", ""))
assert R.ai_first(m) is True and "job ad" in m.tg.out[-1].lower()                    # asked, not filed as a client
m = msg("Renew the gym membership tomorrow")
assert R.ai_first(m) is False                                                         # the old chain takes it
# ---- 6. the router order: exact rules, then the AI, then the old rules
names = [n for _, n, _ in R.HANDLERS]
assert "job_ad" not in names
for exact in ("lesson_signal", "pointer", "project_file_reply", "lesson_edit_reply", "finance_answer", "undo"):
    assert names.index(exact) < names.index("ai_first"), exact
for old in ("document_fix", "applications", "project_plan", "read_and_file", "clients_text", "free_text"):
    assert names.index("ai_first") < names.index(old), old

print("all airoute tests passed")
