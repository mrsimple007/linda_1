"""/norway: PhD application assistant.

    /norway                  nearest 5 open deadlines from the sheet (+ how to use)
    /norway deadlines [n]    nearest n deadlines
    /norway find [at A125]   scan Jobbnorge, keep fits >= 3, insert them into the sheet, verify
    /norway letter <row | Jobbnorge link or id | pasted ad text>   motivation letter (.docx) + check list

Facts about the user, scoring rules and writing rules live in <data_dir>/phd/context.md (personal, not in the repo).
Never applies, emails or contacts anyone: it only finds, saves and drafts."""
import calendar
import datetime
import html as htmllib
import os
import pathlib
import re
import threading
import time

import requests

SEARCH = "https://publicapi.jobbnorge.no/v3/jobs"           # every open job matching a term, in one response
AD = "https://id.jobbnorge.no/api/joblisting"               # the ad text the job page loads by JavaScript
TERMS = ("phd", "stipendiat", "doctoral", "research fellow", "fellowship", "candidate")
JOB_URL = "https://www.jobbnorge.no/en/available-jobs/job/{}"
SHORT = {"norwegian university of science and technology": "NTNU", "ntnu": "NTNU", "university of oslo": "Uni Oslo",
         "uit the arctic university of norway": "UiT", "uit": "UiT", "university of stavanger": "Uni Stavanger",
         "university of bergen": "Uni Bergen", "norwegian university of life sciences": "Uni of Life Sciences",
         "university of agder": "University of Agder", "university of south-eastern norway": "USN",
         "oslomet": "OsloMet", "nord university": "Nord University", "university of inland norway": "INN"}
_busy = threading.Lock()                                    # one long job (scan or letter) at a time
_UA = {"User-Agent": "Mozilla/5.0 (Linda personal assistant)"}


# ------------------------------------------------------------------ config, context
def settings(cfg):
    p = dict(cfg.get("phd") or {})
    p.setdefault("tab", "Sheet1")
    p.setdefault("insert_above", "GRADUATE PROGRAMMS")
    p.setdefault("min_fit", 3)
    return p


def context(cfg, *sections):
    """Sections of phd/context.md by number ('2', '3', ...); all of it when none are given."""
    f = pathlib.Path(cfg.get("data_dir", "data")).expanduser() / "phd" / "context.md"
    if not f.exists():
        raise RuntimeError(f"{f} is missing: it holds your facts for letters and the fit rules")
    text = f.read_text(encoding="utf-8")
    if not sections:
        return text
    parts = re.split(r"(?m)^## ", text)
    return "\n\n".join("## " + p.strip() for p in parts if p.split(".")[0].strip() in sections)


# ------------------------------------------------------------------ dates
_MON = {m.lower(): i for i, m in enumerate(calendar.month_name) if m}
_MON.update({m.lower(): i for i, m in enumerate(calendar.month_abbr) if m})
_MON["sept"] = 9


def parse_deadline(s):
    """Every format the sheet uses -> date, or None. ' 24th January 2027', '30 Apr 2026 - 23:59', '31.01.2027',
    '2027-01-31', '28/02/2026', '15.Jan.2026', 'December 1, 2026'."""
    s = str(s or "").strip()
    try:
        m = re.match(r"(\d{4})-(\d{1,2})-(\d{1,2})", s)
        if m:
            return datetime.date(int(m[1]), int(m[2]), int(m[3]))
        m = re.match(r"(\d{1,2})[./](\d{1,2})[./](\d{4})", s)
        if m:
            return datetime.date(int(m[3]), int(m[2]), int(m[1]))
        m = re.match(r"(\d{1,2})(?:st|nd|rd|th)?[\s.]+([A-Za-z]+)\.?[\s.,]+(\d{4})", s)
        if m and m[2].lower() in _MON:
            return datetime.date(int(m[3]), _MON[m[2].lower()], int(m[1]))
        m = re.match(r"([A-Za-z]+)\.?\s+(\d{1,2})(?:st|nd|rd|th)?,?\s+(\d{4})", s)
        if m and m[1].lower() in _MON:
            return datetime.date(int(m[3]), _MON[m[1].lower()], int(m[2]))
    except ValueError:
        return None
    return None


def sheet_date(d):
    """The Jobbnorge block's own format: ' 24th January 2027' (leading space, ordinal day, month name)."""
    suf = "th" if 10 <= d.day % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(d.day % 10, "th")
    return f" {d.day}{suf} {calendar.month_name[d.month]} {d.year}"


def when(d, today=None):
    today = today or datetime.date.today()
    n = (d - today).days
    return "today" if n == 0 else "tomorrow" if n == 1 else f"in {n} days"


# ------------------------------------------------------------------ Google Sheet
def _service(cfg):
    from google.oauth2 import service_account
    from googleapiclient.discovery import build
    f = os.path.expanduser((cfg.get("finance") or {}).get("credentials_file", "~/.config/linda/google-service-account.json"))
    cr = service_account.Credentials.from_service_account_file(f, scopes=["https://www.googleapis.com/auth/spreadsheets"])
    return build("sheets", "v4", credentials=cr, cache_discovery=False).spreadsheets()


APPLIED_YELLOW = {"red": 1, "green": 1, "blue": 0}       # the yellow of the sheet's applied rows


class Sheet:
    def __init__(self, cfg):
        p = settings(cfg)
        if not p.get("spreadsheet_id"):
            raise RuntimeError("phd.spreadsheet_id is not set in config.yaml")
        self.sid, self.tab, self.anchor = p["spreadsheet_id"], p["tab"], p["insert_above"]
        self.api = _service(cfg)

    def _a1(self, rng):
        return "'" + self.tab.replace("'", "''") + "'!" + rng

    def rows(self, first=1, last=None):
        """Rows A..I, padded to 9 cells. first/last are 1-based sheet rows."""
        rng = f"A{first}:I{last}" if last else f"A{first}:I"
        vals = self.api.values().get(spreadsheetId=self.sid, range=self._a1(rng)).execute().get("values", [])
        n = (last - first + 1) if last else len(vals)
        vals += [[]] * (n - len(vals))
        return [[str(c) for c in (r + [""] * 9)[:9]] for r in vals]

    def gid(self):
        meta = self.api.get(spreadsheetId=self.sid, fields="sheets.properties").execute()
        for s in meta["sheets"]:
            if s["properties"]["title"] == self.tab:
                return s["properties"]["sheetId"]
        raise RuntimeError(f"tab {self.tab!r} not found")

    def anchor_row(self, rows):
        for i, r in enumerate(rows, 1):
            if r[0].strip().upper() == self.anchor.upper():
                return i
        raise RuntimeError(f"no row with {self.anchor!r} in column A: give a row, like /norway find at A125")

    def insert(self, at, values):
        """Inserts len(values) empty rows at sheet row `at`, writes A..G, reads back. Nothing old is written over.
        -> (ok, problem). On a failed check the inserted rows are removed again."""
        n = len(values)
        before = self.rows()
        count = sum(1 for r in before if any(c.strip() for c in r))
        above, below = before[at - 2] if at >= 2 else None, before[at - 1] if at - 1 < len(before) else [""] * 9
        gid = self.gid()
        rng = {"sheetId": gid, "dimension": "ROWS", "startIndex": at - 1, "endIndex": at - 1 + n}
        self.api.batchUpdate(spreadsheetId=self.sid, body={"requests": [
            {"insertDimension": {"range": rng, "inheritFromBefore": at > 1}}]}).execute()
        self.api.values().update(spreadsheetId=self.sid, range=self._a1(f"A{at}:G{at + n - 1}"),
                                 valueInputOption="RAW", body={"values": values}).execute()
        after = self.rows()
        problem = ""
        if above is not None and after[at - 2] != above:
            problem = f"row {at - 1} above the block changed"
        elif [r[:7] for r in after[at - 1:at - 1 + n]] != [(v + [""] * 7)[:7] for v in values]:
            problem = "the new rows do not read back as written"
        elif after[at - 1 + n] != below:
            problem = f"the row below the block (was row {at}) changed"
        elif sum(1 for r in after if any(c.strip() for c in r)) != count + n:
            problem = "the number of filled rows is off"
        if problem:                                       # undo: take our rows out again
            self.api.batchUpdate(spreadsheetId=self.sid, body={"requests": [
                {"deleteDimension": {"range": rng}}]}).execute()
            restored = self.rows() == before
            return False, problem + ("; I removed the new rows, the sheet is as before" if restored else
                                     "; I removed the new rows but the sheet still differs, please check it")
        return True, ""


    def mark_applied(self, row, day=None):
        """Status (F) = 'Applied - DD.MM.YYYY' and A..F yellow, the way the sheet marks applications. Only F and the
        background of A..F change; read back after. -> (status written, title). 'already' when it was applied."""
        day = day or datetime.date.today()
        r = self.rows(row, row)[0]
        if not r[0].strip():
            raise RuntimeError(f"row {row} of the sheet is empty")
        old = r[5].strip()
        if old.lower().startswith("applied"):
            return "already", r[0].strip(), old
        if old:
            raise RuntimeError(f"row {row} already has the status {old!r}, so I left it as it is")
        status = f"Applied - {day:%d.%m.%Y}"
        self.api.values().update(spreadsheetId=self.sid, range=self._a1(f"F{row}"), valueInputOption="RAW",
                                 body={"values": [[status]]}).execute()
        self.api.batchUpdate(spreadsheetId=self.sid, body={"requests": [{"repeatCell": {
            "range": {"sheetId": self.gid(), "startRowIndex": row - 1, "endRowIndex": row,
                      "startColumnIndex": 0, "endColumnIndex": 6},
            "cell": {"userEnteredFormat": {"backgroundColor": APPLIED_YELLOW}},
            "fields": "userEnteredFormat.backgroundColor"}}]}).execute()
        back = self.rows(row, row)[0]
        if back[5] != status or back[:5] != r[:5] or back[6:] != r[6:]:
            raise RuntimeError(f"row {row} does not read back as expected, please check it in the sheet")
        return status, r[0].strip(), old


def find_row(rows, what):
    """Sheet row (1-based) of a Jobbnorge / EURAXESS id or link, else None."""
    m = re.search(r"(\d{5,7})", what or "")
    if not m:
        return None
    for i, r in enumerate(rows, 1):
        if re.search(r"(?:jobbnorge\.no/\S*?/|euraxess\.ec\.europa\.eu/jobs/)" + m[1] + r"\b", r[4]):
            return i
    return None


def letter_row(cfg, what):
    """The sheet row a '/norway letter …' argument is about, or None (pasted ad text, or not in the sheet)."""
    w = what.strip()
    m = re.fullmatch(r"(?:row\s*)?[aA]?(\d{1,4})", w)
    if m:
        return int(m[1])
    if len(w) <= 400 and re.search(r"\d{5,7}", w):
        try:
            return find_row(Sheet(cfg).rows(), w)
        except Exception as e:
            print("[phd] row lookup:", repr(e)[:120])
    return None


# "I applied", "applied 113", "applied to row 113", "topshirdim", "подал": short messages only
APPLIED = re.compile(r"^\s*(?:i\s+(?:have\s+|just\s+|already\s+)?)?(?:applied|submitted|topshirdim|подала?)"
                     r"(?:\s+(?:to|for|it|this|row|the\s+row|one))*\s*[aA]?(\d{1,4})?\s*[.!]*\s*$", re.I)
LAST_LETTER_DAYS = 14


def remember_letter(store, row):
    if store is not None and row:
        store.set("phd:last_letter", f"{row} {datetime.date.today()}")


def last_letter(store, today=None):
    """Row of the last letter written (within LAST_LETTER_DAYS), or None."""
    v = (store.get("phd:last_letter") if store is not None else None) or ""
    try:
        row, d = v.split()
        if ((today or datetime.date.today()) - datetime.date.fromisoformat(d)).days <= LAST_LETTER_DAYS:
            return int(row)
    except ValueError:
        pass
    return None


def mark(agent, tg, row):
    from linda.channels.telegram.telegram import esc
    if row is None:
        return tg.send_styled("Applied", icon="🎓", intro="Which row? Write: applied 113")
    try:
        status, title, old = Sheet(agent.cfg).mark_applied(row)
    except Exception as e:
        return tg.send_styled("Applied", icon="⚠️", intro=esc(str(e)))
    if status == "already":
        return tg.send_styled("Applied", icon="🎓", intro=f"Row {row} ({esc(title[:90])}) is already marked: {esc(old)}.")
    return tg.send_styled("Applied", icon="✅", intro=f"Row {row}: {esc(title[:120])}\nMarked <b>{esc(status)}</b>, "
                          "row coloured yellow in the sheet. Good luck!")


def telegram_text(agent, tg, text):
    """Plain 'I applied' after a letter: mark that row. -> True if handled."""
    m = APPLIED.match(text or "")
    if not m:
        return False
    row = int(m[1]) if m[1] else last_letter(getattr(agent, "store", None))
    if row is None:
        return False                                      # no letter to refer to: an ordinary message
    print(f"[phd] applied -> row {row}")
    from linda.channels.telegram.telegram import topic
    with topic(tg, "phd"):
        mark(agent, tg, row)
    return True


def known_ids(rows):
    """Jobbnorge / EURAXESS ids and normalised titles already in the sheet (every row, Expired ones too)."""
    ids, titles = set(), set()
    for r in rows:
        for c in r:
            for m in re.finditer(r"(jobbnorge\.no/\S*?/(\d{5,7}))|(euraxess\.ec\.europa\.eu/jobs/(\d+))", c):
                ids.add(("jn", m[2]) if m[2] else ("eu", m[4]))
        if r[0].strip():
            titles.add(_norm(r[0]))
    return ids, titles


def _norm(s):
    return re.sub(r"[^a-z0-9]+", " ", str(s).lower()).strip()


# ------------------------------------------------------------------ Jobbnorge
def open_positions(today=None):
    today = today or datetime.date.today()
    seen = {}
    for term in TERMS:
        r = requests.get(SEARCH, params={"OrderBy": "Published", "Period": "All", "language": 2, "term": term,
                                         "page": 1}, headers=_UA, timeout=30)
        r.raise_for_status()
        for j in r.json().get("jobs", []):
            seen[j["id"]] = j
    out = []
    for j in seen.values():
        title, typ = j.get("title", ""), ((j.get("jobType") or {}).get("name") or "").lower()
        if "postdoc" in title.lower() or "postdok" in typ:
            continue
        if not ("stipendiat" in typ or re.search(r"\bph\.?\s?d\b|doctoral|stipendiat", title, re.I)):
            continue
        dl = parse_deadline(j.get("deadline"))
        if not dl or dl <= today:                         # open = deadline after today
            continue
        out.append({"id": str(j["id"]), "title": title.strip(), "employer": (j.get("employer") or "").strip(),
                    "department": (j.get("department") or "").strip(), "deadline": dl,
                    "link": JOB_URL.format(j["id"])})
    return sorted(out, key=lambda x: x["deadline"])


def _clean(h):
    h = re.sub(r"(?i)<br\s*/?>|</p>|</li>|</h\d>", "\n", h or "")
    h = re.sub(r"(?i)<li[^>]*>", "- ", h)
    return re.sub(r"[ \t]+", " ", htmllib.unescape(re.sub(r"<[^>]+>", "", h))).strip()


def ad(job_id):
    """-> (full ad text, application reference number). English when the ad has it, else Norwegian."""
    for lang in (2, 1):
        r = requests.get(AD, params={"jobId": job_id, "languageId": lang}, headers=_UA, timeout=30)
        if r.status_code != 404:
            break
    r.raise_for_status()
    text = "\n\n".join(f"{c.get('heading') or ''}\n{_clean(c.get('text'))}".strip()
                       for c in r.json().get("components", []))
    ref = ""
    try:
        ref = requests.get(AD + "/job-info", params={"jobId": job_id, "languageId": lang}, headers=_UA,
                           timeout=30).json().get("internalReference") or ""
    except Exception:
        pass
    return re.sub(r"\n{3,}", "\n\n", text), ref


def short_uni(employer):
    e = re.sub(r"\s*\(.*?\)", "", employer).strip().lower()
    for part in [e, e.split(",")[0]] + [x.strip() for x in re.split(r"\s+[-–]\s+", e)]:   # "NTNU - Norwegian ..."
        if part in SHORT:
            return SHORT[part]
    return employer


# ------------------------------------------------------------------ AI steps
def _llm(agent, system, user, temp=0.1):
    from linda.channels.telegram.common import llm_text
    return llm_text(agent, system, user, temp=temp)


def _strong(agent, system, user, temp=0.3, patience=240):
    """Letters need the best model: wait (up to `patience` s) for the first provider instead of falling back to a
    small one. -> (text, name of the model that wrote it)."""
    provs = [p for p in (getattr(agent, "providers", None) or []) if p.enabled]
    want = settings(agent.cfg).get("letter_provider") or (provs[0].name if provs else "")
    best = next((p for p in provs if p.name == want), None)
    end = time.time() + patience
    while best is not None and time.time() < end:
        if not best.ready():
            time.sleep(min(max(best.cool_until - time.time(), 1), 30))
            continue
        try:
            r = best.chat([{"role": "system", "content": system}, {"role": "user", "content": user}], None,
                          effort="medium", temp=temp, timeout=120, max_tokens=8000)
            txt = (getattr(r, "content", "") or "").strip()
            if txt:
                return txt, best.name
        except Exception as e:
            best.cool(e)
            print(f"[phd] {best.name}: {repr(e)[:120]}")
            if getattr(e, "status_code", 0) == 429 and best.cool_until - time.time() > patience:
                break                                     # daily quota gone: waiting won't help
    return _llm(agent, system, user, temp), "fallback"


def _json(raw):
    from linda.channels.telegram.common import _json_obj
    return _json_obj(raw) or {}


def screen_titles(agent, jobs):
    """One call per 60 titles: drop the clear skips before reading any ad."""
    rules = context(agent.cfg, "3")
    keep = []
    for k in range(0, len(jobs), 60):
        batch = jobs[k:k + 60]
        lines = "\n".join(f"{i}. {j['title']} | {j['employer']} | {j['department']}" for i, j in enumerate(batch))
        obj = _json(_llm(agent, "You pre-screen PhD positions for one applicant, from the title only.\n" + rules +
                         '\nReturn ONLY JSON {"keep": [numbers]}: every position that could score 3 or more once the '
                         "ad is read: machine learning, AI, data, NLP, vision, imaging or signal processing must be "
                         "part of the topic. Drop pure physics, chemistry, mechanics, combustion, fluid flow, materials "
                         "and the skip fields. When the title names an ML-type method, keep it.", lines))
        nums = obj.get("keep")
        if not isinstance(nums, list):
            keep += batch                                 # the model failed: read them all rather than lose one
            continue
        keep += [batch[i] for i in nums if isinstance(i, int) and 0 <= i < len(batch)]
    return keep


def score(agent, job, text):
    obj = _json(_llm(agent, "You score one PhD position for one applicant after reading the full ad.\n" +
                     context(agent.cfg, "2", "3") +
                     '\nReturn ONLY JSON {"fit": 0-5, "reason": "at most 8 words, what matches", "risks": ["a '
                     'required degree, grade, language or skill he does not have, in a few words"], "phd": true}. '
                     "fit 0 = skip. risks only from the ad's required criteria.",
                     f"{job['title']}\n{job['employer']}, {job['department']}\n\n{text[:5000]}"))
    try:
        fit = int(obj["fit"])
    except (KeyError, TypeError, ValueError):
        return None                                       # no answer (AI busy): unscored, never "skip"
    if obj.get("phd") is False:
        fit = 0
    risks = [str(x).strip() for x in (obj.get("risks") or []) if str(x).strip()][:3]
    return fit, str(obj.get("reason") or "").strip()[:80], risks


# ------------------------------------------------------------------ Job A: find and save
def find(agent, at=None, progress=print):
    cfg, today = agent.cfg, datetime.date.today()
    sheet = Sheet(cfg)
    rows = sheet.rows()
    ids, titles = known_ids(rows)
    jobs = open_positions(today)
    new = [j for j in jobs if ("jn", j["id"]) not in ids and _norm(j["title"]) not in titles]
    progress(f"{len(jobs)} open PhD positions on Jobbnorge, {len(new)} not in your sheet yet. Reading the likely fits…")
    cand = screen_titles(agent, new)
    kept, unscored = [], []
    for j in cand:
        try:
            text, ref = ad(j["id"])
        except Exception as e:
            print("[phd] ad", j["id"], repr(e)[:120])
            continue
        got = None
        for wait in (0, 30, 60):                          # free tiers: Groq 8K tokens/min, Gemini 503s
            time.sleep(wait)
            got = score(agent, j, text)
            if got:
                break
        if not got:
            unscored.append(j)
            print(f"[phd] could not score: {j['title'][:70]}")
            continue
        fit, reason, risks = got
        print(f"[phd] fit {fit}: {j['title'][:70]}")
        if fit >= settings(cfg)["min_fit"]:
            kept.append({**j, "fit": fit, "reason": reason, "risks": risks, "ref": ref})
    kept.sort(key=lambda j: j["deadline"])
    result = {"scanned": len(jobs), "new": len(new), "read": len(cand), "kept": kept, "row": None, "problem": "",
              "tsv": None, "unscored": unscored}
    if not kept:
        return result
    values = []
    for j in kept:
        info = f"Fit {j['fit']} - {j['reason']}" if j["reason"] else f"Fit {j['fit']}"
        days = (j["deadline"] - today).days
        if days <= 7:
            info += f". Deadline in {days} days"
        if j["risks"]:
            info += ". ⚠️ " + "; ".join(j["risks"])
        values.append([j["title"], short_uni(j["employer"]), "Norway", sheet_date(j["deadline"]), j["link"], "", info])
    start = at or sheet.anchor_row(rows)
    try:
        ok, problem = sheet.insert(start, values)
        result.update(row=start if ok else None, problem=problem)
    except Exception as e:
        if "403" not in str(e) and "PERMISSION" not in str(e).upper():
            raise
        result["problem"] = "the sheet refused the write (the service account needs edit access)"
    if not result["row"]:
        f = pathlib.Path(cfg.get("data_dir", "data")).expanduser() / "phd" / f"new-rows-{today}.tsv"
        f.write_text("\n".join("\t".join(c.replace("\t", " ") for c in v) for v in values) + "\n", encoding="utf-8")
        result["tsv"], result["paste_at"] = f, start
    return result


# ------------------------------------------------------------------ Job B: deadlines
def deadlines(cfg, n=5, today=None, rows=None):
    today = today or datetime.date.today()
    rows = rows if rows is not None else Sheet(cfg).rows()
    out = []
    for i, r in enumerate(rows[1:], 2):
        if r[5].strip():                                  # applied, rejected, expired...: not a to-do
            continue
        d = parse_deadline(r[3])
        if not d or d < today:
            continue
        fit = re.search(r"\bfit\s*(\d)", r[6], re.I)
        warn = r[6].split("⚠️", 1)[1].strip() if "⚠️" in r[6] else ""
        out.append({"row": i, "date": d, "title": r[0].strip(), "uni": r[1].strip() or r[2].strip(),
                    "fit": fit[1] if fit else "", "link": r[4].strip(), "warn": warn})
    out.sort(key=lambda x: (x["date"], x["row"]))
    if len(out) > n:
        last = out[n - 1]["date"]
        out = [x for x in out if x["date"] <= last]       # a tie on the last date comes along
    return out


def deadline_lines(items, today=None):
    from linda.channels.telegram.telegram import esc
    today = today or datetime.date.today()
    lines = []
    for k, x in enumerate(items, 1):
        parts = [f"{x['date'].day} {x['date']:%b} ({when(x['date'], today)})", esc(x["uni"]),
                 esc(x["title"][:90])]
        if x["fit"]:
            parts.append(f"Fit {x['fit']}")
        if x["link"]:
            parts.append(f'<a href="{esc(x["link"])}">link</a>')
        line = f"{k}. " + " | ".join(parts) + f" <i>(row {x['row']})</i>"
        if x["warn"]:
            line += f"\n     ⚠️ {esc(x['warn'][:160])}"
        lines.append(line)
    return lines


# ------------------------------------------------------------------ Job C: letter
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


def unknown_numbers(letter, facts, ad_text):
    """Numbers in the letter that are neither in his facts nor in the ad: possibly invented."""
    known = facts + "\n" + ad_text
    nums = set(re.findall(r"\d[\d.,]*%?", letter))
    return sorted(x for x in nums if x.rstrip(".,") not in known and len(x.rstrip(".,%")) >= 2
                  and not re.fullmatch(r"(19|20)\d\d", x.rstrip(".,")))


LETTER_SYS = (
    "You write one PhD motivation letter for Muslimbek. Facts, structure and writing rules:\n\n{ctx}\n\n"
    "Use ONLY facts from section 2. A fact the letter needs that is not there goes in [square brackets] and in "
    "CHECK. Never claim a skill from the 'never claim' list. Every requirement of the ad he does not meet goes in "
    "MISMATCH (not in the letter). Today is {today}.\n"
    "Length: 700 to 800 words. Opening about 80 words, the Norway research paragraph about 110 words, the current-work paragraph about 90 words, each numbered "
    "item 60 to 80 words in three or four sentences (what the ad asks for, in its words; what he did, with names and "
    "numbers; why that is directly relevant to this project), closing about 60 words. The Rhine-Waal exchange (2024) is a study period, not "
    "a project; at UiT (2022) he did the research internship described in the facts. Never mention a thesis supervisor or a referee (they are unknown).\n"
    "Answer in exactly this form, nothing before or after:\n===LETTER===\n<the letter, plain text, paragraphs "
    "separated by a blank line, numbered items as '1. Label: detail'>\n===CHECK===\n- <a fact to confirm before "
    "sending>\n===MISMATCH===\n- <a required criterion he may not meet>\n===INSTITUTION===\n<short name>")


EDITOR_SYS = (
    "You edit a PhD motivation letter before the applicant sees it. His facts and the rules:\n\n{ctx}\n\n"
    "Do all of this:\n1. Check EVERY claim against section 2. A claim that is not stated there (an outcome, a "
    "purpose, 'peer-reviewed', 'safety-critical', what a model predicts, which project did what) is rewritten to say "
    "only what section 2 says, or removed. Never merge two projects into one. The POSITION block (title, employer, "
    "reference number, link) and the ad are true: keep them, and keep the opening sentence that names the position.\n2. Length 650 to 800 words: if "
    "shorter, add specific facts from section 2 that match the ad, and specific phrases of the ad. Never add an "
    "unsupported claim to reach the length.\n3. Keep the structure of section 7 and the writing rules of section 8. "
    "Also fix these words: {hits}.\nAnswer in exactly this form:\n===LETTER===\n<the full edited letter>\n"
    "===REMOVED===\n- <each unsupported claim you removed or rewrote, in a few words>")


EXPAND_SYS = (
    "This PhD motivation letter is {n} words; it must be 700 to 800. Facts and rules:\n\n{ctx}\n\n"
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
    m = re.findall(r"\brow (\d{1,4})\b", text)
    if len(set(m)) == 1:
        return m[0]
    links = re.findall(r"https?://\S*(?:jobbnorge\.no|euraxess\.ec\.europa\.eu)\S*", text)
    if len(set(links)) == 1:
        return links[0]
    try:
        rows = rows if rows is not None else Sheet(cfg).rows()
    except Exception as e:
        print("[phd] reply lookup:", repr(e)[:120])
        return None
    norm = lambda s: re.sub(r"\W+", " ", s.lower()).strip()
    t = norm(text)
    hits = [i for i, r in enumerate(rows, 1) if len(r[0].strip()) > 15 and norm(r[0]) in t]
    return str(hits[0]) if len(hits) == 1 else None


def ad_deadline(text):
    """'Application deadline: 31.12.2026' (or 'Søknadsfrist') in an ad -> date, or None."""
    m = re.search(r"(?:application deadline|deadline for applications?|søknadsfrist)\s*:?\s*([^\n]{6,40})", text or "", re.I)
    return parse_deadline(m[1].strip()) if m else None


def resolve(cfg, what):
    """'/norway letter …' argument -> (title, employer, ad text, reference, link, deadline date or None, short info)."""
    w = what.strip()
    if len(w) > 400:                                      # the ad itself, pasted
        return w.splitlines()[0][:120], "", w, "", "", ad_deadline(w), ""
    m = re.search(r"jobbnorge\.no/\S*?(\d{5,7})", w) or re.fullmatch(r"(\d{5,7})", w)
    if m:
        jid = m[1]
        text, ref = ad(jid)
        first = text.splitlines()[0] if text else f"Jobbnorge {jid}"
        return first, "", text, ref, JOB_URL.format(jid), ad_deadline(text), ""
    m = re.fullmatch(r"(?:row\s*)?[aA]?(\d{1,4})", w)
    if m:
        r = Sheet(cfg).rows(int(m[1]), int(m[1]))[0]
        if not r[0].strip():
            raise RuntimeError(f"row {m[1]} of the sheet is empty")
        jm = re.search(r"jobbnorge\.no/\S*?/(\d{5,7})", r[4])
        if not jm:
            raise RuntimeError(f"row {m[1]} is not a Jobbnorge ad, so I cannot read it: paste the ad text after "
                               "/norway letter")
        text, ref = ad(jm[1])
        return (r[0].strip(), r[1].strip(), text, ref, r[4].strip(), parse_deadline(r[3]) or ad_deadline(text),
                r[6].strip())
    if "euraxess" in w:
        raise RuntimeError("EURAXESS blocks automated reading. Paste the full ad text after /norway letter")
    raise RuntimeError("Give a sheet row (/norway letter 117), a Jobbnorge link or id, or paste the ad text")


def write_letter(agent, what):
    cfg = agent.cfg
    title, employer, text, ref, link, deadline, info = resolve(cfg, what)
    ctx = context(cfg, "2", "7", "8", "9")
    position = (f"POSITION: {title}\nEMPLOYER: {employer or 'see the ad'}\nREFERENCE NUMBER: {ref or 'not given'}\n"
                f"LINK: {link}")
    raw, model = _strong(agent, LETTER_SYS.format(ctx=ctx, today=f"{datetime.date.today():%d %B %Y}"),
               f"{position}\n\nFULL AD:\n{text[:9000]}", temp=0.4)
    models = {model}
    sec = _sections(raw)
    letter = tidy(sec.get("LETTER", ""))
    if len(letter.split()) < 300:
        raise RuntimeError("the AI did not return a full letter (the free models may be busy): try again in a minute")
    raw, model = _strong(agent, EDITOR_SYS.format(ctx=ctx, hits=", ".join(style_hits(letter)) or "none"),
                         f"{position}\n\nAD (excerpt):\n{text[:5000]}\n\nDRAFT LETTER:\n{letter}", temp=0.2)
    models.add(model)
    edited = _sections(raw)
    better = tidy(edited.get("LETTER", ""))
    if len(better.split()) >= 0.9 * len(letter.split()):  # the editor answered with a whole letter
        letter = better
    removed = [x for x in _bullets(edited.get("REMOVED")) if not (ref and ref in x)]
    if len(letter.split()) < 620:                         # free models write short: one pass that only adds facts
        raw, model = _strong(agent, EXPAND_SYS.format(ctx=ctx, n=len(letter.split())),
                             f"{position}\n\nAD (excerpt):\n{text[:5000]}\n\nLETTER:\n{letter}", temp=0.3)
        models.add(model)
        longer = tidy(_sections(raw).get("LETTER", ""))
        if len(longer.split()) > len(letter.split()):
            letter = longer
    hits = style_hits(letter)
    if hits:                                              # one rewrite pass for the words the rules ban
        fixed = tidy(_llm(agent, "Rewrite this letter changing ONLY the sentences that contain these words or "
                          "patterns: " + ", ".join(hits) + ". Keep every fact, number, paragraph and the structure. "
                          "No dashes. Return only the letter.", letter, temp=0.2))
        if len(fixed.split()) >= 0.8 * len(letter.split()):
            letter = fixed
        hits = style_hits(letter)
    check = _bullets(sec.get("CHECK"))
    check += [f"Removed by the fact check (not in your facts): {x}" for x in removed]
    raw, model = _strong(agent, VERIFY_SYS.format(facts=context(cfg, "2")), letter, temp=0)
    models.add(model)
    check += [f"Not in your facts, rewrite or confirm: \"{x}\"" for x in _bullets(_sections(raw).get("UNSUPPORTED"))]
    check += [f"Risky claim, confirm it is true: \"{x}\"" for x in risky(letter)]
    if "fallback" in models:
        check.insert(0, "Written while the main AI model was busy, by a weaker one: read it extra carefully")
    words = len(letter.split())
    if not 600 <= words <= 850:
        check.append(f"Length is {words} words (aim: 650 to 800)")
    check += [f"Number not in your facts or the ad: {x}"
              for x in unknown_numbers(letter, ctx + "\n" + (ref or "") + "\n" + title, text)]
    check += [f"Wording the rules ban, still in the letter: {x}" for x in hits]
    if re.search(r"\[[^\]]+\]", letter):
        check.append("Fill the [square brackets] in the letter")
    inst = (sec.get("INSTITUTION") or short_uni(employer) or "position").strip().splitlines()[0][:40]
    path = _docx(cfg, letter, inst, title)
    return {"path": path, "letter": letter, "check": check, "mismatch": _bullets(sec.get("MISMATCH")),
            "words": len(letter.split()),
            "title": title, "ref": ref, "link": link, "uni": short_uni(employer) if employer else "",
            "deadline": deadline, "info": info}


def _docx(cfg, letter, inst, title):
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
    name = re.sub(r"[^\w .-]+", "", f"Motivation letter - {inst} - {title}")[:110].strip() + ".docx"
    f = d / name
    doc.save(f)
    return f


# ------------------------------------------------------------------ Telegram
HELP = ("/norway: nearest deadlines\n/norway deadlines 10: more of them\n/norway find: scan Jobbnorge and save the "
        "fits to your sheet (add 'at A125' to choose the row)\n/norway letter 117: a motivation letter for sheet row "
        "117 (or a Jobbnorge link, or paste the ad text)\n/norway applied 117: mark row 117 as applied (or just write "
        "'applied' after a letter)")


def letter_caption(r, today=None):
    """Caption under the .docx (plain text, Telegram links the URL): position, short info, deadline, where to apply."""
    lines = [f"{r['title'][:200]}" + (f" | {r['uni']}" if r.get("uni") else "") + f" ({r['words']} words)"]
    if r.get("info"):
        lines.append(f"Info: {r['info'][:400]}")
    d = r.get("deadline")
    lines.append(f"Deadline: {d.day} {d:%B %Y} ({when(d, today)})" if d else "Deadline: not found, check the ad")
    if r.get("link"):
        lines.append(f"Apply: {r['link']}")
    return "\n".join(lines)[:1024]


def send_letter(tg, letter):
    """The letter as text in the chat too (after the .docx), so it can be read and copied on the phone."""
    from linda.channels.telegram.telegram import esc
    tg.send_html(esc(letter.strip()), plain=letter.strip())


def _background(tg, title, job):
    if not _busy.acquire(blocking=False):
        return tg.send_styled(title, icon="🎓", intro="I'm still on the last /norway job. I'll message you when it's done.")

    from linda.channels.telegram.telegram import restore, snapshot, topic
    where = snapshot()                                    # written privately: the letter comes there and to PhD

    def work():
        try:
            with restore(where), topic(tg, "phd"):        # a new thread: where to send has to be set again here
                job()
        except Exception as e:
            print("[phd]", repr(e)[:300])
            with restore(where), topic(tg, "phd"):
                tg.send_styled(title, icon="🎓", intro=f"That didn't work: {str(e)[:300]}")
        finally:
            _busy.release()
    threading.Thread(target=work, daemon=True).start()


def telegram_command(agent, tg, rest):
    from linda.channels.telegram.telegram import topic
    with topic(tg, "phd"):
        return _command(agent, tg, rest)


def _command(agent, tg, rest):
    from linda.channels.telegram.telegram import esc
    words = rest.split()
    sub = words[0].lower() if words else ""
    if sub in ("find", "search", "scan"):
        m = re.search(r"\b(?:at|from)\s+[aA]?(\d{1,4})\b", rest)
        at = int(m[1]) if m else None
        tg.send_styled("PhD search", icon="🔎", intro="Scanning Jobbnorge. Reading the ads takes a few minutes, "
                                                       "I'll message you with the results.")

        def job():
            r = find(agent, at, progress=lambda s: tg.send_styled("PhD search", icon="🔎", intro=esc(s)))
            lines = [f"Fit {j['fit']} | {esc(short_uni(j['employer']))} | {esc(j['title'][:90])} | "
                     f"{j['deadline'].day} {j['deadline']:%b} ({when(j['deadline'])}) | "
                     f'<a href="{esc(j["link"])}">link</a>' + (f"\n     ⚠️ {esc('; '.join(j['risks']))}" if j["risks"] else "")
                     for j in r["kept"]]
            if r["row"]:
                head = f"Saved {len(r['kept'])} to rows {r['row']} to {r['row'] + len(r['kept']) - 1}, checked"
            elif r["kept"]:
                head = f"Not saved: {r['problem']}"
            else:
                head = "Nothing new with fit 3 or more"
            intro = (f"Scanned {r['scanned']} open PhD positions, {r['new']} new, read {r['read']} ads, "
                     f"kept {len(r['kept'])}.")
            sections = [(head, lines)] if lines else []
            if r["unscored"]:                             # not in the sheet, so the next /norway find tries again
                sections.append((f"Not scored, the AI was busy ({len(r['unscored'])}): run /norway find again later",
                                 [f'• <a href="{esc(j["link"])}">{esc(j["title"][:90])}</a>' for j in r["unscored"]]))
            near = deadlines(agent.cfg)
            if near:
                sections.append(("Nearest deadlines", deadline_lines(near)))
            tg.send_styled("PhD search", sections, icon="🎓", intro=esc(intro))
            if r.get("tsv"):
                tg.send_file(str(r["tsv"]), caption=f"Insert {len(r['kept'])} rows at row {r['paste_at']}, "
                                                    f"then paste this into A{r['paste_at']}.")
        return _background(tg, "PhD search", job)
    if sub == "letter":
        what = rest[len(words[0]):].strip()
        if not what:                                       # "/phd letter" as a reply: the position in that message
            from linda.channels.telegram.telegram import replied_to
            what = target_from_reply(agent.cfg, replied_to()) or ""
        if not what:
            return tg.send_styled("Motivation letter", icon="✍️", intro=esc(HELP))
        tg.send_styled("Motivation letter", icon="✍️", intro="Reading the ad and writing the letter, about a minute.")

        def job():
            r = write_letter(agent, what)
            row = letter_row(agent.cfg, what)
            remember_letter(getattr(agent, "store", None), row)
            tg.send_file(str(r["path"]), caption=letter_caption(r))
            send_letter(tg, r["letter"])
            sections = []
            if r["mismatch"]:
                sections.append(("⚠️ The ad asks for", [f"• {esc(x)}" for x in r["mismatch"]]))
            if r["check"]:
                sections.append(("Check before sending", [f"• {esc(x)}" for x in r["check"]]))
            tg.send_styled("Motivation letter", sections, icon="✍️",
                           intro="Draft only: I never send or submit anything."
                                 + (f"\nOnce you have applied, write <b>applied</b> and I mark row {row} in the sheet."
                                    if row else ""))
        return _background(tg, "Motivation letter", job)
    if sub in ("applied", "apply", "done"):
        row = int(words[1].lstrip("aA")) if len(words) > 1 and words[1].lstrip("aA").isdigit() else \
            last_letter(getattr(agent, "store", None))
        return mark(agent, tg, row)
    n = 5
    if sub in ("deadlines", "deadline", "next") and len(words) > 1 and words[1].isdigit():
        n = max(1, min(30, int(words[1])))
    elif sub and sub not in ("deadlines", "deadline", "next"):
        return tg.send_styled("PhD", icon="🎓", intro=esc(HELP))
    items = deadlines(agent.cfg, n)
    if not items:
        return tg.send_styled("PhD deadlines", icon="🎓", intro="No open deadlines without a status in your sheet.")
    return tg.send_styled("PhD deadlines", [("Next open deadlines", deadline_lines(items))], icon="🎓",
                          footer=esc(HELP) if not sub else "")
