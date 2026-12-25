"""/norway: PhD application assistant.

    /norway                  nearest 5 open deadlines from the sheet (+ how to use)
    /norway deadlines [n]    nearest n deadlines
    /norway find [at A125]   scan Jobbnorge, keep fits >= 3, insert them into the sheet, verify
    /norway letter <row | Jobbnorge link or id | pasted ad text>   motivation letter (.docx) + check list

Facts about the user, scoring rules and writing rules live in <data_dir>/phd/context.md (personal, not in the repo).
Never applies, emails or contacts anyone: it only finds, saves and drafts."""
import contextlib
import calendar
import datetime
import html as htmllib
import os
import pathlib
import re
import threading
import time

import requests

from linda.skills.applications.dates import *  # noqa: F401,F403  (parse_deadline, sheet_date, when, ad_deadline)
from linda.skills.applications.dates import _MON  # noqa: F401
from linda.skills.applications.sources import *  # noqa: F401,F403  (Jobbnorge, NAV, Arbeitsagentur)
from linda.skills.applications.sources import _UA, _clean, _nav_headers  # noqa: F401

_busy = threading.Lock()
_AGENT = {}                                                 # the agent of the last /norway command (for health.record)                                    # one long job (scan or letter) at a time


# ------------------------------------------------------------------ config, context
def settings(cfg):
    p = dict(cfg.get("phd") or {})
    p.setdefault("tab", "Sheet1")
    p.setdefault("insert_above", "GRADUATE PROGRAMMS")
    p.setdefault("min_fit", 3)
    p.setdefault("find_tab", "Norway")                    # /norway find writes new positions here
    p.setdefault("germany_tab", "Germany")                # /germany find writes here
    return p


def tabs(cfg):
    """Sheet number -> tab name: 1 = your main list (Sheet1), 2 = Norway finds, 3 = Germany finds."""
    p = settings(cfg)
    return {1: p["tab"], 2: p["find_tab"], 3: p["germany_tab"]}


# A row is (tab, number). Sheet1 rows are written as before ("117"); the others as "norway 5", "germany 4"
# ("s2-5" and "s3-4" work too).
SHEET_WORD = r"s(?:heets?)?\s?[123]|norway|norge|germany|deutschland"
REF = re.compile(r"(?i)^\s*(?:(" + SHEET_WORD + r")\s*(?:row\s*|[-:#]\s*)?|row\s*|a)?(\d{1,4})\s*$")


def _sheet_no(word):
    w = (word or "").lower()
    return 2 if w.startswith(("norw", "norg")) else 3 if w.startswith(("germ", "deut")) else int(w[-1]) if w else 1


def parse_ref(cfg, text):
    """'117', 'row 117', 'A117' -> (Sheet1, 117); 'norway 5', 'Norway row 5', 's2-5' -> (Norway, 5);
    'germany 4', 's3-4' -> (Germany, 4)."""
    m = REF.match(str(text or ""))
    if not m:
        return None
    return tabs(cfg)[_sheet_no(m[1])], int(m[2])


def _num(cfg, tab):
    return next((n for n, t in tabs(cfg).items() if t == tab), 1)


def ref_label(cfg, ref):
    tab, row = ref
    return f"row {row}" if _num(cfg, tab) == 1 else f"{tab} row {row}"


def ref_arg(cfg, ref):
    """What /letter and /applied take for this row."""
    tab, row = ref
    n = _num(cfg, tab)
    return str(row) if n == 1 else f"{tab.lower()} {row}"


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


# ------------------------------------------------------------------ Google Sheet
def _service(cfg):
    from google.oauth2 import service_account
    from googleapiclient.discovery import build
    f = os.path.expanduser((cfg.get("finance") or {}).get("credentials_file", "~/.config/linda/google-service-account.json"))
    cr = service_account.Credentials.from_service_account_file(f, scopes=["https://www.googleapis.com/auth/spreadsheets"])
    return build("sheets", "v4", credentials=cr, cache_discovery=False).spreadsheets()


APPLIED_YELLOW = {"red": 1, "green": 1, "blue": 0}       # the yellow of the sheet's applied rows
GREEN, RED = {"red": 0, "green": 1, "blue": 0}, {"red": 1, "green": 0, "blue": 0}
# what came back -> (word in the Results column H, row colour), as the sheet already does it
RESULTS = {"interview": ("Interview", GREEN), "rejected": ("Rejected", RED), "offer": ("Offer", GREEN),
           "task": ("Task", GREEN)}
RESULT_WORDS = (("interview", r"interview\w*|intervyu|suhbat\w*|собеседовани\w*"),
                ("rejected", r"reject\w*|rad etil\w*|rad qilin\w*|отказ\w*|declined"),
                ("offer", r"offer\w*|taklif\w*|оффер\w*|accepted"),
                ("task", r"test task|task|topshiriq|тестов\w* задани\w*"))


class InputProblem(RuntimeError):
    """Something about what was typed (a row that does not exist, an ad that cannot be read): the user gets one short
    line about it. Other errors stay in the log."""


class Sheet:
    def __init__(self, cfg, tab=None):
        p = settings(cfg)
        if not p.get("spreadsheet_id"):
            raise RuntimeError("phd.spreadsheet_id is not set in config.yaml")
        self.sid, self.tab, self.anchor = p["spreadsheet_id"], tab or p["tab"], p["insert_above"]
        self.api = _service(cfg)

    def ensure(self):
        """Creates the tab when the spreadsheet does not have it yet (Sheet3 the first time /germany find runs)."""
        meta = self.api.get(spreadsheetId=self.sid, fields="sheets.properties").execute()
        if not any(s["properties"]["title"] == self.tab for s in meta["sheets"]):
            self.api.batchUpdate(spreadsheetId=self.sid, body={"requests": [
                {"addSheet": {"properties": {"title": self.tab}}}]}).execute()
            print(f"[phd] created the tab {self.tab}")
        return self

    def append(self, values, header=None):
        """Writes the rows after the last filled row (a header first if the tab is empty), then reads them back.
        Only empty rows are written. -> (first row written or None, problem)."""
        n = len(self.rows())
        if n == 0 and header:
            self.api.values().update(spreadsheetId=self.sid, range=self._a1("A1:G1"), valueInputOption="RAW",
                                     body={"values": [header]}).execute()
            n = 1
        at, end = n + 1, n + len(values)
        if any(any(c.strip() for c in r) for r in self.rows(at, end)):
            return None, f"rows {at} to {end} are not empty"
        self.api.values().update(spreadsheetId=self.sid, range=self._a1(f"A{at}:G{end}"), valueInputOption="RAW",
                                 body={"values": values}).execute()
        back = self.rows(at, end)
        if [r[:7] for r in back] != [(v + [""] * 7)[:7] for v in values]:
            return None, "the new rows do not read back as written, please check the sheet"
        return at, ""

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


    def mark_result(self, row, result, day=None):
        """Column H (Results) = 'Interview - DD.MM.YYYY' (or Rejected / Offer / Task) and A..H green or red. Only H
        and the background change; read back after. -> (text written, title)."""
        word, colour = RESULTS[result]
        day = day or datetime.date.today()
        r = self.rows(row, row)[0]
        if not r[0].strip():
            raise RuntimeError(f"row {row} of the sheet is empty")
        if not self.rows(1, 1)[0][7].strip():                 # the Norway / Germany sheets start without it
            self.api.values().update(spreadsheetId=self.sid, range=self._a1("H1"), valueInputOption="RAW",
                                     body={"values": [["Results"]]}).execute()
        text = f"{word} - {day:%d.%m.%Y}"
        self.api.values().update(spreadsheetId=self.sid, range=self._a1(f"H{row}"), valueInputOption="RAW",
                                 body={"values": [[text]]}).execute()
        self.api.batchUpdate(spreadsheetId=self.sid, body={"requests": [{"repeatCell": {
            "range": {"sheetId": self.gid(), "startRowIndex": row - 1, "endRowIndex": row,
                      "startColumnIndex": 0, "endColumnIndex": 8},
            "cell": {"userEnteredFormat": {"backgroundColor": colour}},
            "fields": "userEnteredFormat.backgroundColor"}}]}).execute()
        back = self.rows(row, row)[0]
        if back[7] != text or back[:7] != r[:7]:
            raise RuntimeError(f"row {row} does not read back as expected, please check it in the sheet")
        return text, r[0].strip()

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


def result_of(word):
    w = (word or "").lower().strip()
    return next((k for k, pat in RESULT_WORDS if re.fullmatch(pat, w)), None)


_RW = "|".join(p for _, p in RESULT_WORDS)
_REFW = r"(?:(?:s(?:heets?)?\s?[123]|norway|norge|germany|deutschland)\s*(?:row\s*|[-:]\s*)?|row\s*)?[aA]?\d{1,4}"
_DAY = (r"\d{1,2}[./-]\d{1,2}(?:[./-]\d{2,4})?|\d{1,2}(?:st|nd|rd|th)?\s+[a-z]{3,9}\.?(?:\s+\d{4})?|"
        r"[a-z]{3,9}\.?\s+\d{1,2}(?:st|nd|rd|th)?|today|yesterday|bugun|kecha|сегодня|вчера")
RESULT_MSG = re.compile(rf"^\s*(?:(?P<ref1>{_REFW})\s*[-–—:,]?\s*(?P<res1>{_RW})|(?P<res2>{_RW})\s*[-–—:,]?\s*"
                        rf"(?:for\s+|at\s+)?(?P<ref2>{_REFW}))(?:\s*[-–—:,]?\s*(?:on\s+|at\s+)?(?P<day>{_DAY}))?"
                        r"\s*[.!]*\s*$", re.I)


def parse_day(text, today=None):
    """The day the email came: '20.12', '20.12.2026', '18 Dec', 'yesterday', 'kecha' -> date (a day/month without a
    year that would be in the future is last year's). None when it is not a date."""
    today = today or datetime.date.today()
    t = (text or "").strip().lower().rstrip(".")
    if t in ("today", "bugun", "сегодня"):
        return today
    if t in ("yesterday", "kecha", "вчера"):
        return today - datetime.timedelta(days=1)
    m = re.fullmatch(r"(\d{1,2})[./-](\d{1,2})", t)
    if m:
        try:
            d = datetime.date(today.year, int(m[2]), int(m[1]))
        except ValueError:
            return None
        return d if d <= today else d.replace(year=today.year - 1)
    d = parse_deadline(t if re.search(r"\d{4}", t) else f"{t} {today.year}")
    if d and d > today and not re.search(r"\d{4}", t):
        d = d.replace(year=today.year - 1)
    return d


def result_parts(cfg, m):
    """A RESULT_MSG match -> (ref, result, day or None)."""
    return (parse_ref(cfg, m["ref1"] or m["ref2"]), result_of(m["res1"] or m["res2"]),
            parse_day(m["day"]) if m["day"] else None)


def ai_ref(agent, text):
    """Free words for a position ('the AKVA one', 'spain msca', 'bosch phd') -> (tab, row), by the AI, from the
    positions in the sheets (open ones + the newest finds). None when it is not sure. Exact forms ('117',
    'norway 3') never get here: parse_ref reads them without any AI."""
    cfg = agent.cfg
    lines = []
    try:
        for x in deadlines(cfg, n=40):
            lines.append(f"{ref_arg(cfg, (x['tab'], x['row']))} | {x['uni']} | {x['title'][:90]}")
        for n, tab in list(tabs(cfg).items())[1:]:
            rows = _rows_or_empty(cfg, tab)
            for i in range(max(2, len(rows) - 30), len(rows) + 1):
                r = rows[i - 1]
                if r[0].strip():
                    lines.append(f"{ref_arg(cfg, (tab, i))} | {r[1][:30]} | {r[0][:90]}")
    except Exception as e:
        print("[phd] ai_ref rows:", repr(e)[:120])
    if not lines:
        return None
    raw = _llm(agent, "The user means ONE position from this list (row reference | employer | title). Answer with "
                      "ONLY its row reference exactly as written in the list, or NONE if it is not clear.",
               "POSITIONS:\n" + "\n".join(dict.fromkeys(lines)) + f"\n\nTHE USER WROTE: {text}", temp=0)
    ref = parse_ref(cfg, (raw or "").strip().splitlines()[0] if raw else "")
    print(f"[phd] ai_ref {text!r} -> {ref}")
    return ref


def find_row(rows, what):
    """Sheet row (1-based) of a Jobbnorge / EURAXESS id or link, else None."""
    m = re.search(r"(\d{5,7})", what or "")
    if not m:
        return None
    for i, r in enumerate(rows, 1):
        if re.search(r"(?:jobbnorge\.no/\S*?/|euraxess\.ec\.europa\.eu/jobs/)" + m[1] + r"\b", r[4]):
            return i
    return None


def row_for_ad(cfg, text, rows=None):
    """The (tab, row) of the open position a pasted ad is about: most of the row title's words (4+, at least 60%)
    in the ad, plus its deadline date or its university in the ad. One clear match only, else None."""
    low = text.lower()
    have = set(re.findall(r"\w+", low))
    try:
        items = rows if rows is not None else deadlines(cfg, n=300)
    except Exception as e:
        print("[phd] row for ad:", repr(e)[:120])
        return None
    best, score, tie = None, 0.0, False
    for x in items:
        words = {w for w in re.findall(r"\w+", x["title"].lower()) if len(w) > 3}
        if len(words) < 2:
            continue
        s = len(words & have) / len(words)
        d = x.get("date")
        sure = bool(d and (f"{d.day} {d:%B}".lower() in low or f"{d:%d.%m.%Y}" in low or str(d) in low)) or any(
            w in have for w in re.findall(r"\w+", str(x.get("uni") or "").lower()) if len(w) > 3)
        if s >= 0.6 and (sure or s == 1.0):
            if s > score:
                best, score, tie = (x["tab"], x["row"]), s, False
            elif s == score:
                tie = True
    return None if tie else best


def candidate_rows(cfg, text, title="", k=3, rows=None):
    """The open positions this ad / title most likely is, best first: [(tab, row, title)] (title words found)."""
    have = set(re.findall(r"\w+", f"{title} {text}".lower()))
    try:
        items = rows if rows is not None else deadlines(cfg, n=300)
    except Exception as e:
        print("[phd] candidate rows:", repr(e)[:120])
        return []
    scored = []
    for x in items:
        words = {w for w in re.findall(r"\w+", x["title"].lower()) if len(w) > 3}
        if len(words) >= 2:
            s = len(words & have) / len(words)
            if s >= 0.4:
                scored.append((s, x))
    scored.sort(key=lambda t: -t[0])
    return [(x["tab"], x["row"], x["title"]) for _, x in scored[:k]]


def letter_row(cfg, what):
    """The (tab, row) a '/norway letter …' argument is about, or None (pasted ad text, or not in the sheet)."""
    w = what.strip()
    ref = parse_ref(cfg, w)
    if ref:
        return ref
    if len(w) > 400:                                      # a pasted ad: the open row whose title it matches
        return row_for_ad(cfg, w)
    if len(w) <= 400 and re.search(r"\d{5,7}|[0-9a-f-]{36}", w):
        try:
            for tab in tabs(cfg).values():
                row = find_row(Sheet(cfg, tab).rows(), w)
                if row:
                    return tab, row
        except Exception as e:
            print("[phd] row lookup:", repr(e)[:120])
    return None


# "I applied", "applied 113", "applied to row 113", "topshirdim", "подал": short messages only
APPLIED = re.compile(r"^\s*(?:i\s+(?:have\s+|just\s+|already\s+)?)?(?:applied|submitted|topshirdim|подала?)"
                     r"(?:\s+(?:to|for|it|this|row|the\s+row|one))*\s*"
                     r"((?:(?:s(?:heets?)?\s?[123]|norway|norge|germany|deutschland)\s*(?:row\s*|[-:]\s*)?)?[aA]?"
                     r"\d{1,4})?\s*[.!]*\s*$", re.I)
# the row first: "norway 2 - applied", "sheet2 2 applied", "row 117: submitted"
APPLIED_AFTER = re.compile(r"^\s*((?:(?:s(?:heets?)?\s?[123]|norway|norge|germany|deutschland)\s*(?:row\s*|[-:]\s*)?|"
                           r"row\s*)?[aA]?\d{1,4})\s*[-–—:,]?\s*(?:i\s+)?(?:applied|submitted|topshirdim|подала?)"
                           r"\s*[.!]*\s*$", re.I)
LAST_LETTER_DAYS = 14


def remember_letter(store, ref):
    if store is not None and ref:
        store.set("phd:last_letter", f"{ref[0]}|{ref[1]} {datetime.date.today()}")


def last_letter(store, today=None, cfg=None):
    """(tab, row) of the last letter written (within LAST_LETTER_DAYS), or None."""
    v = (store.get("phd:last_letter") if store is not None else None) or ""
    try:
        what, d = v.rsplit(" ", 1)
        if ((today or datetime.date.today()) - datetime.date.fromisoformat(d)).days > LAST_LETTER_DAYS:
            return None
        tab, _, row = what.rpartition("|")                # older values were just the row of the main tab
        return (tab or settings(cfg or {})["tab"]), int(row)
    except ValueError:
        return None


def mark(agent, tg, ref):
    from linda.channels.telegram.telegram import Html, esc
    if ref is None:
        return tg.send_styled("Applied", icon="🎓", intro="Which row? Write: applied 113 (or applied s2-5 for Sheet2)")
    label = ref_label(agent.cfg, ref)
    try:
        status, title, old = Sheet(agent.cfg, ref[0]).mark_applied(ref[1])
    except Exception as e:
        return tg.send_styled("Applied", icon="⚠️", intro=esc(str(e)))
    if status == "already":
        return tg.send_styled("Applied", icon="🎓", intro=f"{label.capitalize()} ({esc(title[:90])}) is already marked: "
                              f"{esc(old)}.")
    return tg.send_styled("Applied", icon="✅", intro=Html(f"{label.capitalize()}: {esc(title[:120])}\nMarked "
                          f"<b>{esc(status)}</b>, row coloured yellow in the sheet. Good luck!"))


def week_stats(cfg, start, end, sheets=None):
    """Applications in [start, end] and in total, from the Status (F) and Results (H) columns of every sheet.
    -> {"applied": [...titles this week], "interview": [...], "rejected": [...], "offer": [...], "total": {...}}"""
    sheets = sheets if sheets is not None else [_rows_or_empty(cfg, t) for t in tabs(cfg).values()]
    out = {"applied": [], "interview": [], "rejected": [], "offer": [],
           "total": {"applied": 0, "interview": 0, "rejected": 0, "offer": 0}}
    dated = lambda c: parse_deadline((re.search(r"\d{1,2}\.\d{1,2}\.\d{4}", c) or [""])[0])
    for rows in sheets:
        for r in rows[1:]:
            title = r[0].strip()
            if not title:
                continue
            if r[5].strip().lower().startswith("applied"):
                out["total"]["applied"] += 1
                d = dated(r[5])
                if d and start <= d <= end:
                    out["applied"].append(title)
            res = result_of(r[7].split("-")[0].strip()) if r[7].strip() else None
            if res in out["total"]:
                out["total"][res] += 1
                d = dated(r[7])
                if d and start <= d <= end:
                    out[res].append(title)
    return out


def interview_task(agent, title, employer="", on=None):
    """A task to prepare for an interview: due the day before it when the date is known. -> the task title."""
    import datetime as _dt
    from linda.tools.tasks import _task_add
    name = f"Prepare for the interview: {_short(title, 70)}" + (f" ({_short(employer, 30)})" if employer else "")
    due = ""
    if on:
        try:
            due = str(max(_dt.date.fromisoformat(str(on)) - _dt.timedelta(days=1), _dt.date.today()))
        except ValueError:
            due = ""
    try:
        _task_add(agent, {"title": name, "due": due}, "")
    except Exception as e:
        print("[phd] interview task:", repr(e)[:120])
    return name


def mark_result(agent, tg, ref, result, day=None):
    from linda.channels.telegram.telegram import Html, esc
    label = ref_label(agent.cfg, ref)
    try:
        text, title = Sheet(agent.cfg, ref[0]).mark_result(ref[1], result, day)
    except Exception as e:
        return tg.send_styled("Result", icon="⚠️", intro=esc(str(e)))
    if result == "interview":                              # a prep task now, the prep sheet in a few minutes
        try:
            row = Sheet(agent.cfg, ref[0]).rows(ref[1], ref[1])[0]
            interview_task(agent, row[0], row[1])
        except Exception as e:
            print("[phd] interview task:", repr(e)[:150])
        try:
            send_prep(agent, tg, ref)
        except Exception as e:
            print("[phd] prep:", repr(e)[:150])
    icon = {"interview": "🎉", "offer": "🏆", "task": "📝", "rejected": "📭"}[result]
    tail = {"interview": "Good luck! Your prep sheet (.docx) follows in a few minutes.", "offer": "Congratulations!", "task": "You can do it.",
            "rejected": "On to the next one."}[result]
    return tg.send_styled("Result", icon=icon, intro=Html(f"{label.capitalize()}: {esc(title[:120])}\nMarked "
                                                           f"<b>{esc(text)}</b> in the sheet. {esc(tail)}"))


def telegram_text(agent, tg, text):
    """Plain 'I applied' after a letter: mark that row; 'norway 3 interview': write the result. -> True if handled."""
    r = RESULT_MSG.match(text or "")
    if r:
        ref, result, day = result_parts(agent.cfg, r)
        if ref and result:
            print(f"[phd] {result} -> {ref} ({day or 'today'})")
            from linda.channels.telegram.telegram import topic
            with topic(tg, "phd"):
                mark_result(agent, tg, ref, result, day)
            return True
    m = APPLIED.match(text or "") or APPLIED_AFTER.match(text or "")
    if not m:
        return False
    row = parse_ref(agent.cfg, m[1]) if m[1] else last_letter(getattr(agent, "store", None), cfg=agent.cfg)
    if row is None:
        return False                                      # no letter to refer to: an ordinary message
    print(f"[phd] applied -> {row}")
    from linda.channels.telegram.telegram import topic
    with topic(tg, "phd"):
        mark(agent, tg, row)
    return True


BA_LINK = r"arbeitsagentur\.de/jobsuche/jobdetail/([\w-]+)"
NAV_LINK = r"arbeidsplassen\.nav\.no/stillinger/stilling/([0-9a-f-]{36})"


def known_ids(rows):
    """Jobbnorge / EURAXESS ids and normalised titles already in the sheet (every row, Expired ones too)."""
    ids, titles = set(), set()
    for r in rows:
        for c in r:
            for m in re.finditer(r"(jobbnorge\.no/\S*?/(\d{5,7}))|(euraxess\.ec\.europa\.eu/jobs/(\d+))", c):
                ids.add(("jn", m[2]) if m[2] else ("eu", m[4]))
            for m in re.finditer(NAV_LINK, c):
                ids.add(("nav", m[1]))
            for m in re.finditer(BA_LINK, c):
                ids.add(("ba", m[1]))
        if r[0].strip():
            titles.add(_norm(r[0]))
    return ids, titles


def _norm(s):
    return re.sub(r"[^a-z0-9]+", " ", str(s).lower()).strip()


# ------------------------------------------------------------------ AI steps
def _llm(agent, system, user, temp=0.1):
    from linda.channels.telegram.common import llm_text
    return llm_text(agent, system, user, temp=temp, task="scoring")


class Busy(RuntimeError):
    """Every free model is resting (rate limits): not his input, not a bug. The job is tried again later."""


def strong_models(agent):
    """The models good enough for a letter, in order: phd.letter_provider (comma-separated name patterns, default
    'gemini-[0-9]*'), then any OpenRouter model. 'lite' models only when a pattern names them."""
    import fnmatch
    provs = [p for p in (getattr(agent, "providers", None) or []) if p.enabled]
    pats = [x.strip() for x in str(settings(agent.cfg).get("letter_provider") or "gemini-[0-9]*").split(",")
            if x.strip()] + ["openrouter-*"]
    out = []
    for pat in pats:
        for p in provs:
            if p not in out and fnmatch.fnmatch(p.name, pat) and ("lite" not in p.name or "lite" in pat):
                out.append(p)
    return out or provs[:1]


def _strong(agent, system, user, temp=0.3, patience=240):
    """Letters need a strong model. A key that is rate-limited or failing hands over to the next strong key at once
    (gemini-1 -> 2 -> ... -> OpenRouter); it waits only when every one rests, up to `patience` s, then a weaker model
    writes it. -> (text, name of the model that wrote it)."""
    cands = strong_models(agent)
    end = time.time() + patience
    while cands and time.time() < end:
        ready = [p for p in cands if p.ready()]
        if not ready:
            wake = min(p.cool_until for p in cands)
            if wake >= end:                                # all rest past the patience: waiting won't help
                break
            time.sleep(min(max(wake - time.time(), 1), 30))
            continue
        for p in ready:
            try:
                r = p.chat([{"role": "system", "content": system}, {"role": "user", "content": user}], None,
                           effort="medium", temp=temp, timeout=120, max_tokens=8000)
                txt = (getattr(r, "content", "") or "").strip()
                if txt:
                    return txt, p.name
                p.cool_until = time.time() + 20           # an empty answer: the next key
            except Exception as e:
                p.cool(e)
                print(f"[phd] {p.name}: {repr(e)[:120]} -> next model")
                from linda import llm_gateway
                if llm_gateway._model_wide(e):            # the model itself is overloaded: its other keys too
                    llm_gateway._rest_siblings(agent, p)
                    break                                  # re-read who is ready
    print(f"[phd] every strong model is resting ({', '.join(p.name for p in cands)}): a weaker one writes")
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
        lines = "\n".join(f"{i}. [{j.get('kind', 'PhD')}] {j['title']} | {j['employer']} | {j['department']}"
                          for i, j in enumerate(batch))
        obj = _json(_llm(agent, "You pre-screen PhD positions and jobs for one applicant, from the title only.\n" + rules +
                         '\nReturn ONLY JSON {"keep": [numbers]}: every position that could score 3 or more once the '
                         "ad is read: machine learning, AI, LLMs, data science, NLP, vision, MLOps, imaging or signal "
                         "processing must be part of the work. Drop pure physics, chemistry, mechanics, combustion, "
                         "fluid flow, materials, the skip fields, sales, management and non-technical jobs. When the "
                         "title names an ML-type method or role, keep it.", lines))
        nums = obj.get("keep")
        if not isinstance(nums, list):
            keep += batch                                 # the model failed: read them all rather than lose one
            continue
        keep += [batch[i] for i in nums if isinstance(i, int) and 0 <= i < len(batch)]
    return keep


def score(agent, job, text):
    obj = _json(_llm(agent, "You score one position (a PhD position or a job) for one applicant after reading the full "
                     "ad.\n" + context(agent.cfg, "2", "3") +
                     '\nReturn ONLY JSON {"fit": 0-5, "reason": "at most 8 words, what matches", "risks": ["a '
                     'required degree, grade, language, years of experience or skill he does not have, in a few '
                     'words"], "kind": "PhD" or "Job" or "other"}. fit 0 = skip; kind other (postdoc, internship, '
                     "student job, thesis, professorship, not a real position) = skip. risks only from the ad's "
                     "required criteria.",
                     f"{job['title']}\n{job['employer']}, {job['department']}\n\n{text[:5000]}"))
    try:
        fit = int(obj["fit"])
    except (KeyError, TypeError, ValueError):
        return None                                       # no answer (AI busy): unscored, never "skip"
    if str(obj.get("kind", "")).lower() == "other" or obj.get("phd") is False and not obj.get("kind"):
        fit = 0
    if str(obj.get("kind", "")).lower() in ("phd", "job"):
        job["kind"] = "PhD" if str(obj["kind"]).lower() == "phd" else "Job"
    risks = [str(x).strip() for x in (obj.get("risks") or []) if str(x).strip()][:3]
    return fit, str(obj.get("reason") or "").strip()[:80], risks


# ------------------------------------------------------------------ Job A: find and save
MAX_READ = 40                                             # ads read and scored per run (free AI limits)
REGIONS = {"norway": {"country": "Norway", "tab": 2, "sources": "Jobbnorge and NAV"},
           "germany": {"country": "Germany", "tab": 3, "sources": "the Bundesagentur für Arbeit"}}


def region_positions(agent, region, today):
    """Every open position of the region, PhDs and jobs. -> (jobs, how many from each source)."""
    if region == "germany":
        jobs = ba_positions(today)
        return jobs, {"Bundesagentur": len(jobs)}
    jobs = [{**j, "kind": "PhD"} for j in open_positions(today)]
    counts = {"Jobbnorge PhD": len(jobs)}
    try:
        more = jobbnorge_jobs(today)
    except Exception as e:
        print("[phd] Jobbnorge jobs failed:", repr(e)[:150])
        more = []
    jobs += more
    counts["Jobbnorge jobs"] = len(more)
    try:
        nav = nav_positions(getattr(agent, "store", None), today)
    except Exception as e:
        print("[phd] NAV scan failed:", repr(e)[:150])
        nav = []
    have = {_norm(x["title"]) for x in jobs}
    nav = [j for j in nav if _norm(j["title"]) not in have]
    counts["NAV"] = len(nav)
    return jobs + nav, counts


def find(agent, at=None, progress=print, region="norway"):
    cfg, today = agent.cfg, datetime.date.today()
    reg = REGIONS[region]
    sheet = Sheet(cfg)
    rows = sheet.rows()
    target = sheet if at else Sheet(cfg, tabs(cfg)[reg["tab"]]).ensure()   # "find at A125": the main tab, as before
    others = [r for n, t in tabs(cfg).items() if n != 1 for r in _rows_or_empty(cfg, t)]
    ids, titles = known_ids(rows + others)
    jobs, counts = region_positions(agent, region, today)
    key = lambda j: (("nav", j["id"][4:]) if j["id"].startswith("nav:") else ("ba", j["id"][3:])
                     if j["id"].startswith("ba:") else ("jn", j["id"]))
    new = [j for j in jobs if key(j) not in ids and _norm(j["title"]) not in titles]
    where = ", ".join(f"{n} {k}" for k, n in counts.items())
    progress(f"{len(jobs)} open positions in {reg['country']} ({where}), {len(new)} not in your sheets yet. "
             "Reading the likely fits…")
    cand = screen_titles(agent, new)
    later = max(0, len(cand) - MAX_READ)                  # not read this time: still new, so the next run reads them
    cand = sorted(cand, key=lambda j: (j["deadline"] or datetime.date.max))[:MAX_READ]
    kept, unscored = [], []
    for j in cand:
        try:
            text, ref = ad_text(j)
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
        print(f"[phd] fit {fit} ({j.get('kind')}): {j['title'][:70]}")
        if fit >= settings(cfg)["min_fit"]:
            kept.append({**j, "fit": fit, "reason": reason, "risks": risks, "ref": ref})
    kept.sort(key=lambda j: (j["deadline"] or datetime.date.max))
    result = {"scanned": len(jobs), "new": len(new), "read": len(cand), "kept": kept, "row": None, "problem": "",
              "tsv": None, "unscored": unscored, "later": later, "counts": counts, "country": reg["country"]}
    if not kept:
        return result
    values = []
    for j in kept:
        info = f"{j.get('kind', 'PhD')} · Fit {j['fit']}" + (f" - {j['reason']}" if j["reason"] else "")
        if j["deadline"]:
            days = (j["deadline"] - today).days
            if days <= 7:
                info += f". Deadline in {days} days"
        else:
            info += ". No deadline stated"
        if j.get("place"):
            info += f". {j['place']}"
        if j["risks"]:
            info += ". ⚠️ " + "; ".join(j["risks"])
        values.append([j["title"], short_uni(j["employer"]), reg["country"],
                       sheet_date(j["deadline"]) if j["deadline"] else "", j["link"], "", info])
    start = at
    try:
        if at:
            ok, problem = sheet.insert(start, values)
            result.update(row=start if ok else None, problem=problem)
        else:
            start, problem = target.append(values, header=rows[0][:7] if rows else None)
            result.update(row=start, problem=problem, tab=target.tab)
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
def _rows_or_empty(cfg, tab):
    try:
        return Sheet(cfg, tab).rows()
    except Exception as e:                                # a tab that does not exist yet
        print(f"[phd] {tab}:", repr(e)[:100])
        return []


def deadlines(cfg, n=5, today=None, rows=None, rows2=None, rows3=None):
    """Open positions (no status, deadline not past) from all three sheets, soonest first."""
    today = today or datetime.date.today()
    t = tabs(cfg)
    if rows is None:
        rows, rows2, rows3 = Sheet(cfg).rows(), _rows_or_empty(cfg, t[2]), _rows_or_empty(cfg, t[3])
    out = []
    for tab, rs in ((t[1], rows), (t[2], rows2 or []), (t[3], rows3 or [])):
        _open_rows(rs, tab, today, out)
    out.sort(key=lambda x: (x["date"], _num(cfg, x["tab"]), x["row"]))
    if len(out) > n:
        last = out[n - 1]["date"]
        out = [x for x in out if x["date"] <= last]       # a tie on the last date comes along
    for x in out:
        x["label"] = ref_label(cfg, (x["tab"], x["row"]))
    return out


def _open_rows(rows, tab, today, out):
    for i, r in enumerate(rows[1:], 2):
        if r[5].strip():                                  # applied, rejected, expired...: not a to-do
            continue
        d = parse_deadline(r[3])
        if not d or d < today:
            continue
        fit = re.search(r"\bfit\s*(\d)", r[6], re.I)
        warn = r[6].split("⚠️", 1)[1].strip() if "⚠️" in r[6] else ""
        out.append({"row": i, "tab": tab, "date": d, "title": r[0].strip(), "uni": r[1].strip() or r[2].strip(),
                    "fit": fit[1] if fit else "", "link": r[4].strip(), "warn": warn})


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
        line = f"{k}. " + " | ".join(parts) + f" <i>({x.get('label') or 'row ' + str(x['row'])})</i>"
        if x["warn"]:
            line += f"\n     ⚠️ {esc(x['warn'][:160])}"
        lines.append(line)
    return lines


# ------------------------------------------------------------------ Telegram
HELP = ("🔎 /norway find: new PhD positions and ML/AI jobs in Norway (Jobbnorge + NAV) → the Norway sheet\n"
        "🔎 /germany find: new PhD positions and ML/AI jobs in Germany (Arbeitsagentur) → the Germany sheet\n"
        "📅 /deadlines: the nearest open deadlines in all sheets (/deadlines 10 for more)\n"
        "✍️ /letter norway 2: a letter for row 2 of the Norway sheet (/letter germany 4, or /letter 117 for Sheet1), "
        "a link, or a pasted ad. Or reply /letter to any message about a position\n"
        "✅ /applied norway 2: mark a row as applied (or just write \"applied\" after a letter)\n"
        "🎉 /result norway 2 interview 20.12: what came back (interview, rejected, offer, task) and the day the email "
        "came (today when left out), or just \"norway 2 interview 20.12\". An interview also brings a prep sheet\n"
        "🎯 /prep norway 2: an interview prep sheet (pitch, likely questions with your answers, topics, your questions)\n"
        "📧 /letter for an ad that wants applications by email also brings the email (letter + the documents the ad "
        "asks for) with ✅ Approve & send / 📝 Draft / ❌ Decline. Approve sends it from your Gmail and marks the row "
        "applied. /email norway 2 does it for any row. Send your CV, diplomas, transcripts as files first (/docs)")


def _short(text, n=90):
    text = re.sub(r"\s+", " ", text or "").strip()
    return text if len(text) <= n else text[:n].rsplit(" ", 1)[0].rstrip(",;:-") + "…"


def fit_note(info):
    """'Job · Fit 3 - ML platform. Deadline in 1 days. ⚠️ no Go' -> 'Fit 3: ML platform' (risks stay in the sheet)."""
    m = re.search(r"\bFit\s*(\d)\s*(?:-\s*([^.⚠]+))?", info or "")
    if not m:
        return ""
    return f"Fit {m[1]}" + (f": {m[2].strip()}" if m[2] and m[2].strip() else "")


def letter_caption(r, today=None):
    """Caption under the .docx (plain text, Telegram links the URL): what, where, fit, deadline, where to apply."""
    what = "Cover letter" if r.get("kind") == "Job" else "Motivation letter"
    lines = [f"✍️ {what} · {r['words']} words", f"💼 {_short(r['title'])}"] + ([r["sheet"]] if r.get("sheet") else [])
    if r.get("uni"):
        lines.append(f"🏢 {r['uni']}")
    note = fit_note(r.get("info"))
    if note:
        lines.append(f"⭐ {note}")
    d = r.get("deadline")
    lines.append(f"📅 Deadline: {d.day} {d:%b %Y} ({when(d, today)})" if d else "📅 Deadline: not stated, check the ad")
    if r.get("link"):
        lines.append(f"🔗 Apply: {r['link']}")
    return "\n".join(lines)[:1024]


def send_letter(tg, letter):
    """The letter as text in the chat too (after the .docx), so it can be read and copied on the phone."""
    from linda.channels.telegram.telegram import esc
    tg.send_html(esc(letter.strip()), plain=letter.strip())


STARTED = {"Motivation letter": "Writing your letter and building the package (about 2 minutes). I'll send the "
                                 "letter, the PDF and the email card here.",
           "Interview prep": "Preparing your interview sheet (about a minute). I'll send it here.",
           "Short text": "Writing it (under a minute). I'll send it here."}


RETRY_S = 600


def _with(where, fn):
    from linda.channels.telegram.telegram import restore
    with restore(where):
        return fn()


def _background(tg, title, job, retry=True):
    """A long job in its own thread. He always hears about it: when it starts, when another job is still running,
    and when it fails."""
    if not _busy.acquire(blocking=False):
        print(f"[phd] {title}: still busy with the last job, not started")
        tg.send_styled(title, icon="⏳", intro="I'm still finishing the previous job. Send it again in a minute.")
        return None

    from linda.channels.telegram.telegram import restore, snapshot, topic
    where = snapshot()                                    # written privately: the letter comes there and to PhD
    try:                                                  # a failed notice never leaves the job lock held
        tg.send_styled(title, icon="⏳", intro=STARTED.get(title, "Working on it… I'll send it here when it's ready."))
    except Exception as e:
        from linda.util import redact
        print("[phd] start notice:", redact(repr(e))[:150])

    def work():
        try:
            with restore(where), topic(tg, "phd"):        # a new thread: where to send has to be set again here
                job()
        except Exception as e:
            from linda.util import redact
            print("[phd]", redact(repr(e))[:300])
            if isinstance(e, InputProblem):               # about what was typed: one short line, private
                from linda.channels.telegram.telegram import only
                with restore(where), only("private"):
                    tg.send_styled(title, icon="✍️", intro=str(e))
                return
            print(f"[phd] {title} failed:", redact(repr(e))[:300])
            if isinstance(e, Busy) and retry:             # rate limits pass: one more try by itself, later
                try:
                    with restore(where):
                        tg.send_styled(title, icon="⏳", intro=f"All the free AI models are busy right now. I'll try "
                                                             f"again by myself in {RETRY_S // 60} minutes.")
                except Exception:
                    pass
                t = threading.Timer(RETRY_S, lambda: _with(where, lambda: _background(tg, title, job, retry=False)))
                t.daemon = True
                t.start()
                return
            try:
                with restore(where):
                    tg.send_styled(title, icon="⚠️", intro=(
                        "The free AI models are still busy after a second try. Send it again later." if
                        isinstance(e, Busy) else f"Something went wrong ({type(e).__name__}). Try again in a few "
                                                 "minutes."))     # never the error text
            except Exception:
                pass
            from linda import health
            health.record(getattr(tg, "agent", None) or _AGENT.get("a"), title, e)
        finally:
            _busy.release()
    threading.Thread(target=work, daemon=True).start()


COMMANDS = {"letter": "letter", "applied": "applied", "deadlines": "deadlines", "result": "result", "prep": "prep",
            "email": "email"}   # /letter 117 = /norway letter 117


def telegram_command(agent, tg, rest, cmd="norway"):
    """/norway, /germany, /letter, /applied, /deadlines (and /phd, the old name)."""
    _AGENT["a"] = agent
    from linda.channels.telegram.telegram import topic
    if cmd in COMMANDS:
        rest = f"{COMMANDS[cmd]} {rest}".strip()
    from linda.channels.telegram.telegram import only
    sub = (rest.split() or [""])[0].lower()
    group = sub in ("find", "search", "scan", "letter", "applied", "apply", "done", "result", "prep", "email")
    with topic(tg, "phd"), (contextlib.nullcontext() if group else only("private")):   # lists and help: private
        return _command(agent, tg, rest, "germany" if cmd == "germany" else "norway")


def _when_line(d):
    return f"{d.day} {d:%b} ({when(d)})" if d else "no deadline stated"


def start_letter(agent, tg, what, check=True):
    """The letter job: first the ad's hard requirements against his facts (a gap: he decides, nothing written yet),
    then the letter (.docx), the package (one PDF) and the email card, each saying which sheet row it is."""
    print("[phd] writing a letter for", what[:80])

    def job():
        row = letter_row(agent.cfg, _ai_what(agent, what))
        label = sheet_line(agent.cfg, row)
        if check:
            gaps = requirement_gaps(agent, what)
            if gaps:
                return ask_gaps(agent, tg, what, gaps, label)
        r = write_letter(agent, what)
        r["sheet"] = label
        remember_letter(getattr(agent, "store", None), row)
        tg.send_file(str(r["path"]), caption=letter_caption(r))   # only the .docx: the checks go to the log
        print("[phd] letter checks:", "; ".join(r["mismatch"] + r["check"])[:1500])
        from linda.skills import inbox
        try:                                          # the package (one PDF + checklist), and the email card
            offer_email(agent, tg, what, r["path"], row, letter_text=r.get("letter"), email=inbox.configured())
        except Exception as e:
            print("[phd] package / email offer:", repr(e)[:150])
    return _background(tg, "Motivation letter", job)


def sheet_line(cfg, row):
    """'📋 Sheet: row 115' / '📋 Sheet: Norway row 3' / '📋 Not in the sheet yet'."""
    return f"📋 Sheet: {ref_label(cfg, row)}" if row else "📋 Not in the sheet yet"


def ask_gaps(agent, tg, what, gaps, label):
    """The ad requires what his facts do not show: Write anyway / Skip (the letter waits for the tap)."""
    import hashlib
    from linda.channels.telegram.telegram import esc
    lid = hashlib.sha1(f"{what}{time.time()}".encode()).hexdigest()[:10]
    agent.store.set(f"letter:wait:{lid}", what)
    print(f"[phd] letter waits: the ad requires {gaps}")
    tg.send_buttons("⚠️ <b>Before I write it</b> · " + esc(label.replace("📋 ", "")) + "\nThe ad requires what your "
                    "facts don't show:\n" + "\n".join(f"• {esc(g)}" for g in gaps) + "\n\nWrite the letter anyway?",
                    [[("✍️ Write anyway", f"lw:y:{lid}"), ("⏭ Skip", f"lw:n:{lid}")]], here=True)


def letter_button(agent, tg, data, chat_id, message_id):
    """lw:y:<id> writes the letter (no second check); lw:n:<id> skips it."""
    try:
        _, pick, lid = data.split(":", 2)
    except ValueError:
        return ""
    what = agent.store.get(f"letter:wait:{lid}") if getattr(agent, "store", None) else None
    if not what:
        tg.edit_message(chat_id, message_id, "Already answered.")
        return "Done before"
    agent.store.set(f"letter:wait:{lid}", "")
    if pick != "y":
        tg.edit_message(chat_id, message_id, "⏭ Skipped: no letter for this one.")
        return "Skipped"
    tg.edit_message(chat_id, message_id, "✍️ Writing it anyway…")
    start_letter(agent, tg, what, check=False)
    return "Writing"


def _command(agent, tg, rest, region="norway"):
    from linda.channels.telegram.telegram import esc
    words = rest.split()
    sub = words[0].lower() if words else ""
    if sub in ("find", "search", "scan"):
        m = re.search(r"\b(?:at|from)\s+[aA]?(\d{1,4})\b", rest)
        at = int(m[1]) if m else None
        reg = REGIONS[region]
        title = f"{reg['country']}: search"

        def say(text):                                    # working messages: the log only, no chat message
            print(f"[phd] {title}: {text}")
        say(f"Scanning {reg['sources']} for PhD positions and ML/AI jobs. Reading the ads takes a few minutes, "
            "the results go to the PhD & Jobs topic.")

        def job():
            r = find(agent, at, progress=say, region=region)
            lines = [f"⭐ {j['fit']} · {j.get('kind', 'PhD')} · {esc(short_uni(j['employer']))}\n"
                     f"     {esc(_short(j['title'], 80))}\n"
                     f"     📅 {_when_line(j['deadline'])} · <a href=\"{esc(j['link'])}\">link</a>"
                     for j in r["kept"]]                  # the risks are in the sheet, not here
            if r["row"]:
                head = (f"Saved {len(r['kept'])} to the {r.get('tab') or ''} sheet, rows {r['row']} to "
                        f"{r['row'] + len(r['kept']) - 1}")
            elif r["kept"]:
                head = f"Not saved: {r['problem']}"
            else:
                head = "Nothing new with fit 3 or more"
            intro = (f"Scanned {r['scanned']} open positions in {r['country']}, {r['new']} new, read {r['read']} ads, "
                     f"kept {len(r['kept'])}." + (f" {r['later']} more to read: run it again later." if r.get("later")
                                                   else ""))
            sections = [(head, lines)] if lines else []
            if r["unscored"]:                             # not in the sheet, so the next /norway find tries again
                sections.append((f"Not scored, the AI was busy ({len(r['unscored'])}): run /{region} find again later",
                                 [f'• <a href="{esc(j["link"])}">{esc(j["title"][:90])}</a>' for j in r["unscored"]]))
            near = deadlines(agent.cfg)
            if near:
                sections.append(("Nearest deadlines", deadline_lines(near)))
            tg.send_styled(title, sections, icon="🎓", intro=esc(intro))   # the private chat and PhD & Jobs
            if r.get("tsv"):
                tg.send_file(str(r["tsv"]), caption=f"Insert {len(r['kept'])} rows at row {r['paste_at']}, "
                                                    f"then paste this into A{r['paste_at']}.")
        return _background(tg, title, job)
    if sub == "letter":
        what = rest[len(words[0]):].strip()
        if not what:                                       # "/phd letter" as a reply: the position in that message
            from linda.channels.telegram.telegram import replied_to
            what = target_from_reply(agent.cfg, replied_to()) or ""
        if not what:
            return tg.send_styled("Motivation letter", icon="✍️", intro=esc(HELP))
        return start_letter(agent, tg, what)
    if sub == "email":                                    # /email norway 3: an application email as a Gmail draft
        what = rest[len(words[0]):].strip()
        if not what:
            from linda.channels.telegram.telegram import replied_to
            what = target_from_reply(agent.cfg, replied_to()) or ""
        if not what:
            return tg.send_styled("Application email", icon="📧", intro="Write it like: /email norway 3")
        return send_email_draft(agent, tg, what)
    if sub == "prep":                                     # /prep norway 3: an interview prep sheet
        what = rest[len(words[0]):].strip()
        if not what:
            from linda.channels.telegram.telegram import replied_to
            what = target_from_reply(agent.cfg, replied_to()) or ""
        if not what:
            return tg.send_styled("Interview prep", icon="🎯", intro="Write it like: /prep norway 3")
        return send_prep(agent, tg, what)
    if sub == "result":                                   # /result norway 3 interview
        arg = " ".join(words[1:])
        m = RESULT_MSG.match(arg)
        ref, result, day = result_parts(agent.cfg, m) if m else (None, None, None)
        if not m:                                         # "/result bosch phd interview": the AI finds the row
            w = re.search(r"\b(" + _RW + r")\b", arg, re.I)
            if w:
                result = result_of(w[1])
                ref = ai_ref(agent, (arg[:w.start()] + arg[w.end():]).strip())
        if not (ref and result):
            return tg.send_styled("Result", icon="🎓", intro="Write it like: /result norway 3 interview 20.12 (or "
                                                            "rejected, offer, task; the date of the email, today "
                                                            "when left out)")
        return mark_result(agent, tg, ref, result, day)
    if sub in ("applied", "apply", "done"):
        arg = " ".join(words[1:])
        row = (parse_ref(agent.cfg, arg) or ai_ref(agent, arg)) if arg else \
            last_letter(getattr(agent, "store", None), cfg=agent.cfg)
        return mark(agent, tg, row)
    n = 5
    if sub in ("deadlines", "deadline", "next") and len(words) > 1 and words[1].isdigit():
        n = max(1, min(30, int(words[1])))
    elif sub and sub not in ("deadlines", "deadline", "next"):
        return tg.send_styled("Applications", [("Commands", [esc(x) for x in HELP.splitlines()])], icon="🎓")
    items = deadlines(agent.cfg, n)
    sections = [("Next open deadlines", deadline_lines(items))] if items else []
    if not sub:                                           # /norway or /germany alone: deadlines and the commands
        sections.append(("Commands", [esc(x) for x in HELP.splitlines()]))
    return tg.send_styled("Applications", sections, icon="🎓",
                          intro="" if items else "No open deadlines without a status in your sheets.")


# the writing part lives in applications/letters.py (imported last: it uses this module's names at call time)
from linda.skills.applications.letters import *  # noqa: E402,F401,F403
from linda.skills.applications.letters import _ai_what, _bullets, _docx, _sections  # noqa: E402,F401
