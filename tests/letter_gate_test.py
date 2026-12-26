"""Letters (linda/skills/phd.py start_letter) are always written, whatever the ad requires, with no question first;
every letter, package and email card says its sheet row.
Offline, fake AI and sheet. Run: python tests/letter_gate_test.py"""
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


# ---- 1. an ad that requires what he lacks (Norwegian): written at once, nothing asked, the caption says the sheet row
tg = TG()
run(lambda: phd.start_letter(ag, tg, "row 115"))
assert written == ["row 115"] and not tg.cards and offered == [("Sheet1", 115)], (written, tg.cards, offered)
assert "📋 Sheet: row 115" in tg.files[-1], tg.files[-1]
# ---- 2. a pasted ad not in the sheet says so
run(lambda: phd.start_letter(ag, tg, "pasted ad text " * 40))
assert len(written) == 2 and "📋 Not in the sheet yet" in tg.files[-1]
# ---- 3. an old 'Before I write it' card still in the chat: its buttons work, once
ag.store.set("letter:wait:a1", "row 115")
run(lambda: phd.letter_button(ag, tg, "lw:y:a1", 1, 5))
assert len(written) == 3 and phd.letter_button(ag, tg, "lw:y:a1", 1, 5) == "Done before"
ag.store.set("letter:wait:a2", "row 115")
assert phd.letter_button(ag, tg, "lw:n:a2", 1, 6) == "Skipped" and len(written) == 3
# ---- 5. the sheet line itself
assert phd.sheet_line({}, ("Sheet1", 115)) == "📋 Sheet: row 115"
assert phd.sheet_line({}, ("Norway", 3)) == "📋 Sheet: Norway row 3"
assert phd.sheet_line({}, None) == "📋 Not in the sheet yet"
print("all letter gate tests passed")
