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

print("all package tests passed")
