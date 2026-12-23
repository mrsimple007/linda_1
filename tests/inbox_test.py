"""Application replies from the mailbox (linda/skills/inbox.py), offline: a fake mailbox, a fake AI and a fake sheet.
Run: python tests/inbox_test.py"""
import datetime
import json
import os
import pathlib
import sys
from email.message import EmailMessage

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from linda.skills import inbox, phd  # noqa: E402


def mail(frm, subject, body, date="Tue, 22 Dec 2026 09:30:00 +0100", html=False):
    m = EmailMessage()
    m["From"], m["Subject"], m["Date"] = frm, subject, date
    if html:
        m.set_content("<html><body><p>" + body + "</p><script>x()</script></body></html>", subtype="html")
    else:
        m.set_content(body)
    return m.as_bytes()


# ---- parsing and the cheap filter (no AI)
m = inbox.parse(mail("NTNU <noreply@jobbnorge.no>", "Your application: LLM-operatør", "Dear Muslimbek, we are "
                     "pleased to invite you to an interview.", html=True))
assert m["subject"] == "Your application: LLM-operatør" and m["date"] == datetime.date(2026, 12, 22)
assert "invite you to an interview" in m["body"] and "x()" not in m["body"]
assert inbox.relevant(m)
assert not inbox.relevant(inbox.parse(mail("Shop <a@b.c>", "50% off sneakers", "Big sale this week")))
assert not inbox.relevant(inbox.parse(mail("LinkedIn <j@l.c>", "New jobs matching ML engineer", "Recommended jobs "
                                                                                                   "for you: position")))


# ---- a fake mailbox: read-only, UIDs remembered
class Box:
    def __init__(self, msgs):
        self.msgs, self.readonly = msgs, None

    def select(self, name, readonly=False):
        self.readonly = readonly

    def uid(self, cmd, *args):
        if cmd == "search":
            q = args[-1]
            lo = int(q.split()[1].split(":")[0]) if q.startswith("UID") else 1
            return "OK", [" ".join(str(u) for u in self.msgs if u >= lo).encode()]
        return "OK", [(b"1 (BODY[] {1}", self.msgs[int(args[0])]), b")"]

    def logout(self):
        pass


class Store(dict):
    def get(self, k):
        return dict.get(self, k)

    def set(self, k, v):
        self[k] = v


box = Box({7: mail("a <a@x.no>", "Application received", "We have received your application for LLM-operatør."),
           8: mail("b <b@x.no>", "Interview invitation", "We would like to invite you to an interview.")})
st = Store()
got = inbox.fetch_new(st, connect=lambda: box)
assert [x["uid"] for x in got] == [7, 8] and box.readonly is True and st["inbox:last_uid"] == "8"
assert inbox.fetch_new(st, connect=lambda: box) == []                           # nothing new: nothing again
box.msgs[9] = mail("c <c@x.de>", "Absage", "Leider müssen wir Ihnen mitteilen, dass wir uns anders entschieden haben.")
assert [x["uid"] for x in inbox.fetch_new(st, connect=lambda: box)] == [9]


# ---- the check: sure -> updated + undo; not sure -> asked; interview -> prep sheet
class FakeSheet:
    data = {("Norway", 3): ["LLM-operatør", "AKVA group", "Norway", "", "l", "", "Job · Fit 5", ""],
            ("Sheet1", 117): ["PhD Reliability", "NTNU", "Norway", "", "l", "Applied - 20.12.2026", "Fit 5", ""]}
    marks = []

    def __init__(self, cfg, tab=None):
        self.tab = tab

    def rows(self, a, b):
        return [list(self.data[(self.tab, a)])]

    def mark_applied(self, row, day=None):
        self.data[(self.tab, row)][5] = f"Applied - {day:%d.%m.%Y}"
        self.marks.append(("applied", self.tab, row, day))
        return self.data[(self.tab, row)][5], self.data[(self.tab, row)][0], ""

    def mark_result(self, row, result, day=None):
        text = f"{phd.RESULTS[result][0]} - {day:%d.%m.%Y}"
        self.data[(self.tab, row)][7] = text
        self.marks.append((result, self.tab, row, day))
        return text, self.data[(self.tab, row)][0]


phd.Sheet = FakeSheet
answers = {}
phd._llm = lambda agent, system, user, temp=0.1: json.dumps(answers[next(k for k in answers if k in user)])
inbox.positions = lambda agent: ["norway 3 | AKVA group | LLM-operatør | open", "117 | NTNU | PhD Reliability | Applied"]
preps, itasks = [], []
phd.send_prep = lambda agent, tg, ref: preps.append(ref)
phd.interview_task = lambda agent, title, employer="", on=None: itasks.append((title, on))


class TG:
    def __init__(self):
        self.out = []

    def send_styled(self, title, sections=(), footer="", icon="", intro=""):
        self.out.append((intro, footer))


class Agent:
    cfg, store = {}, Store()


os.environ.update(GMAIL_ADDRESS="x@gmail.com", GMAIL_APP_PASSWORD="x")
answers.update({"received your application": {"result": "applied", "row": "norway 3", "sure": True,
                                              "summary": "AKVA received the application"},
                "invite you to an interview": {"result": "interview", "row": "117", "sure": True,
                                               "summary": "NTNU invites to an interview",
                                               "interview_on": "2027-01-05"},
                "Leider": {"result": "rejected", "row": "NONE", "sure": False, "summary": "A German rejection"}})
box2 = Box({1: mail("AKVA <hr@akva.no>", "Application received", "We have received your application for LLM-operatør.",
                    date="Mon, 21 Dec 2026 10:00:00 +0100"),
            2: mail("NTNU <hr@ntnu.no>", "Interview: PhD Reliability", "We would like to invite you to an interview.",
                    date="Tue, 22 Dec 2026 11:00:00 +0100"),
            3: mail("Firma <hr@firma.de>", "Ihre Bewerbung", "Leider haben wir uns anders entschieden.")})
ag, tg = Agent(), TG()
assert inbox.check(ag, tg, connect=lambda: box2) == 2
assert ("applied", "Norway", 3, datetime.date(2026, 12, 21)) in FakeSheet.marks          # the EMAIL's date
assert ("interview", "Sheet1", 117, datetime.date(2026, 12, 22)) in FakeSheet.marks
assert preps == [("Sheet1", 117)]                                                        # the prep sheet follows
assert itasks == [("PhD Reliability", "2027-01-05")]                                     # and a prep task
texts = [i for i, _ in tg.out]
assert any("Norway row 3 → <b>Applied - 21.12.2026</b>" in t for t in texts)
assert any("can't tell which row" in t and "rejected" in t for t in texts)              # not sure: asked
assert all(f == "Wrong? /inbox undo" for i, f in tg.out if "→" in i)
assert json.loads(ag.store["inbox:last_change"]) == {"tab": "Sheet1", "row": 117, "col": "H", "old": "",
                                                     "colour": "yellow"}
# the same email result again changes nothing
FakeSheet.marks.clear()
box3 = Box({4: mail("NTNU <hr@ntnu.no>", "Interview: PhD Reliability", "We would like to invite you to an interview.")})
assert inbox.check(ag, TG(), connect=lambda: box3) == 0 and FakeSheet.marks == []

# ---- once an hour, only when set up
st2 = Store()
assert inbox.due(st2, now=1000) and not inbox.due(st2, now=2000) and inbox.due(st2, now=1000 + 3601)
os.environ["GMAIL_APP_PASSWORD"] = ""
assert not inbox.configured() and not inbox.due(Store(), now=99999)
# ---- a small prompt: only the rows that share words with the email
rows = [f"{i} | Employer{i} | Title number {i} | open" for i in range(2, 300)] + \
       ["norway 3 | AKVA group | LLM-operatør | open"]
c = inbox.candidates(rows, {"from": "AKVA group <recruitment@akvagroup.com>", "subject": "LLM-operatør invitation",
                            "body": "invite you"})
assert c[0] == "norway 3 | AKVA group | LLM-operatør | open" and len(c) <= 25
assert inbox.candidates(rows[:5], {"from": "", "subject": "", "body": ""}) == rows[:5]   # small sheets: all rows
# ---- "we received your application" with no clear row: no question (you mark applied yourself)
answers.clear()
answers.update({"received": {"result": "applied", "row": "NONE", "sure": False, "summary": "Receipt from NTNU"}})
tg2 = TG()
inbox.check(ag, tg2, connect=lambda: Box({5: mail("Jobbnorge <x@jobbnorge.no>", "Application received", "We have "
                                                                                                          "received your application.")}))
assert tg2.out == []
from linda.channels.telegram.telegram import Html, card  # noqa: E402
assert "<b>x</b>" in card("t", intro=Html("<b>x</b>"))[0] and "&lt;b&gt;" in card("t", intro="<b>x</b>")[0]
print("all inbox tests passed")
