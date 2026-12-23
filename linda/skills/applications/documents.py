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
    "publication": ("Publication", r"paper|publication|article|proceedings", True),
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


def save(cfg, name, data, caption=""):
    """-> (kind, saved path). A single-file kind (CV, diploma...) replaces the old file."""
    kind = kind_of(name, caption)
    d = folder(cfg)
    several = KINDS.get(kind, ("", "", True))[2]
    if not several:
        for old in d.glob(f"{kind}__*"):
            old.unlink()
    safe = re.sub(r"[^\w .()-]+", "", pathlib.Path(name).name)[:100] or "document.pdf"
    f = d / f"{kind}__{safe}"
    f.write_bytes(data)
    return kind, f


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
