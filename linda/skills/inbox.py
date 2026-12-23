"""Application replies from your mailbox update the sheets by themselves.

About once an hour Linda reads NEW emails (read-only IMAP: nothing is marked read, sent, moved or deleted), drops the
ones that are clearly not about an application, and lets the AI read the rest next to the positions in your sheets:
"we received your application" -> Applied, an invitation -> Interview (+ the prep sheet), a rejection -> Rejected,
an offer -> Offer, a test task -> Task. The row gets the EMAIL's date. Sure about the row: updated, and you get
"📬 ..." with an undo. Not sure which row: Linda asks instead of guessing.

Setup (.env, never in the repo): GMAIL_ADDRESS=you@gmail.com and GMAIL_APP_PASSWORD=<16-letter app password>
(Google Account → Security → 2-Step Verification → App passwords). /inbox checks now, /inbox undo takes back the last
change."""
import datetime
import email
import email.header
import email.utils
import html
import imaplib
import json
import os
import re
import time

INTERVAL_S = 3600
FIRST_DAYS = 14                                            # the first check looks this far back
RELEVANT = re.compile(r"application|applied|apply|interview|unfortunately|regret|not (?:been )?selected|offer|"
                      r"position|candidate|candidacy|recruit|hiring|vacanc|phd|doctoral|thank you for your interest|"
                      r"søknad|stilling|intervju|bewerbung|absage|einladung|vorstellungsgespräch|stelle|"
                      r"jobbnorge|webcruiter|arbeitsagentur|personio|workday|greenhouse|lever\.co|smartrecruiters", re.I)
NOISE = re.compile(r"newsletter|unsubscribe from (?:this|our) newsletter|job alert|jobs? for you|recommended jobs|"
                   r"new jobs matching|your daily|weekly digest", re.I)
RESULTS = ("applied", "interview", "rejected", "offer", "task")


def configured():
    return bool(os.getenv("GMAIL_ADDRESS") and os.getenv("GMAIL_APP_PASSWORD"))


# ------------------------------------------------------------------ reading mail
def _decode(value):
    out = []
    for part, enc in email.header.decode_header(value or ""):
        out.append(part.decode(enc or "utf-8", "replace") if isinstance(part, bytes) else part)
    return "".join(out).strip()


def _body(msg):
    """Plain text of an email (HTML stripped), at most 4000 characters."""
    plain, htm = "", ""
    for part in (msg.walk() if msg.is_multipart() else [msg]):
        ctype = part.get_content_type()
        if part.get("Content-Disposition", "").startswith("attachment"):
            continue
        try:
            text = part.get_payload(decode=True).decode(part.get_content_charset() or "utf-8", "replace")
        except Exception:
            continue
        if ctype == "text/plain" and not plain:
            plain = text
        elif ctype == "text/html" and not htm:
            htm = text
    if not plain and htm:
        plain = html.unescape(re.sub(r"<[^>]+>", " ", re.sub(r"(?is)<(script|style).*?</\1>", " ", htm)))
    return re.sub(r"[ \t]+", " ", re.sub(r"\n\s*\n+", "\n\n", plain)).strip()[:4000]


def parse(raw):
    """Raw RFC822 bytes -> {"from", "subject", "date", "body"}."""
    msg = email.message_from_bytes(raw)
    try:
        d = email.utils.parsedate_to_datetime(msg.get("Date")).date()
    except Exception:
        d = datetime.date.today()
    return {"from": _decode(msg.get("From")), "subject": _decode(msg.get("Subject")), "date": d, "body": _body(msg)}


def relevant(m):
    """Cheap filter before any AI call: about an application, and not a job alert or newsletter."""
    text = f"{m['subject']}\n{m['from']}\n{m['body'][:1500]}"
    return bool(RELEVANT.search(text)) and not NOISE.search(f"{m['subject']}\n{m['body'][:600]}")


def fetch_new(store, connect=None):
    """New emails since the last check (by UID), read-only. -> list of parsed emails."""
    box = connect() if connect else imaplib.IMAP4_SSL("imap.gmail.com")
    if not connect:
        box.login(os.getenv("GMAIL_ADDRESS"), os.getenv("GMAIL_APP_PASSWORD"))
    try:
        box.select("INBOX", readonly=True)                 # read-only: nothing is marked as read
        last = int(store.get("inbox:last_uid") or 0)
        if last:
            typ, data = box.uid("search", None, f"UID {last + 1}:*")
        else:
            since = (datetime.date.today() - datetime.timedelta(days=FIRST_DAYS)).strftime("%d-%b-%Y")
            typ, data = box.uid("search", None, f"SINCE {since}")
        uids = [int(u) for u in (data[0] or b"").split() if int(u) > last]
        out = []
        for uid in uids[-200:]:
            typ, msg = box.uid("fetch", str(uid), "(BODY.PEEK[])")
            raw = next((p[1] for p in msg if isinstance(p, tuple)), None)
            if raw:
                m = parse(raw)
                m["uid"] = uid
                out.append(m)
        if uids:
            store.set("inbox:last_uid", str(max(uids)))
        return out
    finally:
        try:
            box.logout()
        except Exception:
            pass


# ------------------------------------------------------------------ deciding
CLASSIFY = (
    "You read one email the user received about his job and PhD applications, and decide what it means for his "
    "application sheets. POSITIONS lists his applications (row reference | employer | title | status).\n"
    'Return ONLY JSON {"result": "applied" | "interview" | "rejected" | "offer" | "task" | "none", "row": "<row '
    'reference exactly as in POSITIONS, or NONE>", "sure": true or false, "summary": "at most 12 words", '
    '"interview_on": "YYYY-MM-DD when the email gives the interview date, else null"}.\n'
    "applied = an automatic or personal confirmation that his application was received. interview = an invitation "
    "to an interview or a call. rejected = they will not continue with him. offer = a job or PhD offer. task = a test "
    "task or assignment to do. none = anything else (job alerts, newsletters, a reminder to apply, marketing). "
    "result is what the email says even when you cannot tell which position it is about: then row is NONE and sure is "
    "false (a rejection that names no employer is still rejected). sure = true only when the email clearly names the "
    "employer AND the position (or the employer has only one row).")


def positions(agent):
    """The rows an email can be about: every row with a title in the three sheets (row | employer | title | status)."""
    from linda.skills import phd
    cfg, lines = agent.cfg, []
    for n, tab in phd.tabs(cfg).items():
        rows = phd._rows_or_empty(cfg, tab)
        for i, r in enumerate(rows[1:], 2):
            if r[0].strip() and r[0].strip().upper() != phd.settings(cfg)["insert_above"].upper():
                status = " ".join(x for x in (r[5].strip(), r[7].strip()) if x) or "open"
                lines.append(f"{phd.ref_arg(cfg, (tab, i))} | {r[1][:30]} | {r[0][:80]} | {status}")
    return lines


STOP = {"with", "your", "from", "that", "this", "have", "will", "about", "position", "application", "candidate",
        "thank", "dear", "regards", "university", "research", "fellow", "phd", "norway", "germany", "applied", "open"}


def _words(text):
    return {w for w in re.findall(r"[a-zæøåäöüß0-9]{4,}", (text or "").lower()) if w not in STOP}


def candidates(rows, m, keep=25):
    """The rows that share words with the email (employer, sender domain, title), best first: a small prompt that
    every free model takes. All rows when the sheets are small."""
    if len(rows) <= keep:
        return rows
    domain = re.findall(r"@([\w.-]+)", m["from"])
    mail = _words(f"{m['from']} {' '.join(domain)} {m['subject']} {m['body'][:2000]}")
    scored = sorted(((len(_words(r) & mail), i, r) for i, r in enumerate(rows)), reverse=True)
    return [r for n, _, r in scored[:keep] if n > 0]


def classify(agent, m, rows):
    from linda.skills import phd
    rows = candidates(rows, m)
    raw = phd._llm(agent, CLASSIFY, "POSITIONS:\n" + ("\n".join(rows) or "(none matches)") + f"\n\nEMAIL\nFrom: {m['from']}\nSubject: "
                   f"{m['subject']}\nDate: {m['date']}\n\n{m['body'][:3000]}", temp=0)
    obj = phd._json(raw)
    if not obj:
        return None
    res = str(obj.get("result", "none")).lower()
    return {"result": res if res in RESULTS else "none", "row": phd.parse_ref(agent.cfg, str(obj.get("row") or "")),
            "sure": obj.get("sure") is True, "summary": str(obj.get("summary") or "")[:120],
            "interview_on": str(obj["interview_on"])[:10] if re.match(r"\d{4}-\d\d-\d\d",
                                                                    str(obj.get("interview_on") or "")) else None}


def apply(agent, m, c):
    """Writes the result to the sheet. -> (what was done, undo record) or (None, None) when nothing changes."""
    from linda.skills import phd
    tab, row = c["row"]
    sheet = phd.Sheet(agent.cfg, tab)
    before = sheet.rows(row, row)[0]
    if c["result"] == "applied":
        if before[5].strip():
            return None, None                              # already has a status
        status, title, _ = sheet.mark_applied(row, m["date"])
        return f"{status}", {"tab": tab, "row": row, "col": "F", "old": before[5], "colour": "none"}
    if phd.result_of(before[7].split("-")[0].strip()) == c["result"]:
        return None, None                                  # the same result is already there
    text, title = sheet.mark_result(row, c["result"], m["date"])
    colour = "yellow" if before[5].strip().lower().startswith("applied") else "none"
    return text, {"tab": tab, "row": row, "col": "H", "old": before[7], "colour": colour}


def undo(agent):
    """Takes back the last change made from an email. -> reply text."""
    from linda.skills import phd
    rec = json.loads(agent.store.get("inbox:last_change") or "null")
    if not rec:
        return "Nothing from an email to undo."
    sheet = phd.Sheet(agent.cfg, rec["tab"])
    sheet.api.values().update(spreadsheetId=sheet.sid, range=sheet._a1(f"{rec['col']}{rec['row']}"),
                              valueInputOption="RAW", body={"values": [[rec["old"]]]}).execute()
    colour = phd.APPLIED_YELLOW if rec["colour"] == "yellow" else {"red": 1, "green": 1, "blue": 1}
    end = 6 if rec["colour"] == "yellow" else 8
    reqs = [{"repeatCell": {"range": {"sheetId": sheet.gid(), "startRowIndex": rec["row"] - 1, "endRowIndex": rec["row"],
                                      "startColumnIndex": 0, "endColumnIndex": 8},
                            "cell": {"userEnteredFormat": {"backgroundColor": {"red": 1, "green": 1, "blue": 1}}},
                            "fields": "userEnteredFormat.backgroundColor"}}]
    if rec["colour"] == "yellow":
        reqs.append({"repeatCell": {"range": {"sheetId": sheet.gid(), "startRowIndex": rec["row"] - 1,
                                              "endRowIndex": rec["row"], "startColumnIndex": 0, "endColumnIndex": end},
                                    "cell": {"userEnteredFormat": {"backgroundColor": colour}},
                                    "fields": "userEnteredFormat.backgroundColor"}})
    sheet.api.batchUpdate(spreadsheetId=sheet.sid, body={"requests": reqs}).execute()
    agent.store.set("inbox:last_change", "null")
    return f"↩️ Undone: {phd.ref_label(agent.cfg, (rec['tab'], rec['row']))} is back to \"{rec['old'] or 'empty'}\"."


# ------------------------------------------------------------------ the check
def check(agent, tg, connect=None):
    """Reads new emails and acts on the application replies. -> number of emails acted on."""
    from linda.channels.telegram.telegram import Html, esc, topic
    from linda.skills import phd
    mails = [m for m in fetch_new(agent.store, connect) if relevant(m)]
    if not mails:
        return 0
    rows = positions(agent)
    done = 0
    for m in mails:
        c = classify(agent, m, rows)
        if not c or c["result"] == "none":
            continue
        sender = esc(re.sub(r"\s*<.*?>", "", m["from"])[:50])
        when = f"{m['date']:%d.%m.%Y}"
        with topic(tg, "phd"):
            if not (c["row"] and c["sure"]):               # not sure which row: ask, never guess
                if c["result"] == "applied":
                    continue                               # "we received it": you mark those yourself, no question
                tg.send_styled("From your email", icon="📬", intro=Html(
                    f"{sender} ({when}): <i>{esc(m['subject'][:90])}</i>\n{esc(c['summary'])}\n"
                    f"It looks like <b>{c['result']}</b>, but I can't tell which row. Reply like: "
                    f"<code>norway 3 {c['result']} {m['date']:%d.%m}</code>"))
                continue
            try:
                what, rec = apply(agent, m, c)
            except Exception as e:
                print("[inbox] could not update the sheet:", repr(e)[:150])
                from linda import health
                health.record(agent, "inbox", e)
                continue
            if not what:
                continue
            agent.store.set("inbox:last_change", json.dumps(rec))
            label = phd.ref_label(agent.cfg, c["row"]).capitalize()
            tg.send_styled("From your email", icon="📬", intro=Html(
                f"{sender} ({when}): <i>{esc(m['subject'][:90])}</i>\n{esc(c['summary'])}\n"
                f"{label} → <b>{esc(what)}</b> in the sheet."), footer="Wrong? /inbox undo")
            done += 1
            if c["result"] == "interview":                 # a prep task (due the day before) + the prep sheet
                try:
                    r = phd.Sheet(agent.cfg, c["row"][0]).rows(c["row"][1], c["row"][1])[0]
                    phd.interview_task(agent, r[0], r[1], c.get("interview_on"))
                except Exception as e:
                    print("[inbox] interview task:", repr(e)[:120])
                try:
                    phd.send_prep(agent, tg, c["row"])
                except Exception as e:
                    print("[inbox] prep:", repr(e)[:120])
    print(f"[inbox] {len(mails)} application emails, {done} rows updated")
    return done


def due(store, now=None):
    """About once an hour (only when a mailbox is set up)."""
    if not configured():
        return False
    now = now or time.time()
    last = float(store.get("inbox:last_check") or 0)
    if last and now - last < INTERVAL_S:                   # never checked: now
        return False
    store.set("inbox:last_check", str(now))
    return True
