"""Application emails: built from the ad, shown to you with Approve / Save as draft / Decline buttons, and sent from
your Gmail ONLY after you press Approve (that one email, nothing else).

Linda reads the ad, finds the address applications go to, lets the AI pick the documents the ad asks for from your
stored ones (applications/documents.py), adds the motivation / cover letter and writes a short email. The package
waits (PENDING_DAYS) for your button; Approve sends it over Gmail SMTP with your app password (it shows in your Sent
folder), Save as draft puts it in Gmail's Drafts, Decline drops it."""
import datetime
import email.message
import imaplib
import json
import mimetypes
import os
import pathlib
import re
import time

APPLY_WORDS = re.compile(r"apply|application|send|submit|søknad|søk|bewerbung|bewerben|senden|einreichen|e-?mail", re.I)
ASK_WORDS = re.compile(r"question|contact|information|enquir|inquir|kontakt|spørsmål|fragen|auskunft", re.I)
NOT_TO = re.compile(r"no-?reply|donotreply|privacy|gdpr|datenschutz|webmaster|support@", re.I)

PICK = (
    "You prepare an application email for one position. From the ad, decide which of the applicant's stored "
    "documents to attach and write the email. STORED DOCUMENTS (kind: label) are listed. Return ONLY JSON "
    '{"attach": ["kind", ...], "missing": ["a document the ad asks for that is not stored, in a few words"], '
    '"by_email": true or false, "subject": "...", "body": "..."}. by_email = the ad asks to apply by email (false '
    "when it says to use an online form or portal). subject = the position title and the reference number if any. "
    "body = 80 to 140 words, plain text: 'Dear Sir/Madam,', one sentence naming the position and reference, one or "
    "two sentences on why he fits (only facts below), a line listing the attached documents, 'Yours faithfully,' "
    "his name and email. No dashes, no bold, no 'I am excited', no inflated words. Attach the motivation letter "
    "always (kind letter).\n\nHIS FACTS:\n{facts}")


def recipients(text):
    """Addresses in the ad that applications go to (not no-reply / privacy ones), the likeliest first."""
    found = []
    for m in re.finditer(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+", text or ""):
        addr = m.group(0).rstrip(".")
        if NOT_TO.search(addr) or addr in [a for _, a in found]:
            continue
        before = text[max(0, m.start() - 150):m.start()]
        hits = list(APPLY_WORDS.finditer(before))
        score = (len(before) - hits[-1].end()) if hits else 500      # closer to "send your application to": better
        if ASK_WORDS.search(text[max(0, m.start() - 60):m.start()]):
            score += 300                                          # "questions: contact ..." is a person, not the inbox
        found.append((score, addr))
    return [a for _, a in sorted(found, key=lambda x: x[0])]


def latest_letter(cfg, title):
    """The newest letter .docx for this title in phd/letters, or None."""
    d = pathlib.Path(cfg.get("data_dir", "data")).expanduser() / "phd" / "letters"
    key = re.sub(r"[^\w]+", " ", title.lower())[:40].strip()
    best = None
    for f in d.glob("*.docx") if d.is_dir() else []:
        if f.name.startswith(("Motivation letter", "Cover letter")) and key[:25] in re.sub(r"[^\w]+", " ", f.name.lower()):
            if best is None or f.stat().st_mtime > best.stat().st_mtime:
                best = f
    return best


PENDING_DAYS = 3


DEFAULT_KINDS = ["cv", "master_diploma", "master_transcript", "bachelor_diploma", "bachelor_transcript",
                 "diploma_supplement", "recommendation", "publication_list"]   # when the AI could not pick


def _docx_text(path):
    try:
        import docx
        return "\n\n".join(p.text for p in docx.Document(str(path)).paragraphs if p.text.strip())
    except Exception:
        return ""


def build(agent, what, letter=None, letter_text=None, want_package=None):
    """-> dict with the email (EmailMessage), to, subject, body, files, attached, missing, by_email, title, link, and,
    when the letter's text is known and a package is wanted, package (one PDF: letter + documents in order) and
    checklist. want_package None: only when the ad asks for applications by email and gives an address (a portal
    like Jobbnorge already has his documents)."""
    from linda.skills import phd
    from linda.skills.applications import documents
    cfg = agent.cfg
    what = phd._ai_what(agent, what)
    title, employer, text, ref, link, deadline, info = phd.resolve(cfg, what)
    letter = letter or latest_letter(cfg, title)
    if letter is None:                                    # no letter yet: write it first
        letter = phd.write_letter(agent, what)["path"]
    stored = documents.listing(cfg)
    kinds = "\n".join(f"{k}: {documents.label(k)}" for k in stored) or "(none stored yet)"
    raw = phd._llm(agent, PICK.replace("{facts}", phd.context(cfg, "2")),
                   f"STORED DOCUMENTS:\nletter: Motivation letter\n{kinds}\n\nPOSITION: {title}\nEMPLOYER: {employer}\n"
                   f"REFERENCE: {ref or 'none'}\n\nAD:\n{text[:7000]}", temp=0.2)
    obj = phd._json(raw) or {}
    to = recipients(text)
    kinds = [k for k in (obj.get("attach") or [k for k in DEFAULT_KINDS if k in stored]) if k in stored]
    attach = [letter] + [p for k in kinds for p in stored[k]]
    subject = str(obj.get("subject") or f"Application: {title}" + (f", {employer}" if employer else "")
                  + (f" ({ref})" if ref else ""))[:180]
    missing = [str(x) for x in obj.get("missing") or []][:8]
    by_email = obj.get("by_email") is not False
    if want_package is None:
        want_package = bool(by_email and to)
    text_ = (letter_text or _docx_text(letter)) if want_package else ""
    pkg = None
    if text_:                                              # one PDF in the order committees read it
        from linda.skills.applications import package
        pkg = package.build(cfg, text_, kinds, pathlib.Path(letter).parent.parent / "packages"
                            / f"{pathlib.Path(letter).stem} - package.pdf", stored)
    contents = ", ".join(dict.fromkeys(label for label, _ in pkg["parts"])) if pkg else ""
    body = phd.tidy(str(obj.get("body") or "")) or (
        f"Dear Sir/Madam,\n\nPlease find attached my application for the {title} position"
        + (f" at {employer}" if employer else "") + "."
        + (f" The attached PDF contains: {contents}." if contents else "")
        + "\n\nI would be glad to provide any further information.\n\nYours faithfully,\nMuslimbek Abdurahimov")
    if pkg:
        attach = [pkg["path"]]
    files = [str(p) for p in attach]
    msg = compose(to[0] if to else "", subject, body, files)
    from linda.skills.applications import package as _pk
    return {"email": msg, "to": to, "subject": subject, "body": body, "files": files,
            "attached": [pathlib.Path(p).name.split("__", 1)[-1] for p in attach],
            "missing": missing, "by_email": by_email,
            "title": title, "link": link, "package": pkg, "ad_text": text,
            "checklist": _pk.checklist(pkg, missing, wanted=kinds or ["cv"]) if pkg else []}


def compose(to, subject, body, files):
    """The email itself (from your Gmail address)."""
    msg = email.message.EmailMessage()
    msg["From"] = os.getenv("GMAIL_ADDRESS", "")
    if to:
        msg["To"] = to
    msg["Subject"] = subject
    msg.set_content(body)
    for f in files:
        p = pathlib.Path(f)
        ctype = mimetypes.guess_type(p.name)[0] or "application/octet-stream"
        main, sub = ctype.split("/", 1)
        msg.add_attachment(p.read_bytes(), maintype=main, subtype=sub, filename=p.name.split("__", 1)[-1])
    return msg


# ------------------------------------------------------------------ waiting for your button
def save_pending(store, r, ref=None):
    """Keeps the package until you press a button. -> short id (fits Telegram's 64-byte button data)."""
    pid = format(int(time.time() * 1000) % 0xFFFFFFFF, "x")
    store.set(f"email:pending:{pid}", json.dumps({
        "to": r["to"][0] if r["to"] else "", "subject": r["subject"], "body": r["body"], "files": r["files"],
        "ref": list(ref) if ref else None, "title": r["title"], "ad": (r.get("ad_text") or "")[:6000],
        "at": time.time()}))
    return pid


def load_pending(store, pid):
    raw = store.get(f"email:pending:{pid}")
    if not raw or raw == "null":
        return None
    pkg = json.loads(raw)
    if time.time() - pkg.get("at", 0) > PENDING_DAYS * 86400:
        return None
    return pkg


def drop_pending(store, pid):
    store.set(f"email:pending:{pid}", "null")


def send(msg, connect=None):
    """Sends ONE email from your Gmail (only called after you press Approve). Gmail keeps it in Sent."""
    import smtplib
    box = connect() if connect else smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=60)
    try:
        if not connect:
            box.login(os.getenv("GMAIL_ADDRESS"), os.getenv("GMAIL_APP_PASSWORD"))
        box.send_message(msg)
    finally:
        try:
            box.quit()
        except Exception:
            pass


def drafts_folder(box):
    """Gmail's Drafts folder, in any interface language (the one with the \\Drafts flag)."""
    typ, data = box.list()
    for line in data or []:
        s = line.decode(errors="replace") if isinstance(line, bytes) else str(line)
        if "\\Drafts" in s:
            m = re.search(r'"([^"]+)"\s*$', s) or re.search(r"(\S+)\s*$", s)
            return m.group(1)
    return "[Gmail]/Drafts"


def save_draft(msg, connect=None):
    """Puts the email in Gmail's Drafts. Never sends."""
    box = connect() if connect else imaplib.IMAP4_SSL("imap.gmail.com")
    if not connect:
        box.login(os.getenv("GMAIL_ADDRESS"), os.getenv("GMAIL_APP_PASSWORD"))
    try:
        folder = drafts_folder(box)
        typ, data = box.append(f'"{folder}"', "\\Draft", imaplib.Time2Internaldate(time.time()), msg.as_bytes())
        if typ != "OK":
            raise RuntimeError(f"Gmail did not take the draft: {data}")
        return folder
    finally:
        try:
            box.logout()
        except Exception:
            pass


_ = (datetime, json)
