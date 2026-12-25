"""The same long message twice is acted on once (linda/channels/telegram/repeat.py), and a short text he asks for is
written from his facts and the position (letters.write_short), never a whole letter. Offline, no AI.
Run: python tests/repeat_test.py"""
import pathlib
import sys

ROOT = next(p for p in pathlib.Path(__file__).resolve().parents if (p / "main.py").exists())
sys.path.insert(0, str(ROOT))
from linda.channels.telegram import repeat as R  # noqa: E402


class KV(dict):
    def get(self, k):
        return dict.get(self, k)

    def set(self, k, v):
        self[k] = v


class Ag:
    pass


ag = Ag()
ag.store, ag.cfg = KV(), {}
AD = "/letter phd\n\nOffer Description\nFRESCI is seeking a Doctoral Candidate.\n" + "Details of the project. " * 40
T0 = 1_000_000.0
# ---- 1. the first time: handled; the same again (or with 2 characters more) within 6 h: not handled
assert R.check(ag, AD, now=T0) == (AD, None)
text, at = R.check(ag, AD, now=T0 + 600)
assert text is None and at, at
assert R.check(ag, AD + "\n.", now=T0 + 900)[0] is None                          # a copy with a tiny difference
# ---- 2. 'again' on the first line: done anyway, without the word
again = R.check(ag, "again\n" + AD, now=T0 + 1200)
assert again == (AD, None), again[0][:20]
# ---- 3. after 6 hours, a short message, a different ad: handled
assert R.check(ag, AD, now=T0 + 7 * 3600)[0] == AD
assert R.check(ag, "233", now=T0 + 7 * 3600 + 5)[0] == "233"
assert R.check(ag, "233", now=T0 + 7 * 3600 + 6)[0] == "233"                    # short ones are never held back
OTHER = "/letter Norway 3\n\nLLM-operatør at AKVA group.\n" + "Another ad entirely, other words. " * 30
assert R.check(ag, OTHER, now=T0 + 7 * 3600 + 10)[0] == OTHER
# ---- 4. no store (tests, the voice path): always handled
bare = Ag()
assert R.check(bare, AD) == (AD, None)

# ---- 5. the short text: facts + the position, sent as one plain message; an ad it cannot read: facts only, said
from linda.skills import phd  # noqa: E402
from linda.skills.applications import letters as L  # noqa: E402
asked = []
L._phd._strong = lambda agent, system, user, temp=0.3, patience=240: (asked.append((system, user)) or
                                                                      ("I build and run LLM systems in production. " * 6,
                                                                       "groq"))
L._phd.context = lambda cfg, *s: "2. FACTS: Big Data/ML master."
L._ai_what = lambda agent, what: what
L.resolve = lambda cfg, what: ("LLM-operatør", "AKVA group", "We need an LLM operator.", "", "link", None, "")
r = L.write_short(ag, "Give me short about me message for this position", "norway 3")
assert r["title"] == "LLM-operatør" and "LLM systems" in r["text"] and not r["note"]
system, user = asked[-1]
assert "Big Data/ML" in system and "LLM operator" in user and "about me" in user


def unreadable(cfg, what):
    raise phd.InputProblem("Row 233 is on EURAXESS")


L.resolve = unreadable
r = L.write_short(ag, "Short summary for row 233", "233")
assert r["title"] == "" and "facts only" in r["note"]
assert "AD (excerpt)" not in asked[-1][1]
print("all repeat / short text tests passed")
