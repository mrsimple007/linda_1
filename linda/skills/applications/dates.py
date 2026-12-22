"""Dates in every format the sheets and the ads use."""
import calendar
import datetime
import re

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


def ad_deadline(text):
    """'Application deadline: 31.12.2026' (or 'Søknadsfrist') in an ad -> date, or None."""
    m = re.search(r"(?:application deadline|deadline for applications?|søknadsfrist|bewerbungsfrist|bewerbungsschluss|"
                  r"bewerbungen bis(?: zum)?)\s*:?\s*([^\n]{6,40})", text or "", re.I)
    return parse_deadline(m[1].strip()) if m else None
