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


def letter_row(cfg, what):
    """The (tab, row) a '/norway letter …' argument is about, or None (pasted ad text, or not in the sheet)."""
    w = what.strip()
    ref = parse_ref(cfg, w)
    if ref:
        return ref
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


PHD_LENGTH = ("Length: 700 to 800 words. Opening about 80 words, the research paragraph about 110 words, the "
              "current-work paragraph about 90 words, each numbered item 60 to 80 words in three or four sentences (what "
              "the ad asks for, in its words; what he did, with names and numbers; why that is directly relevant to this "
              "project), closing about 60 words.")
JOB_LENGTH = ("Length: 350 to 450 words. It is a job, not a PhD: follow section 7b, no research-plan language. Opening "
              "about 60 words, one paragraph on his most relevant work about 100 words, three numbered items 50 to 70 "
              "words each (what the role asks for, in its words; what he did, with names and numbers; why it matters "
              "for this team), closing about 40 words.")
LETTER_KINDS = {"PhD": ("PhD motivation letter", "7", PHD_LENGTH, (650, 800)),
                "Job": ("job cover letter", "7b", JOB_LENGTH, (330, 480))}


LETTER_SYS = (
    "You write one {what} for Muslimbek. Facts, structure and writing rules:\n\n{ctx}\n\n"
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
    m = {(f"{w.strip().rstrip('-').lower()} " if w and _sheet_no(w.strip().rstrip("-")) != 1 else "") + n
         for w, n in re.findall(r"\b(Sheet[123] |s[123]-|Norway |Germany )?row (\d{1,4})\b", text, re.I)}
    if len(m) == 1:
        return m.pop()
    links = re.findall(r"https?://\S*(?:jobbnorge\.no|euraxess\.ec\.europa\.eu|arbeidsplassen\.nav\.no)\S*", text)
    if len(set(links)) == 1:
        return links[0]
    try:
        sheets = [("", rows)] if rows is not None else [("" if n == 1 else f"{t.lower()} ", _rows_or_empty(cfg, t))
                                                        for n, t in tabs(cfg).items()]
    except Exception as e:
        print("[phd] reply lookup:", repr(e)[:120])
        return None
    norm = lambda s: re.sub(r"\W+", " ", s.lower()).strip()
    t = norm(text)
    hits = [pre + str(i) for pre, rs in sheets for i, r in enumerate(rs, 1) if len(r[0].strip()) > 15 and norm(r[0]) in t]
    return hits[0] if len(hits) == 1 else None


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
    m = re.search(NAV_LINK, w)
    if m:
        j = nav_ad(m[1])
        return j["title"], j["employer"], j["text"], "", j["link"], j["deadline"], ""
    m = re.search(BA_LINK, w)
    if m:
        text, dl = ba_text(m[1])
        return text.splitlines()[0][:120], "", text, "", w, dl, ""
    ref = parse_ref(cfg, w)
    if ref:
        label = ref_label(cfg, ref)
        r = Sheet(cfg, ref[0]).rows(ref[1], ref[1])[0]
        if not r[0].strip():
            raise InputProblem(f"{label.capitalize()} of the sheet is empty.")
        jm, nm, bm = re.search(r"jobbnorge\.no/\S*?/(\d{5,7})", r[4]), re.search(NAV_LINK, r[4]), re.search(BA_LINK, r[4])
        if bm:
            text, dl = ba_text(bm[1])
            return r[0].strip(), r[1].strip(), text, "", r[4].strip(), parse_deadline(r[3]) or dl, r[6].strip()
        if nm:
            j = nav_ad(nm[1])
            return (r[0].strip(), r[1].strip(), j["text"], "", r[4].strip(), parse_deadline(r[3]) or j["deadline"],
                    r[6].strip())
        if not jm:
            site = "EURAXESS, which blocks automated reading" if "euraxess" in r[4].lower() else \
                "not a Jobbnorge, NAV or Arbeitsagentur ad, so I cannot read it"
            raise InputProblem(f"{label.capitalize()} ({_short(r[0], 60)}) is on {site}. Paste the full ad text after "
                               "/letter and I'll write it.")
        text, aref = ad(jm[1])
        return (r[0].strip(), r[1].strip(), text, aref, r[4].strip(), parse_deadline(r[3]) or ad_deadline(text),
                r[6].strip())
    if "euraxess" in w:
        raise InputProblem("EURAXESS blocks automated reading. Paste the full ad text after /letter.")
    raise InputProblem(f"I couldn't tell which position \"{_short(w, 40)}\" is. Write it like /letter 117 (Sheet1), "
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
    raw, _ = _strong(agent, PREP_SYS.format(ctx=context(cfg, "2", "8")), f"{position}\n\nFULL AD:\n{text[:9000]}",
                     temp=0.3)
    prep = tidy(re.sub(r"[*#]+", "", raw or "")).strip()
    if len(prep.split()) < 250:
        raise RuntimeError("the AI did not return a full prep sheet (the free models may be busy)")
    inst = short_uni(employer) if employer else "position"
    d = pathlib.Path(cfg.get("data_dir", "data")).expanduser() / "phd" / "letters"
    from docx import Document
    from docx.shared import Pt
    doc = Document()
    doc.styles["Normal"].font.name, doc.styles["Normal"].font.size = "Calibri", Pt(11)
    doc.add_heading(_short(title, 120), level=1)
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
        r = write_prep(agent, ref_arg(agent.cfg, ref) if isinstance(ref, tuple) else ref)
        tg.send_file(str(r["path"]), caption=f"🎯 Interview prep\n💼 {_short(r['title'])}\n🏢 {r['uni']}\n"
                                             f"🔗 {r['link']}")
    return _background(tg, "Interview prep", job)


def offer_email(agent, tg, what, letter=None, ref=None, force=False):
    """Builds the application email and sends you the approval card (Approve & send / Save as draft / Decline).
    Only when the ad asks for applications by email and has an address, unless force (/email). -> True if offered."""
    from linda.channels.telegram.telegram import esc
    from linda.skills.applications import mailer
    r = mailer.build(agent, what, letter)
    if not force and not (r["by_email"] and r["to"]):
        print(f"[phd] no email application for {r['title'][:60]} (by_email={r['by_email']}, to={r['to'][:1]})")
        return False
    pid = mailer.save_pending(agent.store, r, ref)
    lines = [f"📧 <b>Application email</b> · {esc(_short(r['title'], 80))}",
             f"To: {esc(r['to'][0]) if r['to'] else '<b>no address in the ad</b> (Save as draft and add it in Gmail)'}",
             f"Subject: {esc(r['subject'])}", f"<blockquote>{esc(r['body'])}</blockquote>",
             "📎 " + esc(", ".join(r["attached"]))]
    if len(r["to"]) > 1:
        lines.append("Other addresses in the ad: " + esc(", ".join(r["to"][1:4])))
    if r["missing"]:
        lines.append("⚠️ The ad also asks for: " + esc("; ".join(r["missing"])) + " (send them to me as files)")
    if not r["by_email"]:
        lines.append(f"⚠️ The ad seems to want its online form: {esc(r['link'])}")
    buttons = [[("✅ Approve & send", f"em:a:{pid}")]] if r["to"] else []
    buttons.append([("📝 Save as draft", f"em:s:{pid}"), ("❌ Decline", f"em:d:{pid}")])
    tg.send_buttons("\n".join(lines), buttons)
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
    head = f"📧 <b>{esc(_short(pkg['title'], 80))}</b>\n"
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
            status, _, old = Sheet(agent.cfg, pkg["ref"][0]).mark_applied(pkg["ref"][1])
            marked = f"\n{ref_label(agent.cfg, tuple(pkg['ref'])).capitalize()} marked <b>{esc(status if status != 'already' else old)}</b>."
        except Exception as e:
            print("[phd] mark after sending:", repr(e)[:150])
    tg.edit_message(chat_id, message_id, head + f"✅ Sent to {esc(pkg['to'])} at {datetime.datetime.now():%H:%M} "
                                                f"from your Gmail (it is in Sent).{marked}")
    print(f"[phd] application email sent to {pkg['to']} ({pkg['title'][:60]})")
    return "Sent"


def send_email_draft(agent, tg, what):
    """/email: the approval card for any row (even when the ad has no address: then only draft / decline)."""
    from linda.skills import inbox
    if not inbox.configured():
        raise InputProblem("Gmail is not set up (GMAIL_ADDRESS and GMAIL_APP_PASSWORD in .env).")

    def job():
        offer_email(agent, tg, what, ref=letter_row(agent.cfg, _ai_what(agent, what)), force=True)
    return _background(tg, "Application email", job)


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


def _ai_what(agent, what):
    """What /letter or /prep got: kept when the patterns read it (a row, a link, a pasted ad), else the AI's row."""
    w = what.strip()
    if parse_ref(agent.cfg, w) or len(w) > 400 or re.search(r"https?://|\b\d{5,7}\b", w):
        return w
    ref = ai_ref(agent, w)
    return ref_arg(agent.cfg, ref) if ref else w


def write_letter(agent, what):
    cfg = agent.cfg
    what = _ai_what(agent, what)
    title, employer, text, ref, link, deadline, info = resolve(cfg, what)
    kind = "Job" if info.lower().startswith("job") or (not info and kind_of(title) == "Job" and
                                                       ML_TITLE.search(title)) else "PhD"
    what_, sec_, length, (lo, hi) = LETTER_KINDS[kind]
    ctx = context(cfg, "2", sec_, "8", "9")
    position = (f"POSITION: {title}\nEMPLOYER: {employer or 'see the ad'}\nREFERENCE NUMBER: {ref or 'not given'}\n"
                f"LINK: {link}")
    raw, model = _strong(agent, LETTER_SYS.format(what=what_, ctx=ctx, length=length, example=example(cfg, kind),
                                                  today=f"{datetime.date.today():%d %B %Y}"),
               f"{position}\n\nFULL AD:\n{text[:9000]}", temp=0.4)
    models = {model}
    sec = _sections(raw)
    letter = tidy(sec.get("LETTER", ""))
    if len(letter.split()) < (300 if kind == "PhD" else 180):
        raise RuntimeError("the AI did not return a full letter (the free models may be busy): try again in a minute")
    raw, model = _strong(agent, EDITOR_SYS.format(what=what_, lo=lo, hi=hi, ctx=ctx,
                                                  hits=", ".join(style_hits(letter)) or "none"),
                         f"{position}\n\nAD (excerpt):\n{text[:5000]}\n\nDRAFT LETTER:\n{letter}", temp=0.2)
    models.add(model)
    edited = _sections(raw)
    better = tidy(edited.get("LETTER", ""))
    if len(better.split()) >= 0.9 * len(letter.split()):  # the editor answered with a whole letter
        letter = better
    removed = [x for x in _bullets(edited.get("REMOVED")) if not (ref and ref in x)]
    if len(letter.split()) < lo - 30:                     # free models write short: one pass that only adds facts
        raw, model = _strong(agent, EXPAND_SYS.format(what=what_, lo=lo, hi=hi, ctx=ctx, n=len(letter.split())),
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
    if not lo - 50 <= words <= hi + 50:
        check.append(f"Length is {words} words (aim: {lo} to {hi})")
    check += [f"Number not in your facts or the ad: {x}"
              for x in unknown_numbers(letter, ctx + "\n" + (ref or "") + "\n" + title, text)]
    check += [f"Wording the rules ban, still in the letter: {x}" for x in hits]
    if re.search(r"\[[^\]]+\]", letter):
        check.append("Fill the [square brackets] in the letter")
    inst = (sec.get("INSTITUTION") or short_uni(employer) or "position").strip().splitlines()[0][:40]
    path = _docx(cfg, letter, inst, title, kind)
    return {"path": path, "letter": letter, "check": check, "mismatch": _bullets(sec.get("MISMATCH")),
            "words": len(letter.split()),
            "title": title, "ref": ref, "link": link, "uni": short_uni(employer) if employer else "",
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
    lines = [f"✍️ {what} · {r['words']} words", f"💼 {_short(r['title'])}"]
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


def _background(tg, title, job):
    if not _busy.acquire(blocking=False):
        print(f"[phd] {title}: still busy with the last job, not started")   # no message: you asked for none
        return None

    from linda.channels.telegram.telegram import restore, snapshot, topic
    where = snapshot()                                    # written privately: the letter comes there and to PhD

    def work():
        try:
            with restore(where), topic(tg, "phd"):        # a new thread: where to send has to be set again here
                job()
        except Exception as e:
            print("[phd]", repr(e)[:300])
            if isinstance(e, InputProblem):               # about what was typed: one short line, private
                from linda.channels.telegram.telegram import only
                with restore(where), only("private"):
                    tg.send_styled(title, icon="✍️", intro=str(e))
                return
            print(f"[phd] {title} failed (no message sent):", repr(e)[:300])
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
        print("[phd] writing a letter for", what[:80])   # no "writing…" message: only the .docx comes

        def job():
            r = write_letter(agent, what)
            row = letter_row(agent.cfg, _ai_what(agent, what))
            remember_letter(getattr(agent, "store", None), row)
            tg.send_file(str(r["path"]), caption=letter_caption(r))   # only the .docx: the checks go to the log
            print("[phd] letter checks:", "; ".join(r["mismatch"] + r["check"])[:1500])
            from linda.skills import inbox
            if inbox.configured():                        # the ad wants an email: the approval card follows
                try:
                    offer_email(agent, tg, what, r["path"], row)
                except Exception as e:
                    print("[phd] email offer:", repr(e)[:150])
        return _background(tg, "Motivation letter", job)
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
