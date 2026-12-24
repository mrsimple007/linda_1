"""A job or PhD ad, however it comes (copied, forwarded, pasted, a photo caption): Linda reads the whole message for
what he wants (linda/skills/applications/intent.py). A letter wish anywhere → the letter; no wish → one-tap question;
unclear words → one AI call. Never a client, never a project file. Run: python tests/job_ad_test.py"""
import json
import pathlib
import sys

ROOT = next(p for p in pathlib.Path(__file__).resolve().parents if (p / "main.py").exists())
sys.path.insert(0, str(ROOT))
from linda.skills.applications import intent as I  # noqa: E402

AD = ("Offer Description\nFRESCI is seeking a Doctoral Candidate to join a Marie Skłodowska-Curie Doctoral Network.\n"
      "Where to apply\nE-mail\ninfo@fre-sci.com\nRequirements\nResearch Field\nComputer science\nEducation Level\n"
      "Master Degree or equivalent\nSkills/Qualifications\n • Strong programming discipline.\nSpecific Requirements\n"
      " 2 Motivation Letter (detailing fit to the project and interest in MSCA training).\nEligibility criteria\n"
      " 1 Doctoral Status Rule: no PhD yet.\nWebsite for additional job details\nhttps://www.fre-sci.com/join-us\n")

# ---- 1. what is an ad
assert I.is_job_ad(AD)
assert not I.is_job_ad("Requirements for the trip: passport, tickets")                    # one marker, short
assert not I.is_job_ad("Aziz Karimov\naziz@example.com\n12.03.1999")

# ---- 2. the wish, wherever it is
copied = "> M. A, [24 Dec 2026 at 18:19:47]:\n🖼 /letter phd\n\n" + AD + "\n\nLetter"
for text in (copied, AD + "\nLetter", "/letter phd\n" + AD, "Write a cover letter for this\n" + AD,
             AD + "\nmotivatsion xat yozib ber", AD + "\nсопроводительное письмо пожалуйста", "letter\n" + AD):
    assert I.wish(text) == "letter", text[-60:]
assert I.wish(AD) is None                                    # "Motivation Letter" inside the ad is not his wish
assert I.wish(AD + "\nsave this") == "save" and I.wish("saqla\n" + AD) == "save"
# the ad itself, without his words and the copy headers
clean = I.ad_text(copied)
assert clean.startswith("Offer Description") and not clean.rstrip().endswith("Letter") and "/letter" not in clean

# ---- 3. unclear words around an ad: one AI call decides; no AI answer → ask him
asked = []
assert I.decide(AD + "\ndo the usual for Barcelona one", llm=lambda s, u: asked.append(u) or '{"wish": "letter"}') == "letter"
assert asked and "do the usual" in asked[-1]
assert I.decide(AD + "\nhmm what about this one", llm=lambda s, u: "") is None
assert I.decide(AD, llm=lambda s, u: (_ for _ in ()).throw(AssertionError("no AI for a bare ad"))) is None

# ---- 4. the router: before every old rule; a letter wish becomes /letter; no wish: the one-tap question
from linda.channels.telegram import routing as R  # noqa: E402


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

    def send_buttons(self, html, rows, chat_id=None, **kw):
        self.out.append((html, rows))
        return 1

    def edit_message(self, *a, **k):
        self.out.append(("edit", a))

    def topic_id(self, key):
        return None


ag = Ag()
ag.store, ag.cfg = KV(), {}
ag._fin_pending = None
tg = TG()
m = R.Msg.__new__(R.Msg)
m.agent, m.tg, m.t, m.here, m.reply, m.where, m.handled_by = ag, tg, copied, None, "", "", None
assert R.job_ad(m) is False and m.t.startswith("/letter ") and "FRESCI" in m.t           # handed on as /letter
assert "job_ad" not in [n for _, n, _ in R.HANDLERS] and callable(R.job_ad)       # now the fallback when no AI
m.t = AD
I.AI = lambda agent, s, u: ""                                                            # (no AI in the test)
assert R.job_ad(m) is True
html, rows = tg.out[-1]
assert "job ad" in html.lower() and [b[0] for b in rows[0]] == ["✍️ Letter + package", "💾 Save the ad", "✖ Nothing"]
rid = rows[0][0][1].split(":")[2]
assert json.loads(ag.store.get(f"jobad:{rid}"))["ad"].startswith("Offer Description")
# ---- 5. never a client, never a project file
from linda.business import clients  # noqa: E402
from linda.skills import project_files  # noqa: E402
assert not clients.looks_like_client(AD)


class FileTG(TG):
    pass


from linda.channels.telegram import telegram as T  # noqa: E402
T._where.origin = ("111", None)
assert not project_files.wants(FileTG(), "photo-1.jpg", AD)                                 # "project" inside an ad

print("all job ad tests passed")
