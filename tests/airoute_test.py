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
for route in ("letter", "write", "week", "interview_prep", "applied", "deadlines", "file", "chat", "client", "ask"):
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
for route, text, via in (("file", "Renew the gym membership tomorrow", "chat"),     # file and chat: _free_text
                         ("chat", "My week was long and the gym plan is unclear", "chat"),
                         ("client", "Aziz Karimov\naziz@example.com\n12.03.1999", "client")):
    A.AI = ai({"route": route})
    m = msg(text)
    assert R.ai_first(m) is True and calls[-1] == (via, text), (route, calls[-1:])
seen.clear()
assert R.ai_first(msg("what's the weather in Tashkent?")) is False and not seen        # a plain question: no router
A.AI = ai({"route": "ask", "say": "Do you want the letter for row 233, or interview prep?"})
m = msg("233 pls")
assert R.ai_first(m) is True and "row 233" in m.tg.out[-1]
# ---- 3b. "give me a short about me for this position" as a reply to the letter: a short text, never a new letter
from linda.skills import phd as L  # noqa: E402
shorts = []
L.send_short = lambda agent, tg, request, what="": shorts.append((request, what)) or True
LINK = "https://arbeidsplassen.nav.no/stillinger/stilling/e8583513-203b-4790-acff-fe89cdfbe120"
A.AI = ai({"route": "write", "target": LINK})
m = msg("Give me short about me message for this position", "📎 ✍️ Cover letter · 348 words")
assert R.ai_first(m) is True and shorts[-1] == ("Give me short about me message for this position", LINK), shorts
assert "write" in seen[-1][0] and "NOT letter" in seen[-1][0]
A.AI = ai({"route": "write", "target": ""})                                        # no target: the replied message's
L.target_from_reply = lambda cfg, text, rows=None: "norway 3"
m = msg("Answer: why do you want this job? 100 words", "✍️ Cover letter\nLLM-operatør (Norway row 3)")
assert R.ai_first(m) is True and shorts[-1][1] == "norway 3", shorts
A.AI = ai({"route": "week"})
m = msg("Weekly plan\nhow far am I and what is left")
assert R.ai_first(m) is False and m.t == "/week", m.t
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
for old in ("read_and_file", "free_text"):
    assert names.index("ai_first") < names.index(old), old


# ---- 7. fixes from the review
# I1: secrets never reach the chat or the log
from linda import util  # noqa: E402
FAKE = "bot1234567890:AAH-fake_token_value_1234567890abc"
assert "AAH-fake" not in util.redact(f"HTTPSConnectionPool: Max retries exceeded with url: /{FAKE}/sendDocument")
assert util.redact("key=SECRET123&x=1 Bearer abc.def") .count("SECRET123") == 0
import io  # noqa: E402
buf = io.StringIO()
w = util.RedactingStream(buf)
w.write(f"[telegram] failed: {FAKE}\n")
assert "AAH-fake" not in buf.getvalue() and "[telegram] failed" in buf.getvalue()
# I1 / I2: a job's start message failing never locks the jobs; a failure shows no exception text
from linda.skills import phd  # noqa: E402


class BadTG:
    def __init__(self):
        self.said = []

    def send_styled(self, title, sections=(), footer="", icon="", intro=""):
        if "Writing" in intro:
            raise ConnectionError("Max retries exceeded with url: /" + FAKE + "/sendMessage")
        self.said.append(intro)


import time as _t  # noqa: E402
t = BadTG()
phd._background(t, "Motivation letter", lambda: (_ for _ in ()).throw(ConnectionError("url /" + FAKE + "/sendDocument")))
for _ in range(60):
    if phd._busy.acquire(blocking=False):
        phd._busy.release()
        break
    _t.sleep(0.05)
else:
    raise AssertionError("the job lock leaked")
assert t.said and all("AAH-fake" not in x and "sendDocument" not in x for x in t.said), t.said
# I3: the exact / stateful flows run before the AI
names = [n for _, n, _ in R.HANDLERS]
for exact in ("document_fix", "applications", "project_plan", "chess", "unsigned_amount", "clients_text",
              "finance_questions"):
    assert names.index(exact) < names.index("ai_first"), exact
for after in ("read_and_file", "bot_stats", "free_text"):
    assert names.index("ai_first") < names.index(after), after
# I4: 'file' goes the same way as before (with the plans / week hints): through _free_text
calls.clear()
A.AI = ai({"route": "file"})
m = msg("Plans: gym, read 20 pages")
assert R.ai_first(m) is True and calls[-1] == ("chat", "Plans: gym, read 20 pages")      # _free_text (fake) got it
# I5: Linda's question is remembered for his next message
logged = []
from linda.memory import history  # noqa: E402
history.log_turn = lambda cfg, text, lang, tools, reply, channel="": logged.append((text, reply, channel))
A.AI = ai({"route": "ask", "say": "Letter for row 233, or interview prep?"})
R.ai_first(msg("233 pls"))
assert logged and logged[-1] == ("233 pls", "Letter for row 233, or interview prep?", "telegram")
A.AI = ai({"route": "ask", "say": {"bad": 1}})
assert R.ai_first(msg("hmm")) is True                                                # a non-string question: no crash
# I7: 'applied' never marks a row the AI guessed
A.AI = ai({"route": "applied", "target": ""})
m = msg("I applied for the visa")
assert R.ai_first(m) is True and not m.t.startswith("/applied") and "which" in m.tg.out[-1].lower()
A.AI = ai({"route": "applied", "target": "norway 3"})
m = msg("applied to norway 3 today")
assert R.ai_first(m) is False and m.t == "/applied norway 3"
# I8: greetings and one-line questions skip the router; the router call is short
seen.clear()
A.AI = ai({"route": "chat"})
R.ai_first(msg("salom"))
assert not seen                                                                       # no AI call for a greeting
assert A.TIMEOUT <= 10
# M12: a pending confirmation is answered exactly, never routed
ag.pending_actions = [("delete", {})]
seen.clear()
assert R.ai_first(msg("confirm delete")) is False and not seen
ag.pending_actions = []
print("all airoute tests passed")
