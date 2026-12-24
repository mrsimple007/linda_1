"""The application package: one PDF in the order committees read it, and a checklist of what is in it.

  CV → motivation letter → degrees, supplement, transcripts → references → publications → thesis → language
  certificate → passport (only when picked) → anything else picked.

The letter (and an image document: a scan, a photo) becomes a PDF page with fpdf2, using macOS's Arial Unicode so
ł, ± and Cyrillic print; stored PDFs are merged with pypdf. A document that is not a PDF or an image (.docx) or that
cannot be read is skipped and listed, never a crash.
Design: docs/superpowers/specs/2026-12-24-linda-application-package-design.md"""
import pathlib

ORDER = ["cv", "letter", "master_diploma", "master_transcript", "bachelor_diploma", "bachelor_transcript",
         "diploma_supplement", "recommendation", "publication_list", "publication", "thesis", "language", "passport"]
IMAGES = (".jpg", ".jpeg", ".png")
FONTS = ("/System/Library/Fonts/Supplemental/Arial Unicode.ttf", "/Library/Fonts/Arial Unicode.ttf")
MAX_EMAIL_MB = 20


def _font(pdf):
    for f in FONTS:
        if pathlib.Path(f).exists():
            pdf.add_font("U", "", f)
            return "U"
    return "Helvetica"                                     # no Unicode font: Latin only (others become '?')


def letter_pdf(text, out):
    """The letter as A4 pages, paragraph by paragraph. -> out"""
    from fpdf import FPDF
    pdf = FPDF(format="A4")
    pdf.set_margins(22, 20, 22)
    pdf.set_auto_page_break(True, 20)
    pdf.add_page()
    font = _font(pdf)
    pdf.set_font(font, size=11)
    for para in text.strip().split("\n\n"):
        body = para.strip()
        if font == "Helvetica":
            body = body.encode("latin-1", "replace").decode("latin-1")
        pdf.multi_cell(0, 5.6, body, new_x="LMARGIN", new_y="NEXT")
        pdf.ln(3)
    pdf.output(str(out))
    return out


def image_pdf(img, out):
    """A scan or photo as one A4 page, fitted inside the margins. -> out"""
    from fpdf import FPDF
    pdf = FPDF(format="A4")
    pdf.add_page()
    pdf.image(str(img), x=15, y=15, w=180, keep_aspect_ratio=True, h=267)
    pdf.output(str(out))
    return out


def _sorted_kinds(kinds):
    rank = {k: i for i, k in enumerate(ORDER)}
    return sorted(dict.fromkeys(list(kinds) + ["letter"]), key=lambda k: rank.get(k, len(ORDER)))


def build(cfg, letter_text, kinds, out, stored=None) -> dict:
    """One PDF: the letter plus the stored documents of these kinds, in ORDER.
    -> {"path", "pages", "parts": [(label, pages)], "skipped": [file names], "kinds": [kinds included], "mb"}"""
    from pypdf import PdfReader, PdfWriter
    from linda.skills.applications import documents
    stored = documents.listing(cfg) if stored is None else stored
    out = pathlib.Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    work = out.parent / f".{out.stem}.parts"
    work.mkdir(exist_ok=True)
    writer, parts, skipped, included = PdfWriter(), [], [], []
    for kind in _sorted_kinds(kinds):
        files = [None] if kind == "letter" else stored.get(kind, [])
        for f in files:
            try:
                if kind == "letter":
                    src = letter_pdf(letter_text, work / "letter.pdf")
                    label = "Motivation letter"
                else:
                    name = f.name.split("__", 1)[-1]
                    label = documents.label(kind)
                    if f.suffix.lower() in IMAGES:
                        src = image_pdf(f, work / f"{f.stem}.pdf")
                    elif f.suffix.lower() == ".pdf":
                        src = f
                    else:
                        skipped.append(name)
                        continue
                reader = PdfReader(str(src))
                n = len(reader.pages)
                for page in reader.pages:
                    writer.add_page(page)
            except Exception as e:
                print(f"[package] {getattr(f, 'name', 'letter')}: {repr(e)[:100]}")
                skipped.append(f.name.split("__", 1)[-1] if f is not None else "letter")
                continue
            parts.append((label, n))
            included.append(kind)
    with open(out, "wb") as fh:
        writer.write(fh)
    for p in work.glob("*"):
        p.unlink()
    work.rmdir()
    return {"path": out, "pages": sum(n for _, n in parts), "parts": parts, "skipped": skipped,
            "kinds": list(dict.fromkeys(included)), "mb": round(out.stat().st_size / 1e6, 1)}


def checklist(r, missing, wanted=()) -> list:
    """✅ what is in the PDF, ⚠️ what the ad asks for that is not stored, and what could not be added."""
    from linda.skills.applications import documents
    lines, seen = [], {}
    for label, n in r["parts"]:
        seen[label] = seen.get(label, 0) + n
    count = {}
    for label, _ in r["parts"]:
        count[label] = count.get(label, 0) + 1
    for label, n in seen.items():
        many = f" ×{count[label]}" if count[label] > 1 else ""
        lines.append(f"✅ {label}{many} ({n} page{'s' if n != 1 else ''})")
    for k in wanted:
        if k not in r["kinds"] and k != "letter":
            lines.append(f"⚠️ {documents.label(k)}: not stored, send it to me as a file")
    lines += [f"⚠️ {m}: not stored, add it before sending" for m in missing]
    if r["skipped"]:
        lines.append("⚠️ Could not be added (not a PDF or unreadable): " + ", ".join(r["skipped"]))
    if r.get("mb", 0) > MAX_EMAIL_MB:
        lines.append(f"⚠️ The PDF is {r['mb']} MB: too big for most email servers ({MAX_EMAIL_MB} MB)")
    return lines
