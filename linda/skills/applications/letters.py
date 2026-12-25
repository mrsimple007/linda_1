"""Writing for an application: motivation and cover letters (write, edit, lengthen, fact-check), interview prep
sheets, and the application email with its Approve / Draft / Decline card. Moved out of linda/skills/phd.py, which
re-exports every name here; the sheet, the sources and the commands stay there (used here as _phd.<name>, looked up
at call time, so tests and callers that swap phd.<name> keep working). Import linda.skills.phd, not this module."""
import datetime
import json
import pathlib
import re

from linda.skills import phd as _phd


BANNED = (r"\bpivotal\b", r"\bcrucial\b", r"\btestament\b", r"\blandscape\b", r"\bdelve", r"\bshowcas", r"\bvibrant\b",
          r"\btapestry\b", r"\bkey\s+(?:role|area|aspect|factor|component|skill|challenge|part)", r"\brobust\b",
          r"cutting[- ]edge", r"world[- ]class", r"groundbreaking", r"\bthrilled\b", r"\bpassionate\b",
          r"\bexcited to\b", r"\beager to\b", r"\bnot (?:just|only|merely) [^.,;]{1,60}, but\b", r"\bseamless", r"\bleverag")


def tidy(text):
    """Mechanical humanizer rules: no dashes, straight quotes, no bold."""
    t = text.translate({0x2010: "-", 0x2011: "-", 0x00a0: " ", 0x202f: " ", 0x2009: " "})
    t = re.sub(r"(\d)\s*[–—]\s*(\d)", r"\1 to \2", t)
    t = re.sub(r"\s*[—–]\s*", ", ", t)
    t = t.translate({0x201c: '"', 0x201d: '"', 0x2018: "'", 0x2019: "'"}).replace("**", "")
    t = re.sub(r"(?<![\w*])\*(?!\s)([^*\n]+?)(?<!\s)\*(?![\w*])", r'"\1"', t)     # *italic* -> "quoted"
    return re.sub(r"[ \t]+\n", "\n", t).strip()


def style_hits(text):
    return sorted({m.group(0) for p in BANNED for m in re.finditer(p, text, re.I)})


def unknown_numbers(letter, facts, ad_body):
    """Numbers in the letter that are neither in his facts nor in the ad: possibly invented."""
    known = facts + "\n" + ad_body
    nums = set(re.findall(r"\d[\d.,]*%?", letter))
    return sorted(x for x in nums if x.rstrip(".,") not in known and len(x.rstrip(".,%")) >= 2
                  and not re.fullmatch(r"(19|20)\d\d", x.rstrip(".,")))


PHD_LENGTH = ("Length: 700 to 800 words. Opening about 80 words, the research paragraph about 110 words, the "
              "current-work paragraph about 90 words, each numbered item 60 to 80 words in three or four sentences (what "
              "the ad asks for, in its words; what he did, with names and numbers; why that is directly relevant to this "
              "project), closing about 60 words.")
JOB_LENGTH = ("Length: 350 to 450 words. It is a job, not a PhD: follow section 7b, no research-plan language. Opening "
              "about 60 words, one paragraph on his most relevant work about 100 words, three numbered items 50 to 70 "
              "words each (what the role asks for, in its words; what he did, with names and numbers; why it matters "
              "for this team), closing about 40 words.")
LETTER_KINDS = {"PhD": ("PhD motivation letter", "7", PHD_LENGTH, (650, 800)),
                "Job": ("job cover letter", "7b", JOB_LENGTH, (330, 450))}


LETTER_SYS = (
    "You write one {what} for Muslimbek. Facts, structure and writing rules:\n\n{ctx}\n\n"
    "Never repeat a fact: each project, number and tool appears once in the whole letter. Never write an address, "
    "department, city or person's name that is not in the ad or in section 2 (the address block is the institution "
    "and 'Recruitment Committee' only). If the ad is a Marie Skłodowska-Curie / doctoral network position, give two "
    "or three sentences on why its training programme, secondments and network matter to him.\n"
    "Use ONLY facts from section 2. A fact the letter needs that is not there goes in [square brackets] and in "
    "CHECK. Never claim a skill from the 'never claim' list. Every requirement of the ad he does not meet goes in "
    "MISMATCH (not in the letter). Today is {today}.\n"
    "{length} The Rhine-Waal exchange (2024) is a study period, not a project; at UiT (2022) he did the research "
    "internship described in the facts. Never mention a thesis supervisor or a referee (they are unknown).\n"
    "{example}"
    "Answer in exactly this form, nothing before or after:\n===LETTER===\n<the letter, plain text, paragraphs "
    "separated by a blank line, numbered items as '1. Label: detail'>\n===CHECK===\n- <a fact to confirm before "
    "sending>\n===MISMATCH===\n- <a required criterion he may not meet>\n===INSTITUTION===\n<short name>")


EDITOR_SYS = (
    "You edit a {what} before the applicant sees it. His facts and the rules:\n\n{ctx}\n\n"
    "Do all of this:\n1. Check EVERY claim against section 2. A claim that is not stated there (an outcome, a "
    "purpose, 'peer-reviewed', 'safety-critical', what a model predicts, which project did what) is rewritten to say "
    "only what section 2 says, or removed. Never merge two projects into one. The POSITION block (title, employer, "
    "reference number, link) and the ad are true: keep them, and keep the opening sentence that names the position.\n2. Length {lo} to {hi} words: if "
    "shorter, add specific facts from section 2 that match the ad, and specific phrases of the ad. Never add an "
    "unsupported claim to reach the length.\n3. Keep the structure of section 7 and the writing rules of section 8. "
    "Also fix these words: {hits}.\nAnswer in exactly this form:\n===LETTER===\n<the full edited letter>\n"
    "===REMOVED===\n- <each unsupported claim you removed or rewrote, in a few words>")


EXPAND_SYS = (
    "This {what} is {n} words; it must be {lo} to {hi}. Facts and rules:\n\n{ctx}\n\n"
    "Lengthen it by adding concrete facts from section 2 that match the ad, and specific phrases of the ad (the "
    "research question, methods, partners). Never add a claim section 2 does not state. Keep the structure, every "
    "existing sentence that is correct, and the writing rules. Answer exactly:\n===LETTER===\n<the full letter>")
VERIFY_SYS = (
    "You fact-check a motivation letter against the applicant's facts. FACTS:\n{facts}\n\n"
    "List every sentence of the letter that claims something the facts do not state (an outcome, a purpose, a "
    "skill, a role, a status like peer-reviewed, a project where the facts list only a study exchange, a wrong link "
    "between a project and a number). Quote the shortest "
    "exact part. Wording about the ad or the position is fine. Answer exactly:\n===UNSUPPORTED===\n- <quote>\n"
    "or ===UNSUPPORTED===\n- none")
RISKY = (r"peer[- ]review", r"safety[- ]critical", r"manuscript", r"model predictive control|\bMPC\b", r"EnergyPlus",
         r"Modelica", r"demand[- ]response", r"\bsupervis",
         r"\bNorwegian\b(?! University)", r"\bGerman\b(?! university)")


def risky(letter):
    """Phrases that are false for him unless confirmed (section 2 'never claim' + common slips)."""
    out = []
    for sent in re.split(r"(?<=[.!?])\s+", letter):
        if any(re.search(p, sent, re.I) for p in RISKY):
            out.append(sent.strip()[:160])
    return out


def _sections(raw):
    out = {}
    for m in re.finditer(r"===([A-Z]+)===\s*(.*?)(?====[A-Z]+===|\Z)", raw or "", re.S):
        out[m[1]] = m[2].strip()
    return out


def _bullets(s):
    return [re.sub(r"^\s*[-*•]\s*", "", x).strip() for x in (s or "").splitlines()
            if x.strip() and not re.match(r"(none|n/?a|nothing|no (mismatch|issue)s?)\b", x.strip("-*• ").lower())]


def target_from_reply(cfg, text, rows=None):
    """The position a Linda message is about (a check-in, a deadline list, a /norway find result): 'row 233', a
    Jobbnorge / EURAXESS link, or a sheet title found in the text. -> what /norway letter takes, or None."""
    text = text or ""
    m = {(f"{w.strip().rstrip('-').lower()} " if w and _phd._sheet_no(w.strip().rstrip("-")) != 1 else "") + n
         for w, n in re.findall(r"\b(Sheet[123] |s[123]-|Norway |Germany )?row (\d{1,4})\b", text, re.I)}
    if len(m) == 1:
        return m.pop()
    links = re.findall(r"https?://\S*(?:jobbnorge\.no|euraxess\.ec\.europa\.eu|arbeidsplassen\.nav\.no)\S*", text)
    if len(set(links)) == 1:
        return links[0]
    try:
        sheets = [("", rows)] if rows is not None else [("" if n == 1 else f"{t.lower()} ", _phd._rows_or_empty(cfg, t))
                                                        for n, t in _phd.tabs(cfg).items()]
    except Exception as e:
        print("[phd] reply lookup:", repr(e)[:120])
        return None
    norm = lambda s: re.sub(r"\W+", " ", s.lower()).strip()
    t = norm(text)
    hits = [pre + str(i) for pre, rs in sheets for i, r in enumerate(rs, 1) if len(r[0].strip()) > 15 and norm(r[0]) in t]
    return hits[0] if len(hits) == 1 else None


AD_HEADERS = re.compile(r"^\W*(phd|job|norway|germany|offer description|job description|description|about the "
                        r"(position|role|job)|position|vacancy|the position)\W*$", re.I)


def _ad_title(text):
    """The title of a pasted ad: its first real line, never a kind word ('phd' after /letter) or a section header."""
    for line in text.splitlines():
        line = line.strip()
        if line and not AD_HEADERS.match(line):
            return re.split(r"(?<=[.!?])\s", line)[0][:120]
    return "the position"


def _ad_link(text):
    """The apply link in a pasted ad: an apply / join / career / job page first, else the last link in it."""
    urls = [u.rstrip(").,;") for u in re.findall(r"https?://\S+", text)]
    if not urls:
        return ""
    return next((u for u in urls if re.search(r"apply|join|career|job|vacanc|position|recruit", u, re.I)), urls[-1])


def _ads_dir(cfg):
    return pathlib.Path(cfg.get("data_dir", "data")).expanduser() / "phd" / "ads"


def _remember_ad(cfg, text):
    """Every pasted ad is kept (once), so a sheet row Linda cannot read can use it later."""
    import hashlib
    try:
        d = _ads_dir(cfg)
        d.mkdir(parents=True, exist_ok=True)
        f = d / f"{hashlib.sha1(text.strip().encode()).hexdigest()[:12]}.txt"
        if not f.exists():
            f.write_text(text.strip(), encoding="utf-8")
    except OSError as e:
        print("[letters] could not remember the ad:", repr(e)[:100])


def _pasted_for(cfg, title):
    """The pasted ad whose text holds most of this row's title words (at least 60%), or ''."""
    words = {w for w in re.findall(r"\w+", title.lower()) if len(w) > 3}
    best, score = "", 0.0
    d = _ads_dir(cfg)
    for f in d.glob("*.txt") if d.is_dir() else []:
        text = f.read_text(encoding="utf-8", errors="ignore")
        have = set(re.findall(r"\w+", text.lower()))
        s = len(words & have) / len(words) if words else 0
        if s > score:
            best, score = text, s
    return best if score >= 0.6 else ""


def resolve(cfg, what):
    """'/norway letter …' argument -> (title, employer, ad text, reference, link, deadline date or None, short info)."""
    w = what.strip()
    if len(w) > 400:                                      # the ad itself, pasted (and remembered for its row)
        _remember_ad(cfg, w)
        return _ad_title(w), "", w, "", _ad_link(w), _phd.ad_deadline(w), ""
    m = re.search(r"jobbnorge\.no/\S*?(\d{5,7})", w) or re.fullmatch(r"(\d{5,7})", w)
    if m:
        jid = m[1]
        text, ref = _phd.ad(jid)
        first = text.splitlines()[0] if text else f"Jobbnorge {jid}"
        return first, "", text, ref, _phd.JOB_URL.format(jid), _phd.ad_deadline(text), ""
    m = re.search(_phd.NAV_LINK, w)
    if m:
        j = _phd.nav_ad(m[1])
        return j["title"], j["employer"], j["text"], "", j["link"], j["deadline"], ""
    m = re.search(_phd.BA_LINK, w)
    if m:
        text, dl = _phd.ba_text(m[1])
        return text.splitlines()[0][:120], "", text, "", w, dl, ""
    ref = _phd.parse_ref(cfg, w)
    if ref:
        label = _phd.ref_label(cfg, ref)
        r = _phd.Sheet(cfg, ref[0]).rows(ref[1], ref[1])[0]
        if not r[0].strip():
            raise _phd.InputProblem(f"{label.capitalize()} of the sheet is empty.")
        jm, nm, bm = re.search(r"jobbnorge\.no/\S*?/(\d{5,7})", r[4]), re.search(_phd.NAV_LINK, r[4]), re.search(_phd.BA_LINK, r[4])
        if bm:
            text, dl = _phd.ba_text(bm[1])
            return r[0].strip(), r[1].strip(), text, "", r[4].strip(), _phd.parse_deadline(r[3]) or dl, r[6].strip()
        if nm:
            j = _phd.nav_ad(nm[1])
            return (r[0].strip(), r[1].strip(), j["text"], "", r[4].strip(), _phd.parse_deadline(r[3]) or j["deadline"],
                    r[6].strip())
        if not jm:
            pasted = _pasted_for(cfg, r[0])                # an ad he pasted for this position earlier
            if pasted:
                return (r[0].strip(), r[1].strip(), pasted, "", r[4].strip(),
                        _phd.parse_deadline(r[3]) or _phd.ad_deadline(pasted), r[6].strip())
            site = "EURAXESS, which blocks automated reading" if "euraxess" in r[4].lower() else \
                "not a Jobbnorge, NAV or Arbeitsagentur ad, so I cannot read it"
            raise _phd.InputProblem(f"{label.capitalize()} ({_phd._short(r[0], 60)}) is on {site}. Paste the full ad text after "
                               "/letter and I'll write it.")
        text, aref = _phd.ad(jm[1])
        return (r[0].strip(), r[1].strip(), text, aref, r[4].strip(), _phd.parse_deadline(r[3]) or _phd.ad_deadline(text),
                r[6].strip())
    if "euraxess" in w:
        raise _phd.InputProblem("EURAXESS blocks automated reading. Paste the full ad text after /letter.")
    raise _phd.InputProblem(f"I couldn't tell which position \"{_phd._short(w, 40)}\" is. Write it like /letter 117 (Sheet1), "
                       "/letter norway 3, /letter germany 5, a link, or paste the ad text.")


PREP_SYS = (
    "You prepare Muslimbek for a job or PhD interview. His facts and writing rules:\n\n{ctx}\n\n"
    "Use ONLY facts from section 2 for his answers; never invent a project, number or result. Write plain text with "
    "these five parts, each with its heading on its own line:\n"
    "1. Your 60-second pitch: who he is and why this position, in his voice (first person), about 120 words.\n"
    "2. Likely questions and how to answer: 8 to 10 questions this committee or team is likely to ask, from the ad's "
    "topic, methods and requirements, plus the usual motivation questions. Under each, 2 to 4 sentences of an answer "
    "in his voice, built from a specific fact of section 2 (name the project and the number).\n"
    "3. Topics to revise before the interview: 5 to 8 concrete technical topics from the ad, each with one line on why "
    "it will come up.\n"
    "4. Questions to ask them: 4 or 5 specific questions about this project, team, data or supervision.\n"
    "5. Watch-outs: each requirement of the ad he may not meet, and one honest sentence on how to address it.\n"
    "No markdown symbols (no #, no **), no dashes as punctuation. The answers are what he will SAY: never put notes "
    "about missing information, unknown baselines or unconfirmed facts inside them.")


def write_prep(agent, what):
    """An interview prep sheet (.docx) for a sheet row, link or pasted ad. -> {"path", "title", "uni", "link"}."""
    cfg = agent.cfg
    title, employer, text, ref, link, deadline, info = resolve(cfg, _ai_what(agent, what))
    position = f"POSITION: {title}\nEMPLOYER: {employer or 'see the ad'}\nLINK: {link}"
    raw, _ = _phd._strong(agent, PREP_SYS.format(ctx=_phd.context(cfg, "2", "8")), f"{position}\n\nFULL AD:\n{text[:9000]}",
                     temp=0.3)
    prep = tidy(re.sub(r"[*#]+", "", raw or "")).strip()
    if len(prep.split()) < 250:
        raise _phd.Busy("the AI did not return a full prep sheet (the free models may be busy)")
    inst = _phd.short_uni(employer) if employer else "position"
    d = pathlib.Path(cfg.get("data_dir", "data")).expanduser() / "phd" / "letters"
    from docx import Document
    from docx.shared import Pt
    doc = Document()
    doc.styles["Normal"].font.name, doc.styles["Normal"].font.size = "Calibri", Pt(11)
    doc.add_heading(_phd._short(title, 120), level=1)
    for para in re.split(r"\n\s*\n", prep):
        head = re.match(r"^\s*([1-5])\.\s+(.{3,80}?)(?::|\n|$)", para)
        if head and len(para) < 90:
            doc.add_heading(para.strip(), level=2)
        else:
            doc.add_paragraph(para.strip()).paragraph_format.space_after = Pt(6)
    d.mkdir(parents=True, exist_ok=True)
    f = d / (re.sub(r"[^\w .-]+", "", f"Interview prep - {inst} - {title}")[:110].strip() + ".docx")
    doc.save(f)
    return {"path": f, "title": title, "uni": inst, "link": link}


def send_prep(agent, tg, ref):
    """Background job: write the prep sheet and send the .docx (private chat and PhD & Jobs)."""
    def job():
        r = write_prep(agent, _phd.ref_arg(agent.cfg, ref) if isinstance(ref, tuple) else ref)
        tg.send_file(str(r["path"]), caption=f"🎯 Interview prep\n💼 {_phd._short(r['title'])}\n🏢 {r['uni']}\n"
                                             f"🔗 {r['link']}")
    return _phd._background(tg, "Interview prep", job)


def offer_email(agent, tg, what, letter=None, ref=None, force=False, letter_text=None, email=True):
    """The application package (one PDF, sent to you with its checklist) and, when the ad asks for applications by
    email and has an address (or force: /email) and Gmail is set up (email), the approval card (Approve & send /
    Save as draft / Decline). Nothing is ever sent without the tap. -> True if the email card was offered."""
    from linda.channels.telegram.telegram import esc
    from linda.skills.applications import mailer
    r = mailer.build(agent, what, letter, letter_text=letter_text, want_package=True if force else None)
    pkg = r.get("package")
    sheet = _phd.sheet_line(agent.cfg, ref)
    if pkg:
        tg.send_file(str(pkg["path"]), caption=f"📦 Application package · {pkg['pages']} pages · "
                                               f"{_phd._short(r['title'], 60)}\n{sheet}")
    if not email or (not force and not (r["by_email"] and r["to"])):
        print(f"[phd] no email application for {r['title'][:60]} (by_email={r['by_email']}, to={len(r['to'])} "
              f"addresses): the letter only" + (", package built" if pkg else ""))
        if pkg:                                           # by email, but Gmail is not set up: he sends it himself
            tg.send_buttons("📦 <b>Application package</b> · " + esc(_phd._short(r["title"], 80)) + "\n"
                            + esc(sheet) + "\n" + "\n".join(esc(x) for x in r["checklist"])
                            + (f"\n📧 Send it to: {esc(r['to'][0])}" if r["to"] else ""), [], here=True)
        return False
    pid = mailer.save_pending(agent.store, r, ref)
    head = (f"📦 <b>Application package ready</b> · {esc(_phd._short(r['title'], 80))}\n"
            + "\n".join(esc(x) for x in r["checklist"]) + "\n") if pkg else ""
    lines = [head + f"📧 <b>Application email</b> · {esc(_phd._short(r['title'], 80))}", esc(sheet),
             f"To: {esc(r['to'][0]) if r['to'] else '<b>no address in the ad</b> (Save as draft and add it in Gmail)'}",
             f"Subject: {esc(r['subject'])}", f"<blockquote>{esc(r['body'])}</blockquote>",
             "📎 " + esc(", ".join(r["attached"]))]
    if len(r["to"]) > 1:
        lines.append("Other addresses in the ad: " + esc(", ".join(r["to"][1:4])))
    if r["missing"] and not pkg:
        lines.append("⚠️ The ad also asks for: " + esc("; ".join(r["missing"])) + " (send them to me as files)")
    if not r["by_email"]:
        lines.append(f"⚠️ The ad seems to want its online form: {esc(r['link'])}")
    buttons = [[("✅ Approve & send", f"em:a:{pid}")]] if r["to"] else []
    buttons.append([("📝 Save as draft", f"em:s:{pid}"), ("❌ Decline", f"em:d:{pid}")])
    tg.send_buttons("\n".join(lines), buttons, here=True)   # where he sent the ad, not only the private chat
    return True


def email_button(agent, tg, data, chat_id, message_id):
    """Approve / draft / decline pressed on an approval card. -> the short notice Telegram shows."""
    from linda.channels.telegram.telegram import esc
    from linda.skills.applications import mailer
    try:
        _, act, pid = data.split(":", 2)
    except ValueError:
        return ""
    pkg = mailer.load_pending(agent.store, pid)
    if pkg is None:
        tg.edit_message(chat_id, message_id, "This application email expired or was already handled: nothing sent. "
                                             "Write /letter again for a new one.")
        return "Expired"
    head = f"📧 <b>{esc(_phd._short(pkg['title'], 80))}</b>\n"
    if act == "d":
        mailer.drop_pending(agent.store, pid)
        tg.edit_message(chat_id, message_id, head + "❌ Declined: nothing was sent.")
        return "Declined"
    msg = mailer.compose(pkg["to"], pkg["subject"], pkg["body"], pkg["files"])
    if act == "s":
        folder = mailer.save_draft(msg)
        mailer.drop_pending(agent.store, pid)
        tg.edit_message(chat_id, message_id, head + f"📝 Saved in Gmail ({esc(folder)}). Nothing was sent.")
        return "Saved as draft"
    if act != "a" or not pkg["to"]:
        return ""
    mailer.send(msg)                                      # the ONE place an email leaves: after your Approve
    mailer.drop_pending(agent.store, pid)
    marked = ""
    if pkg.get("ref"):
        try:
            status, _, old = _phd.Sheet(agent.cfg, pkg["ref"][0]).mark_applied(pkg["ref"][1])
            marked = f"\n{_phd.ref_label(agent.cfg, tuple(pkg['ref'])).capitalize()} marked <b>{esc(status if status != 'already' else old)}</b>."
        except Exception as e:
            print("[phd] mark after sending:", repr(e)[:150])
    tg.edit_message(chat_id, message_id, head + f"✅ Sent to {esc(pkg['to'])} at {datetime.datetime.now():%H:%M} "
                                                f"from your Gmail (it is in Sent).{marked}")
    print(f"[phd] application email sent to {pkg['to']} ({pkg['title'][:60]})")
    if not pkg.get("ref"):                                # sent, but which sheet row? ask, never stay silent
        _ask_row(agent, tg, pid, pkg)
    return "Sent"


def _ask_row(agent, tg, pid, pkg):
    """After sending an application whose row is not known: 'Which row was this?' with the likely rows."""
    from linda.channels.telegram.telegram import esc
    cands = _phd.candidate_rows(agent.cfg, pkg.get("ad", ""), pkg.get("title", ""))
    agent.store.set(f"applied:ask:{pid}", json.dumps({"refs": [[t, r] for t, r, _ in cands], "title": pkg["title"]}))
    rows = [[(f"{_phd.ref_label(agent.cfg, (t, r))} · {_phd._short(title, 40)}", f"ar:{pid}:{i}")]
            for i, (t, r, title) in enumerate(cands)]
    rows.append([("Not in the sheet", f"ar:{pid}:n")])
    tg.send_buttons(f"📋 Sent: <b>{esc(_phd._short(pkg['title'], 70))}</b>\nWhich row of your sheet was this? "
                    "I'll mark it applied." + ("" if cands else "\n(No open row looks like it. If it is there: "
                                                             "/applied 233)"), rows, here=True)


def applied_button(agent, tg, data, chat_id, message_id):
    """ar:<pid>:<i> marks that row applied; ar:<pid>:n: not in the sheet."""
    try:
        _, pid, pick = data.split(":", 2)
    except ValueError:
        return ""
    raw = agent.store.get(f"applied:ask:{pid}")
    if not raw:
        tg.edit_message(chat_id, message_id, "Already answered.")
        return "Done before"
    ask = json.loads(raw)
    agent.store.set(f"applied:ask:{pid}", "")
    if pick == "n" or not pick.isdigit() or int(pick) >= len(ask["refs"]):
        tg.edit_message(chat_id, message_id, "OK: not in the sheet, nothing marked.")
        return "Not in the sheet"
    tab, row = ask["refs"][int(pick)]
    status, _, old = _phd.Sheet(agent.cfg, tab).mark_applied(row)
    from linda.channels.telegram.telegram import esc
    tg.edit_message(chat_id, message_id, f"✅ {esc(_phd.ref_label(agent.cfg, (tab, row)).capitalize())} marked "
                                         f"<b>{esc(status if status != 'already' else old)}</b>.")
    return "Marked"


def send_email_draft(agent, tg, what):
    """/email: the approval card for any row (even when the ad has no address: then only draft / decline)."""
    from linda.skills import inbox
    if not inbox.configured():
        raise _phd.InputProblem("Gmail is not set up (GMAIL_ADDRESS and GMAIL_APP_PASSWORD in .env).")

    def job():
        offer_email(agent, tg, what, ref=_phd.letter_row(agent.cfg, _ai_what(agent, what)), force=True)
    return _phd._background(tg, "Application email", job)


def example(cfg, kind):
    """A finished letter for another position (phd/examples/<kind>-letter-example.txt), shown to the model as the
    standard to match. '' when there is none."""
    f = pathlib.Path(cfg.get("data_dir", "data")).expanduser() / "phd" / "examples" / f"{kind.lower()}-letter-example.txt"
    if not f.exists():
        return ""
    return ("EXAMPLE of a finished letter by the same applicant for ANOTHER position. Match its depth, its specific "
            "facts and numbers, its paragraph structure and its plain tone. Do not copy its sentences about that "
            "position, its institution or its project; write about THIS ad.\n---\n" + f.read_text(encoding="utf-8").strip()
            + "\n---\n")


SHORT_SYS = (
    "Muslimbek asks for a short text for an application: an 'about me', a summary, an answer to an application form "
    "question, a short message to a recruiter or professor, a LinkedIn note. His facts and writing rules:\n\n{ctx}\n\n"
    "Write exactly the text he asks for, in his voice (first person), aimed at the position below when there is "
    "one. Use ONLY facts from section 2; never invent a project, number or result. Length: what he asks; when he "
    "does not say, 80 to 150 words. Plain text: no markdown symbols, no dashes as punctuation, no greeting or "
    "sign-off unless it is a message, no notes or comments around it. Return only the text.")


def write_short(agent, request, what=""):
    """A short text he asks for ('give me a short about me for this position'). what: the row / link / pasted ad it
    is for, or '' (his facts only). -> {"text", "title"}."""
    cfg = agent.cfg
    title, position, note = "", "", ""
    if what:
        try:
            title, employer, text, ref, link, deadline, info = resolve(cfg, _ai_what(agent, what))
            position = f"POSITION: {title}\nEMPLOYER: {employer or 'see the ad'}\n\nAD (excerpt):\n{text[:6000]}\n\n"
        except _phd.InputProblem as e:                    # the ad cannot be read: his facts only, and he is told
            print("[phd] short text without the ad:", str(e)[:120])
            note = "I couldn't read the ad, so this is from your facts only."
    raw, _ = _phd._strong(agent, SHORT_SYS.format(ctx=_phd.context(cfg, "2", "8")),
                          f"{position}WHAT HE ASKS FOR:\n{request[:1500]}", temp=0.4, patience=90)
    out = tidy(re.sub(r"[*#]+", "", raw or "")).strip()
    if len(out.split()) < 15:
        raise _phd.Busy("the AI did not return the text (the free models may be busy)")
    return {"text": out, "title": title, "note": note}


def send_short(agent, tg, request, what=""):
    """Background job: write it and send it as a plain message (easy to copy)."""
    def job():
        r = write_short(agent, request, what)
        head = (f"✍️ For: {_phd._short(r['title'], 80)}\n\n" if r["title"] else "") + \
               (f"({r['note']})\n\n" if r.get("note") else "")
        tg.send(head + r["text"])
    return _phd._background(tg, "Short text", job)


GAPS_SYS = (
    "Compare a job / PhD ad with the applicant's facts. List ONLY the ad's HARD requirements (must, required, "
    "essential, mandatory: a language, a degree field, years of experience, a licence, a specific skill named as "
    "required) that his facts clearly do NOT show. Ignore what is desirable, preferred, an advantage or a plus, and "
    "anything his facts show or come close to (a related degree counts). At most 3, each under 12 words. When "
    'nothing hard is missing, an empty list. Return ONLY JSON {"gaps": ["..."]}.')
GAPS_AI = None                         # tests set a fake: GAPS_AI(agent, system, user) -> text


def requirement_gaps(agent, what):
    """The ad's hard requirements his facts do not show ([] when none, or the ad / the AI cannot be read: then the
    letter is just written, as before)."""
    from linda.business.finance import json_obj
    try:
        title, employer, text, ref, link, deadline, info = resolve(agent.cfg, _ai_what(agent, what))
        user = f"FACTS:\n{_phd.context(agent.cfg, '2')[:6000]}\n\nAD ({title}):\n{text[:7000]}"
        if GAPS_AI is not None:
            raw = GAPS_AI(agent, GAPS_SYS, user)
        else:
            from linda.channels.telegram.common import llm_text
            raw = llm_text(agent, GAPS_SYS, user, temp=0, task="scoring", timeout=30, json=True,
                           accept=lambda t: isinstance((json_obj(t) or {}).get("gaps"), list))
        gaps = (json_obj(raw or "") or {}).get("gaps") or []
        return [str(g).strip()[:120] for g in gaps if str(g).strip()][:3]
    except _phd.InputProblem:
        raise                                         # about what he typed: he is told, as before
    except Exception as e:
        print("[phd] requirement check skipped:", repr(e)[:120])
        return []


def _ai_what(agent, what):
    """What /letter or /prep got: kept when the patterns read it (a row, a link, a pasted ad), else the AI's row."""
    w = what.strip()
    if _phd.parse_ref(agent.cfg, w) or len(w) > 400 or re.search(r"https?://|\b\d{5,7}\b", w):
        return w
    ref = _phd.ai_ref(agent, w)
    return _phd.ref_arg(agent.cfg, ref) if ref else w


def write_letter(agent, what):
    cfg = agent.cfg
    what = _ai_what(agent, what)
    title, employer, text, ref, link, deadline, info = resolve(cfg, what)
    kind = "Job" if info.lower().startswith("job") or (not info and _phd.kind_of(title) == "Job" and
                                                       _phd.ML_TITLE.search(title)) else "PhD"
    what_, sec_, length, (lo, hi) = LETTER_KINDS[kind]
    ctx = _phd.context(cfg, "2", sec_, "8", "9")
    position = (f"POSITION: {title}\nEMPLOYER: {employer or 'see the ad'}\nREFERENCE NUMBER: {ref or 'not given'}\n"
                f"LINK: {link}")
    raw, model = _phd._strong(agent, LETTER_SYS.format(what=what_, ctx=ctx, length=length, example=example(cfg, kind),
                                                  today=f"{datetime.date.today():%d %B %Y}"),
               f"{position}\n\nFULL AD:\n{text[:9000]}", temp=0.4)
    models, steps = {model}, [f"draft {model}"]
    sec = _sections(raw)
    letter = tidy(sec.get("LETTER", ""))
    if len(letter.split()) < (300 if kind == "PhD" else 180):
        raise _phd.Busy("the AI did not return a full letter (the free models may be busy)")
    raw, model = _phd._strong(agent, EDITOR_SYS.format(what=what_, lo=lo, hi=hi, ctx=ctx,
                                                  hits=", ".join(style_hits(letter)) or "none"),
                         f"{position}\n\nAD (excerpt):\n{text[:5000]}\n\nDRAFT LETTER:\n{letter}", temp=0.2)
    models.add(model)
    steps.append(f"edit {model}")
    edited = _sections(raw)
    better = tidy(edited.get("LETTER", ""))
    if len(better.split()) >= 0.9 * len(letter.split()):  # the editor answered with a whole letter
        letter = better
    removed = [x for x in _bullets(edited.get("REMOVED")) if not (ref and ref in x)]
    if len(letter.split()) < lo - 30:                     # free models write short: one pass that only adds facts
        raw, model = _phd._strong(agent, EXPAND_SYS.format(what=what_, lo=lo, hi=hi, ctx=ctx, n=len(letter.split())),
                             f"{position}\n\nAD (excerpt):\n{text[:5000]}\n\nLETTER:\n{letter}", temp=0.3)
        models.add(model)
        steps.append(f"lengthen {model}")
        longer = tidy(_sections(raw).get("LETTER", ""))
        if len(longer.split()) > len(letter.split()):
            letter = longer
    hits = style_hits(letter)
    if hits:                                              # one rewrite pass for the words the rules ban
        fixed = tidy(_phd._llm(agent, "Rewrite this letter changing ONLY the sentences that contain these words or "
                          "patterns: " + ", ".join(hits) + ". Keep every fact, number, paragraph and the structure. "
                          "No dashes. Return only the letter.", letter, temp=0.2))
        if len(fixed.split()) >= 0.8 * len(letter.split()):
            letter = fixed
        hits = style_hits(letter)
    check = _bullets(sec.get("CHECK"))
    check += [f"Removed by the fact check (not in your facts): {x}" for x in removed]
    raw, model = _phd._strong(agent, VERIFY_SYS.format(facts=_phd.context(cfg, "2")), letter, temp=0)
    models.add(model)
    steps.append(f"fact check {model}")
    check += [f"Not in your facts, rewrite or confirm: \"{x}\"" for x in _bullets(_sections(raw).get("UNSUPPORTED"))]
    check += [f"Risky claim, confirm it is true: \"{x}\"" for x in risky(letter)]
    print("[phd] letter written by:", ", ".join(steps))
    if "fallback" in models:
        check.insert(0, "Written while the main AI model was busy, by a weaker one: read it extra carefully")
    words = len(letter.split())
    if not lo - 50 <= words <= hi + 50:
        check.append(f"Length is {words} words (aim: {lo} to {hi})")
    check += [f"Number not in your facts or the ad: {x}"
              for x in unknown_numbers(letter, ctx + "\n" + (ref or "") + "\n" + title, text)]
    check += [f"Wording the rules ban, still in the letter: {x}" for x in hits]
    if re.search(r"\[[^\]]+\]", letter):
        check.append("Fill the [square brackets] in the letter")
    inst = (sec.get("INSTITUTION") or _phd.short_uni(employer) or "position").strip().splitlines()[0][:40]
    path = _docx(cfg, letter, inst, title, kind)
    return {"path": path, "letter": letter, "check": check, "mismatch": _bullets(sec.get("MISMATCH")),
            "words": len(letter.split()),
            "title": title, "ref": ref, "link": link, "uni": _phd.short_uni(employer) if employer else "",
            "deadline": deadline, "info": info, "kind": kind}


def _docx(cfg, letter, inst, title, kind="PhD"):
    from docx import Document
    from docx.shared import Pt
    doc = Document()
    st = doc.styles["Normal"]
    st.font.name, st.font.size = "Calibri", Pt(11)
    for para in re.split(r"\n\s*\n", letter):
        p = doc.add_paragraph(para.strip())
        p.paragraph_format.space_after = Pt(8)
    d = pathlib.Path(cfg.get("data_dir", "data")).expanduser() / "phd" / "letters"
    d.mkdir(parents=True, exist_ok=True)
    what = "Cover letter" if kind == "Job" else "Motivation letter"
    name = re.sub(r"[^\w .-]+", "", f"{what} - {inst} - {title}")[:110].strip() + ".docx"
    f = d / name
    doc.save(f)
    return f


