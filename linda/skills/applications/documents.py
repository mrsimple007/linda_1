"""Your application documents (CV, diplomas, transcripts, certificates...), sent to the bot as files and kept in
<data_dir>/phd/documents/. Each file gets a kind from its name or caption ("my CV", "master transcript"); a new CV
replaces the old one, kinds like certificates keep several. /docs lists them; /email attaches what an ad asks for."""
import json
import pathlib
import re

# kind -> (label, words in the file name or caption, several files allowed)
KINDS = {
    "cv": ("CV", r"\bcv\b|resume|résumé|curriculum|lebenslauf|rezyume", False),
    "master_diploma": ("Master's diploma", r"master.*(diploma|degree)|(diploma|degree).*master|msc.*diplom|magistr", False),
    "master_transcript": ("Master's transcript", r"master.*(transcript|grades)|(transcript|grades).*master|msc.*transcript", False),
    "bachelor_diploma": ("Bachelor's diploma", r"bachelor.*(diploma|degree)|(diploma|degree).*bachelor|bsc.*diplom|bakalavr", False),
    "bachelor_transcript": ("Bachelor's transcript", r"bachelor.*(transcript|grades)|(transcript|grades).*bachelor|bsc.*transcript", False),
    "diploma_supplement": ("Diploma supplement", r"supplement", True),
    "language": ("Language certificate", r"ielts|toefl|cambridge|duolingo|english certificate|language certificate", True),
    "thesis": ("Master's thesis", r"thesis|dissertation|rusimulbench", False),
    "publication_list": ("List of publications", r"(list of|my) publications|publication list|publications list|"
                                                  r"publications_", False),
    "publication": ("Publication (a paper)", r"paper|publication|article|proceedings", True),
    "recommendation": ("Recommendation letter", r"recommendation|reference letter|referee|empfehlung", True),
    "passport": ("Passport", r"passport|pasport", False),
    "certificate": ("Certificate", r"certificate|sertifikat|award|course", True),
}
EXT = (".pdf", ".docx", ".doc", ".jpg", ".jpeg", ".png")


def folder(cfg):
    d = pathlib.Path(cfg.get("data_dir", "data")).expanduser() / "phd" / "documents"
    d.mkdir(parents=True, exist_ok=True)
    return d


def kind_of(name, caption=""):
    text = f"{caption} {pathlib.Path(name).stem}".lower().replace("_", " ").replace("-", " ")
    # caption first: "my master transcript" beats a file called scan_001.pdf
    for source in (caption.lower(), text):
        for k, (_, pat, _) in KINDS.items():
            if source and re.search(pat, source):
                return k
    return "other"


def first_page(name, data):
    """Text of a PDF's first page ('' for a scan, an image or a Word file it cannot read)."""
    if not name.lower().endswith(".pdf"):
        return ""
    try:
        import io
        from pypdf import PdfReader
        return (PdfReader(io.BytesIO(data)).pages[0].extract_text() or "").strip()[:2000]
    except Exception:
        return ""


CLASSIFY = ("You sort one application document of the user (a PhD / job applicant). Decide its kind from its file "
            "name, the words he wrote with it, and the text of its first page (empty for a scan). Kinds:\n{kinds}\n"
            'Return ONLY JSON {{"kind": "<one kind>", "sure": true or false}}. sure = false when the level '
            "(bachelor's or master's) or the kind is only a guess (for example a scan whose name says only "
            "'diploma'). A Russian 'Prilozhenie k diplomu' / diploma annex with grades is a transcript. A list of several "
            "publications is publication_list; one paper or article is publication.")


def classify(agent, name, caption="", data=b""):
    """-> (kind, sure). The AI reads the file name, the caption and the first page; the word list is the fallback."""
    from linda.channels.telegram.common import llm_text
    from linda.channels.telegram.common import _json_obj
    page = first_page(name, data)
    kinds = "\n".join(f"{k}: {v[0]}" for k, v in KINDS.items()) + "\nother: something else"
    raw = llm_text(agent, CLASSIFY.format(kinds=kinds),
                   f"FILE NAME: {name}\nHE WROTE: {caption or '(nothing)'}\nFIRST PAGE:\n{page or '(no text: a scan)'}",
                   temp=0, task="scoring")
    obj = _json_obj(raw) or {}
    kind = str(obj.get("kind") or "").strip()
    named = kind_of(name, caption)                        # what the caption or the name plainly says
    if kind == "other" and named != "other":
        return named, False                               # "Zagran passport copy": a passport, whatever a model said
    if kind in KINDS or kind == "other":
        return kind, obj.get("sure") is True
    return named, False


def save(cfg, name, data, caption="", kind=None):
    """-> (kind, saved path). A single-file kind (CV, diploma...) replaces the old file."""
    kind = kind or kind_of(name, caption)
    d = folder(cfg)
    several = KINDS.get(kind, ("", "", True))[2]
    if not several:
        for old in d.glob(f"{kind}__*"):
            old.unlink()
    safe = re.sub(r"[^\w .()-]+", "", pathlib.Path(name).name)[:100] or "document.pdf"
    f = d / f"{kind}__{safe}"
    f.write_bytes(data)
    return kind, f


def refile(cfg, filename, kind):
    """Moves a stored file to another kind (your correction). -> new path or None."""
    d = folder(cfg)
    src = next((f for f in d.glob("*__*") if f.name.split("__", 1)[1].lower() == filename.lower()), None)
    if src is None:
        return None
    data = src.read_bytes()
    src.unlink()
    return save(cfg, filename, data, kind=kind)[1]


def find_names(cfg, text):
    """Stored file names mentioned in a message."""
    low = (text or "").lower()
    return [f.name.split("__", 1)[1] for f in folder(cfg).glob("*__*") if f.name.split("__", 1)[1].lower() in low]


def listing(cfg):
    """-> {kind: [paths]} of every stored document."""
    out = {}
    for f in sorted(folder(cfg).glob("*__*")):
        out.setdefault(f.name.split("__", 1)[0], []).append(f)
    return out


def label(kind):
    return KINDS.get(kind, ("Other",))[0]


def is_document(name):
    return pathlib.Path(name).suffix.lower() in EXT


def remove(cfg, kind):
    n = 0
    for f in folder(cfg).glob(f"{kind}__*"):
        f.unlink()
        n += 1
    return n


def summary(cfg):
    items = listing(cfg)
    return [f"• {label(k)}: {', '.join(p.name.split('__', 1)[1] for p in v)}" for k, v in items.items()]


_ = json
