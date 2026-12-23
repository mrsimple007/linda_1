"""Files sent to a project (linda/skills/project_files.py), offline with a fake AI and a fake Telegram: read, saved
into the project (a new one when named), the content plan's open dated items offered as tasks after a yes, 'which
project?' when unclear (buttons or a reply), undo, and the routing from the Projects topic.
Run: python tests/project_files_test.py"""
import datetime
import io
import json
import pathlib
import sys
import tempfile

ROOT = next(p for p in pathlib.Path(__file__).resolve().parents if (p / "main.py").exists())
sys.path.insert(0, str(ROOT))
from linda import agent as agent_mod  # noqa: E402
from linda.agent import Agent  # noqa: E402
from linda.config import defaults_only  # noqa: E402
from linda.store import Store  # noqa: E402
from linda.channels.telegram import common  # noqa: E402
from linda.channels.telegram import telegram as T  # noqa: E402
from linda.skills import project_files as PF  # noqa: E402

agent_mod.online = lambda: True


class FakeSpeaker:
    def say(self, text, lang="en"):
        pass


class FakeTG:
    def __init__(self, files):
        self.files, self.out, self.edits = files, [], []

    def download(self, fid):
        return self.files[fid]

    def send_buttons(self, html, rows, chat_id=None, here=False):
        self.out.append((html, rows))
        return 1

    def edit_message(self, chat_id, mid, html, buttons=None):
        self.edits.append((html, buttons))

    def send(self, text):
        self.out.append((text, []))

    def topic_id(self, key):
        return {"projects": 77}.get(key)


tmp = pathlib.Path(tempfile.mkdtemp())
cfg = defaults_only()
cfg.update(data_dir=str(tmp / "data"), db_path=str(tmp / "t.db"), downloads_dir=str(tmp))
(tmp / "data" / "projects").mkdir(parents=True)
(tmp / "data" / "projects" / "simple-quizzer-bot.md").write_text("# Simple Quizzer: progress log\n\n## Ideas\n- [ ] x\n")
ag = Agent(cfg, Store(cfg["db_path"]), FakeSpeaker(), None, None, tg=None)
proj = tmp / "data" / "projects"
REPLY = {}
asked = []


def fake_llm(agent, system, user, temp=0.2, **kw):
    asked.append(user)
    return json.dumps(REPLY)


common.llm_text = fake_llm
soon = datetime.date.today() + datetime.timedelta(days=13)
PLAN_MD = ("Qog'oz tarix content plan\n1 Ulugʻbek - Tue 5 January ✅ made\n"
           f"3 1518-yilgi raqs vabosi - Sat 9 January\n4 Antikythera - Sun 10 January\n").encode()

# ---- reading: text, Word, PDF, image (OCR), unknown
assert PF.read_text("plan.md", PLAN_MD).startswith("Qog'oz tarix")
assert PF.read_text("ru.txt", "Контент план".encode("cp1251")) == "Контент план"
import docx  # noqa: E402
d, buf = docx.Document(), io.BytesIO()
d.add_paragraph("Reel 5: Miwnay's letter")
t = d.add_table(rows=1, cols=2)
t.rows[0].cells[0].text, t.rows[0].cells[1].text = "6", "Voynich"
d.save(buf)
assert PF.read_text("plan.docx", buf.getvalue()) == "Reel 5: Miwnay's letter\n6 | Voynich"
assert PF.read_text("shot.png", b"png", ocr=lambda img, mime: f"seen {mime}") == "seen image/png"
assert PF.read_text("broken.pdf", b"not a pdf") == ""                           # logged, never raised

# ---- 1. the user's case: a .md in the Projects topic, caption names a NEW project -> created, plan saved, tasks offered
REPLY.update(project="Uzbek Europe", guess=None, section="content_plan", title="Reels content plan",
             tasks=[{"title": "Raqs vabosi", "due": str(soon)}, {"title": "Antikythera", "due": str(soon)},
                    {"title": "old one", "due": "2001-01-01"}, {"title": "no date", "due": ""}])
tg = FakeTG({"f1": PLAN_MD})
T._where.origin = ("-100", 77)                                                  # written in the group's Projects topic
assert PF.wants(tg, "plan.md", "") and not PF.wants(tg, "song.mp3", "")
T._where.origin = ("-100", 5)                                                   # another topic: only with project words
assert not PF.wants(tg, "plan.md", "nice") and PF.wants(tg, "plan.md", "Open the project Uzbek Europe")
assert PF.handle(ag, tg, "plan.md", "f1", "Open the project Uzbek Europe and save it to this")
assert "Open the project Uzbek Europe" in asked[-1] and "Qog'oz tarix" in asked[-1]
md = proj / "uzbek-europe.md"
body = md.read_text()
assert body.startswith("# Uzbek Europe") and "## Content plan" in body and "### Reels content plan" in body
assert "3 1518-yilgi raqs vabosi" in body and "uzbek-europe/files/" in body
saved = list((proj / "uzbek-europe" / "files").iterdir())
assert len(saved) == 1 and saved[0].read_bytes() == PLAN_MD
html, rows = tg.out[-1]
assert "(new project)" in html and "2 dated items" in html                      # past and undated ones dropped
rid = rows[0][0][1].split(":")[2]
assert [b[1] for b in rows[0]] == [f"pf:t:{rid}", f"pf:x:{rid}"] and rows[-1][0][1] == f"pf:u:{rid}"
assert not [r for r in ag.store.open_tasks()]                                   # nothing without the yes
PF.button(ag, tg, f"pf:t:{rid}", 1, 2)
titles = sorted(r[1] for r in ag.store.open_tasks())
assert titles == ["Antikythera", "Raqs vabosi"] and all(r[4] == "uzbek-europe" for r in ag.store.open_tasks())
assert "2 tasks added" in tg.edits[-1][0] and tg.edits[-1][1][0][0][1] == f"pf:u:{rid}"
PF.button(ag, tg, f"pf:t:{rid}", 1, 2)
assert "already made" in tg.edits[-1][0] and len(ag.store.open_tasks()) == 2    # a second tap adds nothing
PF.button(ag, tg, f"pf:u:{rid}", 1, 2)                                          # undo: project, file and tasks gone
assert not md.exists() and not (proj / "uzbek-europe").exists() and not ag.store.open_tasks()
PF.button(ag, tg, f"pf:u:{rid}", 1, 2)
assert "already handled" in tg.edits[-1][0]

# ---- 2. into an EXISTING project, as info: appended under its own section, the rest of the file kept; undo restores
REPLY.update(project="simple-quizzer-bot", section="info", title="Pricing notes", tasks=[])
tg = FakeTG({"f2": b"Price: 5$ a month"})
before = (proj / "simple-quizzer-bot.md").read_text()
assert PF.handle(ag, tg, "pricing.txt", "f2", "")
after = (proj / "simple-quizzer-bot.md").read_text()
assert after.startswith(before.rstrip()) and "## Info\n\n### Pricing notes" in after and "Price: 5$" in after
html, rows = tg.out[-1]
assert "new project" not in html and len(rows) == 1 and rows[0][0][0] == "↩️ Undo"   # no plan: no task buttons
PF.button(ag, tg, rows[0][0][1], 1, 2)
assert (proj / "simple-quizzer-bot.md").read_text() == before

# ---- 3. project not clear: asked, with buttons; a tap saves it there
REPLY.update(project=None, guess="Qog'oz tarix", section="info", title="Some notes", tasks=[])
tg = FakeTG({"f3": b"notes"})
assert PF.handle(ag, tg, "notes.md", "f3", "")
html, rows = tg.out[-1]
assert PF.ASK_PROJECT in html and not list(proj.glob("qog*"))
labels = [r[0][0] for r in rows]
assert labels == ["simple-quizzer-bot", "➕ New: Qog'oz tarix"], labels
PF.button(ag, tg, rows[1][0][1], 1, 2)                                          # the new one she guessed
assert (proj / "qog-oz-tarix.md").exists() and "Some notes" in (proj / "qog-oz-tarix.md").read_text()
assert "(new project)" in tg.edits[-1][0]

# ---- 4. ... or a reply with the name; a reply to something else is not taken
tg = FakeTG({"f4": b"more notes"})
assert PF.handle(ag, tg, "more.md", "f4", "")
assert not PF.reply(ag, tg, "Linda", "some other message")
assert PF.reply(ag, tg, "Linda", "📎 more.md: Some notes\n\n" + PF.ASK_PROJECT)
assert "more notes" in (proj / "linda.md").read_text()
assert not PF.reply(ag, tg, "Linda", PF.ASK_PROJECT)                            # nothing waits any more

# ---- 5. no AI answered: nothing is lost, it asks which project
REPLY.clear()
tg = FakeTG({"f5": b"x"})
assert PF.handle(ag, tg, "x.md", "f5", "")
assert PF.ASK_PROJECT in tg.out[-1][0]

# ---- 6. "save this to Uzbek Europe" sent first, the file after: the words count as its caption
REPLY.update(project="Uzbek Europe", section="info", title="t", tasks=[])
ag._pointer = ("save this to Uzbek Europe", __import__("time").time())
tg = FakeTG({"f6": b"y"})
assert PF.handle(ag, tg, "y.md", "f6", "")
assert "save this to Uzbek Europe" in asked[-1] and ag._pointer is None

# ---- 7. routing: a file in the Projects topic reaches here, not the documents filer or the caption-as-text path
from linda.channels.telegram import routing  # noqa: E402
T._where.origin = ("-100", 77)
REPLY.update(project="Uzbek Europe", section="info", title="routed", tasks=[])
tg = FakeTG({"f7": b"z"})
tg.chat_id = "1"
assert routing.on_telegram_file(ag, tg, "z.md", "f7", "Open the project Uzbek Europe and save it to this")
assert "routed" in (proj / "uzbek-europe.md").read_text()
assert routing.on_telegram_button(ag, tg, "pf:u:nothing", 1, 2) == "Done before"
# ---- 8. a plan TYPED in Projects (the user's real message): kept whole in the existing project, tasks offered
QOGOZ = """Open a project:
Qog'oz tarix Instagram reels:

Content plan is like that:
 1 Ulugʻbek, yulduzlar hukmdori (Ulugʻbek) - Tue 5 January ✅ made
 2 Samarqand qogʻozi siri (Samarkand paper) - Thu 7 January ✅ made
 3 1518-yilgi raqs vabosi (the dancing plague) - Sat 9 January
 4 2100 yillik «kompyuter» (Antikythera mechanism) - Sun 10 January
 16 Yozsiz yil: 1816 (the year without a summer) - Sun 31 January"""
assert PF.typed_plan(QOGOZ, "projects") and PF.typed_plan(QOGOZ, None)          # "project" on line 1: also privately
progress = "• Prep reels 4 - Done 23.12\n• Video Ulugbek - done 22.12\n• Quizzer reels ✅ 21.12\n• Carousel made 20.12"
assert not PF.typed_plan(progress, "projects")                                   # a progress update: the reader's
assert not PF.typed_plan("Reel ideas\nBeruniy 21 January\nTunguska 30 January\nRoanoke 26 January", "ideas")
assert PF.typed_plan("Reel ideas\nBeruniy 21 January\nTunguska 30 January\nRoanoke 26 January", "projects")
assert not PF.typed_plan("Open a project: Qog'oz tarix", "projects")             # one line: the reader makes it
assert not PF.typed_plan("/tasks\na\nb\nc", "projects")
(proj / "qog-oz-tarix-instagram-reels.md").write_text("# Qog'oz tarix Instagram reels: progress log\n\nAbout.\n")
REPLY.update(project="qog-oz-tarix-instagram-reels", guess=None, section="content_plan", title="Reels plan",
             tasks=[{"title": "Raqs vabosi", "due": str(soon)}])
tg = FakeTG({})
assert PF.handle_text(ag, tg, QOGOZ)
body = (proj / "qog-oz-tarix-instagram-reels.md").read_text()
assert "## Content plan\n\n### Reels plan" in body and "Typed in Telegram" in body and "Yozsiz yil: 1816" in body
assert not (proj / "qog-oz-tarix-instagram-reels").exists()                       # no file stored for typed text
html, rows = tg.out[-1]
assert html.startswith("📝 Your plan") and "1 dated items" in html and "new project" not in html
PF.button(ag, tg, rows[-1][0][1], 1, 2)                                          # undo: the project file as it was
assert (proj / "qog-oz-tarix-instagram-reels.md").read_text().endswith("About.\n")

# ---- 9. the router sends it there (before the reader), and an unclear one asks, saying "Your plan"
from linda.channels.telegram import understand  # noqa: E402
understand.handle = lambda *a, **k: (_ for _ in ()).throw(AssertionError("the reader must not get a typed plan"))
T._where.origin = ("-100", 77)
tg = FakeTG({})
tg.chat_id = "1"
REPLY.update(project=None, guess="Qog'oz tarix", tasks=[])
m = routing.route(ag, tg, QOGOZ)
assert m.handled_by == "project_plan" and tg.out[-1][0].startswith("Your plan") and PF.ASK_PROJECT in tg.out[-1][0]
# ---- 10. the same plan sent twice (again while the AI was slow): one copy, and a word that it came again
T._where.origin = ("-100", 77)
REPLY.update(project="Uzbek Europe", guess=None, section="content_plan", title="Twice", tasks=[])
tg = FakeTG({"d1": b"same bytes", "d2": b"same bytes"})
TWICE = "Plan:\n1 a - 5 January\n2 b - 6 January\n3 c - 7 January"
assert PF.handle_text(ag, tg, TWICE) and PF.handle_text(ag, tg, TWICE)
assert (proj / "uzbek-europe.md").read_text().count("### Twice") == 1 and "came again" in tg.out[-1][0]
assert PF.handle(ag, tg, "a.md", "d1", "") and PF.handle(ag, tg, "b.md", "d2", "")   # the same file, renamed
assert (proj / "uzbek-europe.md").read_text().count("### Twice") == 2 and "same file" in tg.out[-1][0]
_, rows = tg.out[-2]
PF.button(ag, tg, rows[-1][0][1], 1, 2)                                         # undone: sending it again saves it
assert PF.handle(ag, tg, "a.md", "d1", "") and (proj / "uzbek-europe.md").read_text().count("### Twice") == 2
# ---- 11. a slow answer: the status line becomes "still on it, no need to send it again"
import time as _t  # noqa: E402


class StatusTG(FakeTG):
    def typing(self):
        pass

    def send_status(self, text):
        self.out.append((text, []))
        return 42

    def delete_message(self, mid):
        self.out.append(("deleted", mid))

    def _dest(self):
        return {"chat_id": "-100"}


routing.SLOW_S = 2.5
tg = StatusTG({})
with routing._typing(tg, routing.STATUS["file"]):
    _t.sleep(9)
assert tg.out[0][0] == "📎 Reading the file…" and tg.edits[-1][0] == routing.SLOW and tg.out[-1] == ("deleted", 42)
tg = StatusTG({})
with routing._typing(tg, "⏳ Looking into it…"):
    _t.sleep(2.2)
assert not tg.edits                                                              # a quick answer: never "slow"
print("all project file tests passed")
