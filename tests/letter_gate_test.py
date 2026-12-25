"""Before a letter (linda/skills/phd.py start_letter): the ad's hard requirements his facts do not show are asked
about first (Write anyway / Skip, nothing written yet); every letter, package and email card says its sheet row.
Offline, fake AI and sheet. Run: python tests/letter_gate_test.py"""
import json
import pathlib
import sys
import time

ROOT = next(p for p in pathlib.Path(__file__).resolve().parents if (p / "main.py").exists())
sys.path.insert(0, str(ROOT))
from linda.skills import phd  # noqa: E402
from linda.skills.applications import letters as L  # noqa: E402


class KV(dict):
    def get(self, k):
        return dict.get(self, k)

    def set(self, k, v):
        self[k] = v


class Ag:
    pass


class TG:
    def __init__(self):
        self.files, self.cards, self.edits, self.styled = [], [], [], []

    def send_file(self, path, caption=""):
        self.files.append(caption)

    def send_buttons(self, html, rows, here=False, **kw):
        self.cards.append((html, rows))
        return 1

    def send_styled(self, title, sections=(), footer="", icon="", intro=""):
        self.styled.append(intro)

    def edit_message(self, chat_id, message_id, html, buttons=None):
        self.edits.append(html)

    def send(self, text):
        self.styled.append(text)


ag = Ag()
ag.store, ag.cfg = KV(), {"phd": {}}
phd._ai_what = L._ai_what = lambda agent, what: what
phd.letter_row = lambda cfg, what: ("Sheet1", 115) if "115" in what else None
phd._num = lambda cfg, tab: 1 if tab == "Sheet1" else 2
L.resolve = lambda cfg, what: ("PhD in Bio-AI", "NTNU", "You must speak Norwegian.", "", "link", None, "")
L._phd.context = lambda cfg, *s: "2. FACTS"
written = []
phd.write_letter = lambda agent, what: written.append(what) or {
    "path": "/tmp/x.docx", "letter": "text", "check": [], "mismatch": [], "words": 700, "title": "PhD in Bio-AI",
    "kind": "PhD", "uni": "NTNU", "deadline": None, "link": "https://x", "info": ""}
offered = []
phd.offer_email = lambda agent, tg, what, letter=None, ref=None, letter_text=None, email=True: offered.append(ref)


def run(fn):
    fn()
    for _ in range(100):                       # the job runs in its own thread
        if not phd._busy.locked():
            break
        time.sleep(0.02)
    time.sleep(0.05)


# ---- 1. a hard requirement he lacks: asked first, nothing written; the card names the sheet row
L.GAPS_AI = lambda agent, system, user: json.dumps({"gaps": ["Norwegian (required)"]})
tg = TG()
run(lambda: phd.start_letter(ag, tg, "row 115"))
assert not written and tg.cards, (written, tg.cards)
html, rows = tg.cards[-1]
assert "Norwegian (required)" in html and "row 115" in html and rows[0][0][1].startswith("lw:y:"), html
# ---- 2. Write anyway: written, with no second check; the caption says the sheet row
L.GAPS_AI = lambda agent, system, user: (_ for _ in ()).throw(AssertionError("checked twice"))
run(lambda: phd.letter_button(ag, tg, rows[0][0][1], 1, 5))
assert written == ["row 115"] and offered == [("Sheet1", 115)], (written, offered)
assert "📋 Sheet: row 115" in tg.files[-1], tg.files[-1]
assert phd.letter_button(ag, tg, rows[0][0][1], 1, 5) == "Done before"            # one tap only
# ---- 3. Skip: nothing written
L.GAPS_AI = lambda agent, system, user: json.dumps({"gaps": ["5 years of industry experience"]})
run(lambda: phd.start_letter(ag, tg, "row 115"))
skip = tg.cards[-1][1][0][1][1]
assert phd.letter_button(ag, tg, skip, 1, 6) == "Skipped" and len(written) == 1
# ---- 4. nothing missing (or no AI answer): written at once; a pasted ad not in the sheet says so
L.GAPS_AI = lambda agent, system, user: json.dumps({"gaps": []})
run(lambda: phd.start_letter(ag, tg, "pasted ad text " * 40))
assert len(written) == 2 and "📋 Not in the sheet yet" in tg.files[-1]
L.GAPS_AI = lambda agent, system, user: (_ for _ in ()).throw(RuntimeError("no model"))
run(lambda: phd.start_letter(ag, tg, "row 115"))
assert len(written) == 3
# ---- 5. the sheet line itself
assert phd.sheet_line({}, ("Sheet1", 115)) == "📋 Sheet: row 115"
assert phd.sheet_line({}, ("Norway", 3)) == "📋 Sheet: Norway row 3"
assert phd.sheet_line({}, None) == "📋 Not in the sheet yet"
print("all letter gate tests passed")
