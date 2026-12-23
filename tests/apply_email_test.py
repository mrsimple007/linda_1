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
assert not hasattr(M, "send") and "smtplib" not in open(M.__file__).read()      # it can not send at all
print("all apply email tests passed")
