"""The application package (linda/skills/applications/package.py): the letter as a PDF page, the stored documents
merged in the ad's order, images as pages, a checklist; offline. Run: python tests/package_test.py"""
import pathlib
import sys
import tempfile

ROOT = next(p for p in pathlib.Path(__file__).resolve().parents if (p / "main.py").exists())
sys.path.insert(0, str(ROOT))
from fpdf import FPDF  # noqa: E402
from pypdf import PdfReader  # noqa: E402
from linda.config import defaults_only  # noqa: E402
from linda.skills.applications import documents, package as PK  # noqa: E402

tmp = pathlib.Path(tempfile.mkdtemp())
cfg = defaults_only()
cfg.update(data_dir=str(tmp / "data"))
docs = documents.folder(cfg)
docs.mkdir(parents=True, exist_ok=True)


def pdf(path, text, pages=1):
    f = FPDF()
    for i in range(pages):
        f.add_page()
        f.set_font("Helvetica", size=14)
        f.cell(0, 10, f"{text} {i + 1}")
    f.output(str(path))


pdf(docs / "cv__CV_Muslimbek.pdf", "CVPAGE", 2)
pdf(docs / "master_transcript__transcript.pdf", "TRANSCRIPTPAGE")
pdf(docs / "recommendation__ref_a.pdf", "REFAPAGE")
pdf(docs / "recommendation__ref_b.pdf", "REFBPAGE")
pdf(docs / "publication_list__pubs.pdf", "PUBSPAGE")
(docs / "language__broken.pdf").write_bytes(b"not a pdf at all")                    # unreadable: skipped
(docs / "thesis__thesis.docx").write_bytes(b"PK..")                                  # .docx: skipped, listed
img = FPDF()                                                                          # a photo document
png = tmp / "scan.png"
import struct, zlib  # noqa: E402,E401


def tiny_png(p):
    raw = b"".join(b"\x00" + b"\xff\x00\x00" * 4 for _ in range(4))
    def chunk(t, d):
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xffffffff)
    p.write_bytes(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 4, 4, 8, 2, 0, 0, 0))
                  + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))


tiny_png(docs / "bachelor_diploma__diploma.png")

LETTER = ("FRESCI, Recruitment Committee\n\nDear Members of the Recruitment Committee,\n\nI am applying for the "
          "Marie Skłodowska-Curie position. Bias within ±30 seconds. Привет.\n\nYours faithfully,\nMuslimbek")
out = tmp / "pkg.pdf"
r = PK.build(cfg, LETTER, ["publication_list", "recommendation", "cv", "master_transcript", "bachelor_diploma",
                           "language", "thesis"], out)
pages = [p.extract_text() or "" for p in PdfReader(str(out)).pages]
order = []
for t in pages:
    for tag in ("CVPAGE", "Dear Members", "TRANSCRIPTPAGE", "REFAPAGE", "REFBPAGE", "PUBSPAGE"):
        if tag in t and tag not in order:
            order.append(tag)
assert order == ["CVPAGE", "Dear Members", "TRANSCRIPTPAGE", "REFAPAGE", "REFBPAGE", "PUBSPAGE"], order
assert "Skłodowska" in " ".join(pages) and "±30" in " ".join(pages)                  # non-Latin text kept
labels = [label for label, _ in r["parts"]]
assert labels[:2] == ["CV", "Motivation letter"] and "Bachelor's diploma" in labels, labels
assert sorted(r["skipped"]) == ["broken.pdf", "thesis.docx"], r["skipped"]
assert len(pages) == r["pages"] == 2 + 1 + 1 + 1 + 1 + 1 + 1                            # cv 2, letter 1, image 1 ...
# the checklist
lines = PK.checklist(r, missing=["Code sample or technical note", "Referee contact details"])
assert lines[0].startswith("✅ CV") and any(l.startswith("⚠️ Code sample") for l in lines)
assert any("Could not be added" in l and "thesis.docx" in l for l in lines)
# nothing stored but the letter: still a package
empty = defaults_only()
empty.update(data_dir=str(tmp / "empty"))
r2 = PK.build(empty, LETTER, ["cv"], tmp / "pkg2.pdf")
assert r2["pages"] >= 1 and [l for l, _ in r2["parts"]] == ["Motivation letter"]
assert any(l.startswith("⚠️ CV") for l in PK.checklist(r2, missing=[], wanted=["cv"]))


# ---- wired in: the email carries ONE PDF; the card shows the checklist; no Gmail: the PDF and checklist still come
import json  # noqa: E402
from linda.skills import phd  # noqa: E402
from linda.skills.applications import letters as LT, mailer as M  # noqa: E402
letters_dir = tmp / "data" / "phd" / "letters"
letters_dir.mkdir(parents=True, exist_ok=True)
(letters_dir / "Motivation letter - FRESCI - Doctoral Candidate.docx").write_bytes(b"x")
AD = "Where to apply E-mail info@fre-sci.com. Send CV, motivation letter, transcripts, referees, a code sample."
phd.resolve = lambda cfg, what: ("Doctoral Candidate", "FRESCI", AD, "", "https://www.fre-sci.com/join-us", None, "")
phd._ai_what = lambda agent, what: what
phd.context = lambda cfg, *s: "facts"
phd._llm = lambda agent, system, user, temp=0.1: json.dumps(
    {"attach": ["cv", "master_transcript", "recommendation"], "missing": ["Code sample or technical note"],
     "by_email": True, "subject": "Application: Doctoral Candidate", "body": "Dear Members,\n\nPlease find attached."})


class Ag:
    pass


ag = Ag()
ag.cfg = cfg
r = M.build(ag, "x", letter_text=LETTER)
assert len(r["files"]) == 1 and r["files"][0].endswith(".pdf") and r["package"]["pages"] >= 5
assert any(l.startswith("⚠️ Code sample") for l in r["checklist"])
assert len(list(r["email"].iter_attachments())) == 1


class TG:
    def __init__(self):
        self.files, self.cards = [], []

    def send_file(self, path, caption=""):
        self.files.append((path, caption))

    def send_buttons(self, html, rows, chat_id=None, **kw):
        self.cards.append((html, rows))
        return 1


class KV(dict):
    def get(self, k):
        return dict.get(self, k)

    def set(self, k, v):
        self[k] = v


ag.store = KV()
tg = TG()
assert LT.offer_email(ag, tg, "x", letter_text=LETTER)
assert tg.files and tg.files[0][0].endswith(".pdf") and "Application package" in tg.files[0][1]
html, rows = tg.cards[-1]
assert "📦" in html and "✅ CV" in html and "⚠️ Code sample" in html and rows[0][0][0] == "✅ Approve & send"
tg2 = TG()
assert LT.offer_email(ag, tg2, "x", letter_text=LETTER, email=False) is False          # no Gmail: no email card...
assert tg2.files and tg2.cards and not tg2.cards[-1][1] and "✅ CV" in tg2.cards[-1][0]   # ...the PDF and checklist
# the AI gave nothing: the usual documents, and a real email text, not "application for phd"
phd._llm = lambda agent, system, user, temp=0.1: ""
r = M.build(ag, "x", letter_text=LETTER)
assert "CV" in [l for l, _ in r["package"]["parts"]] and "Doctoral Candidate" in r["body"] and "FRESCI" in r["body"]
# a tighter letter
assert LT.LETTER_KINDS["PhD"][3] == (650, 800) and LT.LETTER_KINDS["Job"][3] == (330, 450)   # his choice: full length
for rule in ("never repeat", "address", "doctoral network"):
    assert rule in LT.LETTER_SYS.lower(), rule
assert "honest" not in LT.LETTER_SYS.lower() and "700 to 800" in LT.PHD_LENGTH
print("all package tests passed")
