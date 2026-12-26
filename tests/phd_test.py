"""/norway (linda/skills/phd.py) without network or AI: dates, deadlines, duplicates, writing rules, and the sheet
insert with its read-back check and rollback (on a fake in-memory sheet). Run: python tests/phd_test.py"""
import datetime
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from linda.skills import phd  # noqa: E402

D = datetime.date
P = phd.parse_deadline

# ---- every deadline format in the sheet
for s, want in ((" 24th January 2027", D(2027, 1, 24)), ("30 Apr 2026 - 23:59", D(2026, 4, 30)),
                ("31.01.2027", D(2027, 1, 31)), ("2027-01-31 12:00", D(2027, 1, 31)), ("28/02/2026", D(2026, 2, 28)),
                ("15.Jan.2026", D(2026, 1, 15)), ("December 1, 2026", D(2026, 12, 1)), ("1.9.2026", D(2026, 9, 1)),
                ("3rd Sept 2026", D(2026, 9, 3)), ("1st December 2026", D(2026, 12, 1))):
    assert P(s) == want, (s, P(s))
assert P("ASAP") is None and P("15 April") is None and P("31.02.2027") is None
assert phd.sheet_date(D(2027, 1, 24)) == " 24th January 2027"
assert [phd.sheet_date(D(2027, 1, d)).split()[0] for d in (1, 2, 3, 4, 11, 12, 13, 21, 22, 23)] == \
    ["1st", "2nd", "3rd", "4th", "11th", "12th", "13th", "21st", "22nd", "23rd"]
today = D(2026, 12, 22)
assert phd.when(today, today) == "today" and phd.when(D(2026, 12, 23), today) == "tomorrow"
assert phd.when(D(2026, 12, 31), today) == "in 9 days"


# ---- deadlines: open only (no status, not past), sorted, ties on the last date come along, warnings
def row(*c):
    return (list(c) + [""] * 9)[:9]


rows = [row("Name", "University", "Country", "Deadline", "Link", "Status", "Add. info"),
        row("Past", "NTNU", "Norway", " 1st December 2026", "l0"),
        row("Applied", "UiT", "Norway", " 25th December 2026", "l1", "Applied - 20.12.2026"),
        row("A", "NTNU", "Norway", " 24th December 2026", "l2", "", "Fit 5 - LLM evaluation"),
        row("B", "", "Spain", "31 Dec 2026 - 23:59", "l3"),
        row("C", "UiB", "Norway", "03.01.2027", "l4", "", "Fit 3 - energy. ⚠️ needs MSc in mechanical engineering"),
        row("D", "UiS", "Norway", "2027-01-03", "l5", "", "Fit 4"),
        row("Today", "NMBU", "Norway", "22.12.2026", "l6"),
        row("", "", "Norway"),                                         # placeholder row
        row("GRADUATE PROGRAMMS")]
got = phd.deadlines({}, n=3, today=today, rows=rows)
assert [x["title"] for x in got] == ["Today", "A", "B"], got
got = phd.deadlines({}, n=4, today=today, rows=rows)
assert [x["title"] for x in got] == ["Today", "A", "B", "C", "D"], got          # C and D share the 4th date
c = got[3]
assert c["fit"] == "3" and c["uni"] == "UiB" and c["row"] == 6
assert got[2]["uni"] == "Spain"                                               # no university: the country
lines = phd.deadline_lines(got, today)
assert lines[0] == '1. Today | NMBU | Fit – | 22 Dec (today) | <a href="l6">link</a> | row 8', lines[0]
assert lines[3] == '4. C | UiB | Fit 3 | 3 Jan (in 12 days) | <a href="l4">link</a> | row 6', lines[3]      # no warning

# ---- duplicates: ids from links anywhere in the row, titles too
ids, titles = phd.known_ids([row("PhD in X", "NTNU", "Norway", "", "https://www.jobbnorge.no/en/available-jobs/job/311698/phd-x"),
                             row("Y", "", "", "", "https://euraxess.ec.europa.eu/jobs/419721", "Expired"),
                             row("Z", "", "", "", "", "", "", "see jobbnorge.no/ledige-stillinger/stilling/314159")])
assert ids == {("jn", "311698"), ("eu", "419721"), ("jn", "314159")}, ids
assert "phd in x" in titles
assert phd.short_uni("NTNU - Norwegian University of Science and Technology") == "NTNU"
assert phd.short_uni("UiT The Arctic University of Norway") == "UiT"
assert phd.short_uni("Norwegian University of Life Sciences (NMBU)") == "Uni of Life Sciences"
assert phd.short_uni("University of Stavanger") == "Uni Stavanger" and phd.short_uni("Some Institute") == "Some Institute"

# ---- writing rules
t = phd.tidy("From 2019–2023 I worked — hard. “Quoted” and **bold**, *Title*, a ‑ hyphen, 5 * 3.")
assert "–" not in t and "—" not in t and "2019 to 2023" in t and '"Quoted"' in t and "**" not in t
assert '"Title"' in t and "5 * 3" in t and "‑" not in t
assert phd.style_hits("A crucial and robust landscape. I am eager to start.") == ["crucial", "eager to", "landscape",
                                                                                 "robust"]
assert phd.style_hits("It is not just a model, but a system.") and not phd.style_hits("A plain sentence.")
assert phd.risky("This was peer-reviewed. All good. I used EnergyPlus.") == ["This was peer-reviewed.",
                                                                            "I used EnergyPlus."]
assert phd.unknown_numbers("Up 20% on 1.13 million orders, 37% faster, since 2024.", "up 20% and 1.13 million", "") \
    == ["37%"]
assert phd._bullets("- one\n- none\n* two\nNone identified; all good\n") == ["one", "two"]
sec = phd._sections("===LETTER===\nDear\n\nText\n===CHECK===\n- a\n===MISMATCH===\n- none")
assert sec["LETTER"] == "Dear\n\nText" and phd._bullets(sec["CHECK"]) == ["a"] and not phd._bullets(sec["MISMATCH"])
for bad in ("https://euraxess.ec.europa.eu/jobs/419721", "hello"):
    try:
        phd.resolve({}, bad)
        raise AssertionError("resolve should refuse " + bad)
    except RuntimeError as e:
        assert ("EURAXESS" in str(e)) == ("euraxess" in bad)


# ---- the sheet insert on a fake Google Sheets API (rows of 9 cells)
class Req:
    def __init__(self, fn):
        self.fn = fn

    def execute(self):
        return self.fn()


class FakeAPI:
    def __init__(self, rows, corrupt=False):
        self.data, self.corrupt, self.colored = [list(r) for r in rows], corrupt, []

    def _rng(self, rng):
        import re
        m = re.search(r"!([A-Z])(\d+)(?::[A-Z](\d*))?", rng)
        self.col = ord(m[1]) - 65
        return int(m[2]), (int(m[3]) if m[3] else None) if m[3] is not None else int(m[2])

    def values(self):
        return self

    def get(self, spreadsheetId=None, range=None, fields=None):
        if fields:
            return Req(lambda: {"sheets": [{"properties": {"title": "Sheet1", "sheetId": 7}}]})
        a, b = self._rng(range)
        rows = self.data[a - 1:b] if b else self.data[a - 1:]
        while rows and not any(rows[-1]):
            rows = rows[:-1]
        return Req(lambda: {"values": [list(r) for r in rows]})

    def update(self, spreadsheetId, range, valueInputOption, body):
        a, _ = self._rng(range)
        col = self.col

        def do():
            for i, v in enumerate(body["values"]):
                self.data[a - 1 + i][col:col + len(v)] = v
            if self.corrupt:
                self.data[a - 2][0] = "OVERWRITTEN"                    # a bad write hits the row above
        return Req(do)

    def batchUpdate(self, spreadsheetId, body):
        def do():
            for r in body["requests"]:
                if "repeatCell" in r:
                    self.colored.append(r["repeatCell"])
                elif "insertDimension" in r:
                    g = r["insertDimension"]["range"]
                    for _ in range(g["endIndex"] - g["startIndex"]):
                        self.data.insert(g["startIndex"], [""] * 9)
                else:
                    g = r["deleteDimension"]["range"]
                    del self.data[g["startIndex"]:g["endIndex"]]
        return Req(do)


def sheet(api):
    s = phd.Sheet.__new__(phd.Sheet)
    s.sid, s.tab, s.anchor, s.api = "x", "Sheet1", "GRADUATE PROGRAMMS", api
    return s


base = [row("Name"), row("old A", "NTNU"), row("", "", "Norway"), row("old B", "UiT"), row("GRADUATE PROGRAMMS"),
        row("Nordea", "x")]
new = [["New 1", "UiT", "Norway", " 24th January 2027", "l1", "", "Fit 5"], ["New 2", "NTNU", "Norway", " 25th January 2027", "l2", "", "Fit 4"]]
api = FakeAPI(base)
s = sheet(api)
at = s.anchor_row(s.rows())
assert at == 5
ok, problem = s.insert(at, new)
assert ok and not problem, problem
assert [r[0] for r in api.data] == ["Name", "old A", "", "old B", "New 1", "New 2", "GRADUATE PROGRAMMS", "Nordea"]
assert api.data[2][2] == "Norway" and api.data[4][3] == " 24th January 2027"          # placeholder row kept

api = FakeAPI(base, corrupt=True)                                                  # read-back finds the damage
s = sheet(api)
ok, problem = s.insert(5, new)
assert not ok and "above the block changed" in problem, problem
assert [r[0] for r in api.data] == ["Name", "old A", "", "OVERWRITTEN", "GRADUATE PROGRAMMS", "Nordea"]
assert "still differs" in problem                                                  # rollback said it is not clean

api = FakeAPI([row("Name"), row("x")])
try:
    sheet(api).anchor_row(sheet(api).rows())
    raise AssertionError("no anchor row should raise")
except RuntimeError as e:
    assert "find at A125" in str(e)

# ---- the letter text goes to the chat too, escaped, whole
class TG:
    def __init__(self):
        self.sent = []

    def send_html(self, body, plain=None):
        self.sent.append((body, plain))


tg = TG()
phd.send_letter(tg, "Dear committee,\n\nI use <b>Python</b> & R.\n")
assert tg.sent == [("Dear committee,\n\nI use &lt;b&gt;Python&lt;/b&gt; &amp; R.", "Dear committee,\n\nI use <b>Python</b> & R.")]

cap = phd.letter_caption({"title": "Want to shape how a global platform with 4 million users builds with AI? Spond is "
                                  "hiring Backend Engineer (apply without a CV or cover letter)", "uni": "Ansettr AS",
                         "words": 371, "kind": "Job", "deadline": D(2026, 12, 23),
                         "info": "Job · Fit 3 - ML platform experience, but no Go/backend focus. Deadline in 1 days. "
                                 "⚠️ no Go language experience", "link": "https://arbeidsplassen.nav.no/x"}, today=today)
assert cap == ("✍️ Cover letter · 371 words\n💼 Want to shape how a global platform with 4 million users builds with AI? "
               "Spond is hiring…\n🏢 Ansettr AS\n⭐ Fit 3: ML platform experience, but no Go/backend focus\n"
               "📅 Deadline: 23 Dec 2026 (tomorrow)\n🔗 Apply: https://arbeidsplassen.nav.no/x"), cap
assert phd.letter_caption({"title": "PhD X", "words": 411, "link": ""}) == \
    "✍️ Motivation letter · 411 words\n💼 PhD X\n📅 Deadline: not stated, check the ad"
assert phd.fit_note("Fit 3 - energy forecasting") == "Fit 3: energy forecasting" and phd.fit_note("PhD · Fit 4") == "Fit 4"
assert phd.ad_deadline("Salary...\nApplication deadline: 31.12.2026\n----") == D(2026, 12, 31)
assert phd.ad_deadline("Søknadsfrist: 10.01.2027") == D(2027, 1, 10) and phd.ad_deadline("no date") is None

# ---- "I applied": status F + yellow A..F, nothing else changes; refuses other statuses
api = FakeAPI([row("Name"), row("PhD A", "NTNU", "Norway", " 31st December 2026", "https://www.jobbnorge.no/en/available-jobs/job/311698", "", "Fit 3"),
               row("PhD B", "UiT", "Norway", "", "l", "Expired"), row("PhD C", "", "", "", "l", "Applied - 01.12.2026")])
s = sheet(api)
assert s.mark_applied(2, D(2026, 12, 22))[0] == "Applied - 22.12.2026"
assert api.data[1][:7] == ["PhD A", "NTNU", "Norway", " 31st December 2026",
                           "https://www.jobbnorge.no/en/available-jobs/job/311698", "Applied - 22.12.2026", "Fit 3"]
g = api.colored[0]
assert g["range"] == {"sheetId": 7, "startRowIndex": 1, "endRowIndex": 2, "startColumnIndex": 0, "endColumnIndex": 6}
assert g["cell"]["userEnteredFormat"]["backgroundColor"] == {"red": 1, "green": 1, "blue": 0}
assert g["fields"] == "userEnteredFormat.backgroundColor"
assert s.mark_applied(4)[0] == "already" and len(api.colored) == 1
for bad in (3, 9):
    try:
        s.mark_applied(bad)
        raise AssertionError("should refuse row %d" % bad)
    except RuntimeError as e:
        assert ("Expired" in str(e)) == (bad == 3), e
assert phd.find_row(api.data, "https://www.jobbnorge.no/en/available-jobs/job/311698") == 2
assert phd.find_row(api.data, "999999") is None
for msg, want in (("I applied", None), ("applied", None), ("Applied!", None), ("i have applied", None),
                  ("applied 113", "113"), ("applied to row 113", "113"), ("topshirdim", None), ("подал", None)):
    m = phd.APPLIED.match(msg)
    assert m and m[1] == want, msg
for msg in ("I applied for a visa yesterday and it was fine", "who applied?", "applied math is hard"):
    assert not phd.APPLIED.match(msg), msg


class Store(dict):
    def get(self, k):
        return dict.get(self, k)

    def set(self, k, v):
        self[k] = v


st = Store()
assert phd.last_letter(st) is None
phd.remember_letter(st, ("Sheet1", 113))
assert phd.last_letter(st) == ("Sheet1", 113)
assert phd.last_letter(st, today=datetime.date.today() + datetime.timedelta(days=15)) is None
phd.remember_letter(st, ("Sheet2", 5))
assert phd.last_letter(st) == ("Sheet2", 5)
st.set("phd:last_letter", f"113 {datetime.date.today()}")                       # the old format still reads
assert phd.last_letter(st) == ("Sheet1", 113)


class Agent:
    store, cfg = Store(), {}


assert phd.telegram_text(Agent(), TG(), "I applied") is False                     # no letter yet: normal message

# ---- "/phd letter" as a reply: which position the replied message is about
T = phd.target_from_reply
sheet_rows = [row("Name"), row("PhD Candidate in Marine Cybernetics on AI-based Energy", "NTNU"),
              row("Doctoral Candidate (PhD Student) — MSCA Employment Contract", "", "Spain")]
assert T({}, "• Apply: X | NTNU (in 9 days) link row 113", sheet_rows) == "113"
assert T({}, "see https://www.jobbnorge.no/en/available-jobs/job/311698 now", sheet_rows) == \
    "https://www.jobbnorge.no/en/available-jobs/job/311698"
assert T({}, "Hey, remember the Doctoral Candidate (PhD Student) — MSCA Employment Contract in Spain?", sheet_rows) == "3"
assert T({}, "Your songs: Idea 10", sheet_rows) is None
assert T({}, "rows: row 113 and row 117", sheet_rows) is None                    # two positions: ask, do not guess

# ---- Sheet1 and Sheet2 rows: how they are written, read and shown
R = lambda t: phd.parse_ref({}, t)
assert R("117") == R("row 117") == R("A117") == ("Sheet1", 117)
assert R("s2-5") == R("S2 5") == R("sheet2 row 5") == R("Sheet2 5") == R("s2:5") == ("Norway", 5)
assert R("hello") is None and R("12345") is None
assert phd.ref_label({}, ("Sheet1", 117)) == "row 117" and phd.ref_label({}, ("Norway", 5)) == "Norway row 5"
assert phd.ref_arg({}, ("Norway", 5)) == "norway 5" and phd.ref_arg({}, ("Sheet1", 7)) == "7"
for msg, want in (("applied s2-5", "s2-5"), ("applied sheet2 row 5", "sheet2 row 5"), ("applied 113", "113")):
    assert phd.APPLIED.match(msg)[1] == want, msg
assert T({}, "• Apply: X | NTNU (in 9 days) link Norway row 4", sheet_rows) == "norway 4"
assert T({}, "see https://arbeidsplassen.nav.no/stillinger/stilling/0b1c2d3e-0000-4000-8000-123456789abc", sheet_rows) \
    .endswith("123456789abc")
ids, _ = phd.known_ids([row("PhD Z", "SINTEF", "Norway", "", "https://arbeidsplassen.nav.no/stillinger/stilling/"
                                                             "0b1c2d3e-0000-4000-8000-123456789abc")])
assert ("nav", "0b1c2d3e-0000-4000-8000-123456789abc") in ids

# deadlines from both tabs, labelled
got = phd.deadlines({}, n=3, today=today, rows=[row("Name"), row("A", "NTNU", "Norway", "24.12.2026", "l")],
                    rows2=[row("Name"), row("B", "SINTEF", "Norway", "23.12.2026", "l2")])
assert [(x["title"], x["label"]) for x in got] == [("B", "Norway row 2"), ("A", "row 2")], got
assert phd.deadline_lines(got, today)[0].endswith("| Norway row 2")

# append to Sheet2: a header first when empty, only empty rows written, read back
api = FakeAPI([[""] * 9 for _ in range(6)])
s2 = sheet(api)
s2.tab = "Norway"
at, problem = s2.append([["New 1", "SINTEF", "Norway", " 2nd February 2027", "l", "", "Fit 4"]],
                        header=["Name", "University", "Country", "Deadline", "Link", "Status", "Add. info"])
assert at == 2 and not problem and api.data[0][0] == "Name" and api.data[1][:2] == ["New 1", "SINTEF"]
at, problem = s2.append([["New 2", "UiO", "Norway", "", "l2", "", "Fit 3"]])
assert at == 3 and api.data[2][0] == "New 2" and api.data[1][0] == "New 1"

# ---- three sheets, jobs and Germany
assert R("s3-4") == R("sheet3 row 4") == ("Germany", 4) and phd.ref_arg({}, ("Germany", 4)) == "germany 4"
assert phd.ref_label({}, ("Germany", 4)) == "Germany row 4"
assert phd.APPLIED.match("applied s3-4")[1] == "s3-4"
assert T({}, "• Apply: X | Bosch (no deadline) link Germany row 4", sheet_rows) == "germany 4"
K = phd.kind_of
assert K("PhD Candidate in AI") == K("Doktorand Graph Machine Learning (w/m/d)") == K("Stipendiat i KI") == "PhD"
assert K("Wissenschaftlicher Mitarbeiter Machine Learning") == "PhD" and K("Machine Learning Engineer (m/w/d)") == "Job"
N = phd.NOT_FOR_HIM
assert N.search("Werkstudent Data Science") and N.search("Masterarbeit: LLM agents") and N.search("Postdoc in ML")
assert N.search("Head of AI") and not N.search("Senior Data Scientist") and not N.search("ML Engineer")
M = phd.ML_TITLE
assert all(M.search(x) for x in ("Machine Learning Engineer", "Data Scientist (m/w/d)", "KI-Entwickler", "LLM Engineer",
                                  "Rådgiver kunstig intelligens", "Computer Vision Engineer", "MLOps Engineer"))
assert not M.search("Sales Manager") and not M.search("Sykepleier")
assert phd.ad_deadline("Bewerbungsfrist: 31.01.2027") == D(2027, 1, 31)
got = phd.deadlines({}, n=5, today=today, rows=[row("Name")], rows2=[row("Name")],
                    rows3=[row("Name"), row("Doktorand ML", "TU", "Germany", "15.01.2027", "l", "", "PhD · Fit 4")])
assert [(x["label"], x["fit"]) for x in got] == [("Germany row 2", "4")], got
assert phd.LETTER_KINDS["Job"][1] == "7b" and "350 to 450" in phd.JOB_LENGTH

assert R("norway 2") == R("Norway row 2") == R("norge 2") == ("Norway", 2) and R("germany 4") == ("Germany", 4)
assert phd.APPLIED.match("applied norway 2")[1] == "norway 2"
for msg, want in (("sheet2 2 - applied", "sheet2 2"), ("norway 2 applied", "norway 2"), ("row 117: submitted", "row 117"),
                  ("germany 4, applied!", "germany 4"), ("117 applied", "117")):
    m = phd.APPLIED_AFTER.match(msg)
    assert m and m[1] == want and phd.parse_ref({}, m[1]), msg
assert not phd.APPLIED_AFTER.match("2026 I applied for a visa")
# ---- results: column H + colour, like the sheet already does; messages in both orders
api = FakeAPI([row("Name", "University", "Country", "Deadline", "Link", "Status", "Add. info"),
               row("AKVA LLM", "AKVA", "Norway", "", "l", "Applied - 20.12.2026", "Job · Fit 5")])
s3 = sheet(api)
assert s3.mark_result(2, "interview", D(2026, 12, 28)) == ("Interview - 28.12.2026", "AKVA LLM")
assert api.data[0][7] == "Results" and api.data[1][7] == "Interview - 28.12.2026" and api.data[1][5] == "Applied - 20.12.2026"
g = api.colored[-1]
assert g["range"]["endColumnIndex"] == 8 and g["cell"]["userEnteredFormat"]["backgroundColor"] == phd.GREEN
s3.mark_result(2, "rejected", D(2027, 1, 5))
assert api.data[1][7] == "Rejected - 05.01.2027" and api.colored[-1]["cell"]["userEnteredFormat"]["backgroundColor"] == phd.RED
RM = phd.RESULT_MSG
for msg, ref, res in (("norway 3 interview", "norway 3", "interview"), ("117 rejected", "117", "rejected"),
                      ("interview germany 5", "germany 5", "interview"), ("norway 2 - offer!", "norway 2", "offer"),
                      ("germany 4 suhbat", "germany 4", "interview"), ("rad etildi norway 3", "norway 3", "rejected")):
    m = RM.match(msg)
    assert m and (m["ref1"] or m["ref2"]) == ref and phd.result_of(m["res1"] or m["res2"]) == res, msg
assert not RM.match("I had an interview today") and not RM.match("rejected")
st = phd.week_stats({}, D(2026, 12, 21), D(2026, 12, 27), sheets=[[
    row("Name"), row("A", "", "", "", "", "Applied - 22.12.2026"), row("B", "", "", "", "", "Applied - 01.12.2026", "",
                                                                       "Interview - 23.12.2026"),
    row("C", "", "", "", "", "Applied", "", "Rejected")]])
assert st["applied"] == ["A"] and st["interview"] == ["B"] and st["rejected"] == []
assert st["total"] == {"applied": 3, "interview": 1, "rejected": 1, "offer": 0}
# the day the email came
for msg, day in (("norway 3 interview 20.12", D(2026, 12, 20)), ("117 rejected on 18 Dec", D(2026, 12, 18)),
                 ("interview germany 5 yesterday", D(2026, 12, 21)), ("norway 2 rejected kecha", D(2026, 12, 21)),
                 ("norway 2 rejected 05.01.2027", D(2027, 1, 5)), ("norway 3 interview", None),
                 ("117 rejected - 30.12", D(2025, 12, 30))):
    m = RM.match(msg)
    assert m, msg
    got = phd.parse_day(m["day"], today) if m["day"] else None
    assert got == day, (msg, got)
assert phd.result_parts({}, RM.match("norway 3 interview"))[:2] == (("Norway", 3), "interview")
assert R("Sheets1 233") == R("sheet 1 233") == R("s1 233") == ("Sheet1", 233) and R("sheets2 3") == ("Norway", 3)
try:
    phd.resolve({}, "something odd")
    raise AssertionError("should refuse")
except phd.InputProblem as e:                                                   # told to the user, not silenced
    assert "/letter 117" in str(e)
# ---- free words go to the AI (exact forms never do)
asked = []
phd._llm = lambda agent, system, user, temp=0.1: (asked.append(user), "norway 3")[1]
phd.deadlines = lambda cfg, n=5, **k: [{"tab": "Norway", "row": 3, "uni": "AKVA group", "title": "LLM-operatør"}]
phd._rows_or_empty = lambda cfg, tab: []


class Ag:
    cfg = {}


assert phd._ai_what(Ag(), "the AKVA one") == "norway 3" and "norway 3 | AKVA group | LLM-operatør" in asked[-1]
n = len(asked)
assert phd._ai_what(Ag(), "norway 3") == "norway 3" and phd._ai_what(Ag(), "117") == "117"
assert phd._ai_what(Ag(), "https://www.jobbnorge.no/en/available-jobs/job/311698").startswith("https")
assert len(asked) == n                                                          # no AI call for exact forms
phd._llm = lambda agent, system, user, temp=0.1: "NONE"
assert phd._ai_what(Ag(), "something random") == "something random"            # not sure: left as typed
# ---- interview: a prep task, due the day before when the date is known
import linda.tools.tasks as tasks_mod  # noqa: E402
added = []
tasks_mod._task_add = lambda agent, a, text: added.append(a)
phd._short = lambda t, n=90: t
assert phd.interview_task(object(), "PhD Reliability", "NTNU", "2027-01-05") == "Prepare for the interview: PhD Reliability (NTNU)"
assert added[-1] == {"title": "Prepare for the interview: PhD Reliability (NTNU)", "due": "2027-01-04"}
phd.interview_task(object(), "X", "", None)
assert added[-1]["due"] == ""

# a pasted ad after "/letter phd": the title is the ad's first real line, never "phd" or a section header
from linda.skills.applications import letters as LT  # noqa: E402
AD = "phd\n\nOffer Description\nFRESCI is seeking a Doctoral Candidate to join a Doctoral Network. " + "More text. " * 60
t = LT.resolve({}, AD)[0]
assert t.startswith("FRESCI is seeking a Doctoral Candidate"), t
assert LT.resolve({}, "Job\nSenior ML Engineer at Acme\n" + "x " * 300)[0] == "Senior ML Engineer at Acme"

# a pasted ad: its apply link is found in the text (an apply / join / career page first)
AD2 = ("phd\nOffer Description\nFRESCI is seeking a Doctoral Candidate. See https://example.org/about and apply at "
       "https://www.fre-sci.com/join-us\n" + "More text. " * 60)
r2 = LT.resolve({}, AD2)
assert r2[4] == "https://www.fre-sci.com/join-us", r2[4]
assert LT.resolve({}, "Job\nML Engineer\nNo link here. " + "x " * 300)[4] == ""
assert "send_buttons(\"\\n\".join(lines), buttons, here=True)" in open(LT.__file__).read()   # the card: where he wrote

# a pasted ad is remembered; a sheet row Linda cannot read (EURAXESS) uses the pasted ad that matches its title
import tempfile as _tf  # noqa: E402
cfg_ads = {"data_dir": _tf.mkdtemp()}
FRESCI = ("Offer Description\nFRESCI is seeking a Doctoral Candidate to join a Marie Skłodowska-Curie Doctoral Network. "
          "36-month MSCA employment contract with full social security coverage. " + "Details. " * 60)
LT.resolve(cfg_ads, FRESCI)
assert len(list((pathlib.Path(cfg_ads["data_dir"]) / "phd" / "ads").glob("*.txt"))) == 1
LT.resolve(cfg_ads, FRESCI)
assert len(list((pathlib.Path(cfg_ads["data_dir"]) / "phd" / "ads").glob("*.txt"))) == 1     # once, not per call
real = (LT._phd.parse_ref, LT._phd.ref_label, LT._phd.Sheet)


class _Sheet:
    def __init__(self, cfg, tab):
        pass

    def rows(self, a, b):
        return [["Doctoral Candidate (PhD Student) — MSCA Employment Contract", "Spain", "", "31.12.2026",
                 "https://euraxess.ec.europa.eu/jobs/123", "", "PhD"]]


LT._phd.parse_ref = lambda cfg, w: ("Sheet1", 233) if w.strip() == "233" else None
LT._phd.ref_label = lambda cfg, ref: "row 233"
LT._phd.Sheet = _Sheet
got = LT.resolve(cfg_ads, "233")
assert "FRESCI is seeking" in got[2] and got[0].startswith("Doctoral Candidate"), got[:3]
other = {"data_dir": _tf.mkdtemp()}
try:
    LT.resolve(other, "233")                                                              # nothing pasted: asks
    raise AssertionError("must ask for the ad")
except LT._phd.InputProblem as e:
    assert "EURAXESS" in str(e)
LT._phd.parse_ref, LT._phd.ref_label, LT._phd.Sheet = real

# a background job (letter + package, searches, prep) says it started, says when it is busy, says when it failed
import threading as _th, time as _time  # noqa: E402


class _TGs:
    def __init__(self):
        self.said = []

    def send_styled(self, title, sections=(), footer="", icon="", intro=""):
        self.said.append(f"{icon} {title}: {intro}")


gate = _th.Event()
t = _TGs()
phd._background(t, "Motivation letter", lambda: gate.wait(5))
assert t.said and "Writing" in t.said[0] and "minutes" in t.said[0], t.said
phd._background(t, "Motivation letter", lambda: None)
assert "still" in t.said[-1].lower(), t.said                                   # busy: said, not silent
gate.set()
for _ in range(50):
    if phd._busy.acquire(blocking=False):
        phd._busy.release()
        break
    _time.sleep(0.05)
t2 = _TGs()
phd._background(t2, "Motivation letter", lambda: (_ for _ in ()).throw(RuntimeError("boom")))
for _ in range(50):
    if len(t2.said) >= 2:
        break
    _time.sleep(0.05)
assert len(t2.said) == 2 and "went wrong" in t2.said[-1].lower(), t2.said

# a pasted ad finds its open sheet row (title words + its deadline or university); unclear: none
import datetime as _dt  # noqa: E402
ROWS = [{"title": "Doctoral Candidate (PhD Student) — MSCA Employment Contract", "tab": "Sheet1", "row": 233,
         "date": _dt.date(2026, 12, 31), "uni": "Spain"},
        {"title": "PhD Candidate in Reliability Science for AI-Enabled Systems", "tab": "Sheet1", "row": 117,
         "date": _dt.date(2027, 1, 10), "uni": "NTNU"}]
FR = ("FRESCI is seeking a Doctoral Candidate (PhD student) for a Marie Curie network. 36-month MSCA employment "
      "contract. Deadline 31 December 2026. " + "x " * 250)
assert phd.row_for_ad({}, FR, ROWS) == ("Sheet1", 233)
assert phd.row_for_ad({}, "A doctoral candidate position somewhere. " + "y " * 300, ROWS) is None
print("all phd tests passed")
