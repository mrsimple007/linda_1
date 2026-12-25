"""Application documents and the email draft (applications/documents.py, mailer.py), offline: fake AI, fake Gmail.
Run: python tests/apply_email_test.py"""
import email
import json
import pathlib
import sys
import tempfile

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from linda.skills import phd  # noqa: E402
from linda.skills.applications import documents as D, mailer as M  # noqa: E402

tmp = pathlib.Path(tempfile.mkdtemp())
cfg = {"data_dir": str(tmp)}

# ---- kinds from the caption first, then the file name; a new CV replaces the old one
K = D.kind_of
assert K("scan_001.pdf", "my master transcript") == "master_transcript"
assert K("CV_Muslimbek_2026.pdf") == "cv" and K("IELTS.pdf") == "language" and K("x.pdf", "Lebenslauf") == "cv"
assert K("Bachelor_diploma.pdf") == "bachelor_diploma" and K("random.pdf") == "other"
D.save(cfg, "CV_old.pdf", b"old")
D.save(cfg, "CV_new.pdf", b"new")
D.save(cfg, "cert1.pdf", b"a", "certificate")
D.save(cfg, "cert2.pdf", b"b", "certificate")
items = D.listing(cfg)
assert [p.name for p in items["cv"]] == ["cv__CV_new.pdf"] and len(items["certificate"]) == 2
assert D.summary(cfg)[0].startswith("• Certificate") or any(x.startswith("• CV: CV_new.pdf") for x in D.summary(cfg))
assert D.is_document("a.PDF") and not D.is_document("game.pgn")

# ---- the AI files a document from its name, caption and first page; a correction refiles it
import linda.channels.telegram.common as common  # noqa: E402
seen = []
common.llm_text = lambda agent, system, user, temp=0.2, **kw: (seen.append(user), '{"kind": "bachelor_diploma", "sure": false}')[1]
A0 = type("A0", (), {"cfg": cfg})()
assert D.classify(A0, "diploma-translate-color.pdf", "My transcripts bachelors and masters degree", b"") == (
    "bachelor_diploma", False)
assert "HE WROTE: My transcripts" in seen[-1] and "(no text: a scan)" in seen[-1]
common.llm_text = lambda agent, system, user, temp=0.2, **kw: '{"kind": "other", "sure": true}'
assert D.classify(A0, "photo-20261223-122917.jpg", "My Zagran passport copy") == ("passport", False)   # caption wins
assert D.classify(A0, "photo-20261223-122917.jpg", "taxi receipt") == ("other", True)
common.llm_text = lambda agent, system, user, temp=0.2, **kw: '{"kind": "nonsense"}'
assert D.classify(A0, "IELTS.pdf")[0] == "language"                                  # unknown answer: the word list
D.save(cfg, "diploma-translate-color.pdf", b"scan", kind="master_diploma")
assert D.find_names(cfg, "diploma-translate-color.pdf is my BACHELOR diploma") == ["diploma-translate-color.pdf"]
D.refile(cfg, "diploma-translate-color.pdf", "bachelor_diploma")
assert [p.name for p in D.listing(cfg)["bachelor_diploma"]] == ["bachelor_diploma__diploma-translate-color.pdf"]
assert "master_diploma" not in D.listing(cfg)

# ---- the address applications go to (not no-reply / privacy ones)
ad = ("Questions: contact prof.x@ntnu.no. Please send your application (CV, transcripts) to jobs@akva.no. "
      "Privacy: gdpr@akva.no. Automatic mail from noreply@jobbnorge.no.")
assert M.recipients(ad) == ["jobs@akva.no", "prof.x@ntnu.no"]
assert M.recipients("Apply through our portal.") == []

# ---- building the draft: letter + the documents the ad asks for, missing ones reported
letters = tmp / "phd" / "letters"
letters.mkdir(parents=True)
(letters / "Cover letter - AKVA group - LLM-operatør.docx").write_bytes(b"letter")
phd.resolve = lambda cfg, what: ("LLM-operatør", "AKVA group", ad, "REF-7", "https://x", None, "Job · Fit 5")
phd._ai_what = lambda agent, what: what
phd.context = lambda cfg, *s: "facts"
phd._llm = lambda agent, system, user, temp=0.1: json.dumps(
    {"attach": ["cv", "certificate", "bogus"], "missing": ["Master's transcript"], "by_email": True,
     "subject": "Application: LLM-operatør (REF-7)",
     "body": "Dear Sir/Madam,\n\nI apply for LLM-operatør — REF-7.\n\nYours faithfully,\nMuslimbek"})


class Agent:
    pass


ag = Agent()
ag.cfg = cfg
r = M.build(ag, "norway 3")
assert r["to"] == ["jobs@akva.no", "prof.x@ntnu.no"] and r["subject"] == "Application: LLM-operatør (REF-7)"
assert r["attached"][0].startswith("Cover letter - AKVA") and "CV_new.pdf" in r["attached"]
assert "cert1.pdf" in r["attached"] and "bogus" not in " ".join(r["attached"])
assert r["missing"] == ["Master's transcript"] and r["by_email"]
msg = r["email"]
assert msg["To"] == "jobs@akva.no" and "—" not in msg.get_body(("plain",)).get_content()   # tidied: no dashes
assert len(list(msg.iter_attachments())) == 4


# ---- the draft goes to Gmail's Drafts (any interface language), never sent
class Box:
    def __init__(self):
        self.appended = None

    def list(self):
        return "OK", [b'(\\HasNoChildren) "/" "INBOX"', b'(\\Drafts \\HasNoChildren) "/" "[Gmail]/Chernoviki"']

    def append(self, folder, flags, date, data):
        from email.header import decode_header, make_header
        self.appended = (folder, flags, str(make_header(decode_header(email.message_from_bytes(data)["Subject"]))))
        return "OK", [b"APPEND completed"]

    def logout(self):
        pass


box = Box()
assert M.save_draft(msg, connect=lambda: box) == "[Gmail]/Chernoviki"
assert box.appended == ('"[Gmail]/Chernoviki"', "\\Draft", "Application: LLM-operatør (REF-7)")

# ---- the approval card: Approve sends ONE email and marks the row; draft / decline send nothing; expiry
class Store(dict):
    def get(self, k):
        return dict.get(self, k)

    def set(self, k, v):
        self[k] = v


class TG:
    def __init__(self):
        self.cards, self.edits = [], []

    def send_buttons(self, text, buttons, chat_id=None, **kw):
        self.cards.append((text, buttons))
        return 1

    def edit_message(self, chat_id, mid, text):
        self.edits.append(text)


ag.store = Store()
sent, drafts, marks = [], [], []
M.send = lambda msg, connect=None: sent.append(msg["To"])
M.save_draft = lambda msg, connect=None: drafts.append(msg["Subject"]) or "[Gmail]/Drafts"


class FakeSheet:
    def __init__(self, cfg, tab=None):
        self.tab = tab

    def mark_applied(self, row, day=None):
        marks.append((self.tab, row))
        return "Applied - 23.12.2026", "LLM-operatør", ""


phd.Sheet = FakeSheet
tg = TG()
assert phd.offer_email(ag, tg, "norway 3", ref=("Norway", 3))
text, buttons = tg.cards[-1]
assert "To: jobs@akva.no" in text and "Master's transcript" in text and "<blockquote>" in text
datas = [d for row in buttons for _, d in row]
assert [d.split(":")[1] for d in datas] == ["a", "s", "d"]
pid = datas[0].split(":")[2]
assert phd.email_button(ag, tg, f"em:a:{pid}", 1, 1) == "Sent"
assert sent == ["jobs@akva.no"] and marks == [("Norway", 3)] and "✅ Sent to jobs@akva.no" in tg.edits[-1]
assert phd.email_button(ag, tg, f"em:a:{pid}", 1, 1) == "Expired" and sent == ["jobs@akva.no"]   # never twice
phd.offer_email(ag, tg, "norway 3")
pid2 = tg.cards[-1][1][0][0][1].split(":")[2]
assert phd.email_button(ag, tg, f"em:d:{pid2}", 1, 1) == "Declined" and len(sent) == 1
phd.offer_email(ag, tg, "norway 3")
pid3 = tg.cards[-1][1][0][0][1].split(":")[2]
assert phd.email_button(ag, tg, f"em:s:{pid3}", 1, 1) == "Saved as draft" and drafts and len(sent) == 1
phd.offer_email(ag, tg, "norway 3")
pid4 = tg.cards[-1][1][0][0][1].split(":")[2]
pkg = json.loads(ag.store[f"email:pending:{pid4}"])
pkg["at"] -= 4 * 86400
ag.store[f"email:pending:{pid4}"] = json.dumps(pkg)
assert phd.email_button(ag, tg, f"em:a:{pid4}", 1, 1) == "Expired" and len(sent) == 1   # 3 days: expired
# an ad that wants its online form: no card from /letter (only /email forces one, without Approve when no address)
phd._llm = lambda agent, system, user, temp=0.1: json.dumps({"attach": [], "missing": [], "by_email": False,
                                                             "subject": "x", "body": "Dear Sir/Madam,"})
n = len(tg.cards)
assert phd.offer_email(ag, tg, "norway 3") is False and len(tg.cards) == n
assert M.build(ag, "norway 3", letter=next(letters.glob("*.docx")), letter_text="Dear committee, " * 40)["package"] is None     # a portal: no package
phd.resolve = lambda cfg, what: ("LLM-operatør", "AKVA group", "Apply via the portal.", "", "https://x", None, "")
assert phd.offer_email(ag, tg, "norway 3", force=True)
assert [d.split(":")[1] for row in tg.cards[-1][1] for _, d in row] == ["s", "d"]            # no address: no Approve
# a sent application whose sheet row is not known: Linda asks which row (one tap marks it), never silence
import datetime as _dt  # noqa: E402
AD2 = ("FRESCI is seeking a Doctoral Candidate (PhD student) in a Marie Curie network. MSCA employment contract. "
       "Apply by e-mail: info@fre-sci.com. " + "x " * 250)
phd.resolve = lambda cfg, what: ("FRESCI is seeking a Doctoral Candidate", "", AD2, "", "https://www.fre-sci.com", None, "")
phd._llm = lambda agent, system, user, temp=0.1: json.dumps({"attach": [], "missing": [], "by_email": True,
                                                             "subject": "Application", "body": "Dear Sir/Madam,"})
phd.deadlines = lambda cfg, n=5, today=None, **kw: [
    {"title": "Doctoral Candidate (PhD Student) — MSCA Employment Contract", "tab": "Sheet1", "row": 233,
     "date": _dt.date(2027, 3, 1), "uni": "Spain", "link": ""},
    {"title": "PhD Candidate in Reliability Science for AI", "tab": "Sheet1", "row": 117,
     "date": _dt.date(2027, 1, 10), "uni": "NTNU", "link": ""},
    {"title": "Data engineer at a bank", "tab": "Norway", "row": 4, "date": _dt.date(2027, 1, 10), "uni": "x", "link": ""}]
phd.ref_label = lambda cfg, ref: f"row {ref[1]}"
assert M.build(ag, "pasted ad text", letter=next(letters.glob("*.docx")), letter_text="Dear committee, " * 40)["package"]        # by email: the package
assert phd.offer_email(ag, tg, "pasted ad text", letter=next(letters.glob("*.docx")))
pid5 = [d for row in tg.cards[-1][1] for _, d in row][0].split(":")[2]
marks.clear()
assert phd.email_button(ag, tg, f"em:a:{pid5}", 1, 1) == "Sent" and not marks
ask, rows = tg.cards[-1]
assert "Which row" in ask and rows[0][0][1].startswith("ar:") and "233" in rows[0][0][0], (ask, rows)
assert rows[-1][0][0] == "Not in the sheet" and len(rows) <= 4
assert "Data engineer" not in " ".join(b[0] for r in rows for b in r)            # unrelated rows not offered
assert phd.applied_button(ag, tg, rows[0][0][1], 1, 2) and marks == [("Sheet1", 233)] and "233" in tg.edits[-1]
assert phd.applied_button(ag, tg, rows[0][0][1], 1, 2) == "Done before" and len(marks) == 1   # never twice
print("all apply email tests passed")
