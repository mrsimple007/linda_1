"""/payments (linda/business/bot_payments.py), offline: fake bot databases, a fake my_finance sheet.
Run: python tests/payments_test.py"""
import datetime as dt
import json
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from linda.business import bot_payments as B  # noqa: E402
from linda.business.finance import FlatSheet, to_serial  # noqa: E402

TODAY = dt.date(2026, 12, 23)
assert B.month_of("", TODAY) == (2026, 12) and B.month_of("november", TODAY) == (2026, 11)
assert B.month_of("last month", TODAY) == (2026, 11) and B.month_of("2026-09", TODAY) == (2026, 9)
assert B.month_of("11", TODAY) == (2026, 11) and B.month_of("banana", TODAY) is None
a, b = B.month_bounds_utc(2026, 12)                                               # Tashkent is UTC+5
assert (a, b) == (dt.datetime(2026, 11, 30, 19), dt.datetime(2026, 12, 31, 19))
cfg = {"bot_stats": {"timezone": "Asia/Tashkent", "bots": {
    "quizzer": {"name": "Simple Quizzer", "weekly": {"payments": "quiz_payments_history", "paid_filter": "status = 'completed'"}},
    "slides": {"name": "Simple Slides", "weekly": {"payments": "payments_history",
                                                   "paid_filter": "status = 'completed' and payment_type <> 'referral_bonus'"}},
    "bad": {"name": "x", "weekly": {"payments": "t; drop table x"}}}}}
assert [x[0] for x in B.bots(cfg)] == ["quizzer", "slides"]                       # unsafe table names are left out
asked = []


def run(key, sql):
    asked.append(sql)
    return ["n", "uzs"], [(125, 2762500) if key == "quizzer" else (382, 4580880)]


class Agent:
    pass


ag = Agent()
ag.cfg = cfg
sums = B.totals(ag, 2026, 12, run=run)
assert sums == [("Simple Quizzer", 125, 2762500), ("Simple Slides", 382, 4580880)]
assert "status = 'completed'" in asked[0] and "created_at >= '2026-11-30 19:00:00'" in asked[0]
assert "referral_bonus" in asked[1]


# ---- the sheet: the month's row is set to the total; a missing row is added; undo puts it back
class API:
    def __init__(self, rows):
        self.rows = [list(r) for r in rows]

    def _r(self, rng):
        import re
        m = re.search(r"!([A-D])(\d+)?(?::([A-D])(\d+)?)?", rng)
        return m

    def get(self, sid, rng, render=None):
        m = self._r(rng)
        if m[2] is None:
            return [list(r) for r in self.rows]
        r = int(m[2])
        return [self.rows[r - 1][ord(m[1]) - 65:(ord(m[3]) - 64) if m[3] else ord(m[1]) - 64]] if r <= len(self.rows) else []

    def update(self, sid, data):
        for d in data:
            m = self._r(d["range"])
            r, c = int(m[2]), ord(m[1]) - 65
            while len(self.rows) < r:
                self.rows.append(["", "", "", ""])
            for i, v in enumerate(d["values"][0]):
                self.rows[r - 1][c + i] = v

    def clear(self, sid, ranges):
        for rng in ranges:
            m = self._r(rng)
            r = int(m[2])
            c0, c1 = ord(m[1]) - 65, (ord(m[3]) - 64) if m[3] else ord(m[1]) - 64
            for i in range(c0, c1):
                self.rows[r - 1][i] = ""

    def tab_info(self, sid, tab):
        return 0, 1000

    def batch(self, sid, reqs):
        pass


api = API([["Date", "Type", "Sum", "For what"],
           [to_serial(dt.date(2026, 11, 30)), "Income", 3948000, "Simple Slides - payment"],
           [to_serial(dt.date(2026, 12, 30)), "Income", 4226000, "Simple Slides - payment"],
           [to_serial(dt.date(2026, 12, 5)), "Expense", 45000, "Kalit yasattirish"]])
sheet = FlatSheet(api, {"id": "x", "tab": "Expences", "labels": {"income": "Income", "expense": "Expense"}})


class Fin:
    def _adapter(self, s):
        return sheet

    def sync(self):
        pass


class Store(dict):
    def get(self, k):
        return dict.get(self, k)

    def set(self, k, v):
        self[k] = v


ag.finance, ag.store = Fin(), Store()
snapshot = [list(r) for r in api.rows]
dry = B.update_sheet(ag, 2026, 12, sums, dry=True)
assert api.rows == snapshot and "payments:last" not in ag.store                 # check only: nothing written
assert [c["after"] for c in dry] == [2762500, 4580880]
ch = B.update_sheet(ag, 2026, 12, sums)
assert ch == [{"name": "Simple Quizzer - payment", "row": 5, "before": None, "after": 2762500, "new": True},
              {"name": "Simple Slides - payment", "row": 3, "before": 4226000, "after": 4580880, "new": False}], ch
assert api.rows[2][2] == 4580880 and api.rows[1][2] == 3948000                   # November untouched
assert api.rows[4] == [to_serial(dt.date(2026, 12, 31)), "Income", 2762500, "Simple Quizzer - payment"]
assert B.update_sheet(ag, 2026, 12, sums) == []                                  # already right: nothing changes
ag.store.set("payments:last", json.dumps({"changes": ch, "month": [2026, 12]}))
assert B.undo(ag).startswith("↩️") and api.rows[2][2] == 4226000 and api.rows[4][3] == ""
# ---- nightly: the current month quietly; on the 1st also the month that ended, with one message
B.totals = lambda agent, y, m, run=None: sums
ran, cards = [], []
B.update_sheet = lambda agent, y, m, s, sheet=None: ran.append((y, m)) or []


class TG:
    def send_styled(self, title, *a, **k):
        cards.append(title)


ag.tg = TG()
B.job(ag, today=dt.date(2026, 12, 23))
assert ran == [(2026, 12)] and cards == []
ran.clear()
B.job(ag, today=dt.date(2027, 1, 1))
assert ran == [(2026, 12), (2027, 1)] and cards == ["Bot payments · December 2026 (final)"]
# ---- the business report: revenue from the bots, costs from my_finance by keyword, profit vs the month before
from linda.business import business_report as R  # noqa: E402
E = lambda y, m, d, typ, amount, desc: {"date": dt.date(y, m, d), "type": typ, "amount": amount, "desc": desc}
entries = [E(2026, 12, 4, "expense", 255000, "25 telegram ads grams"), E(2026, 12, 25, "expense", 158000, "Railway - bots"),
           E(2026, 12, 5, "expense", 45000, "Kalit yasattirish"), E(2026, 11, 4, "expense", 378000, "25 Telegram gram"),
           E(2026, 12, 30, "income", 4226000, "Simple Slides - payment")]
ag.cfg = {**cfg}
assert R.costs(ag, 2026, 12, entries) == [("25 telegram ads grams", 255000), ("Railway - bots", 158000)]   # not the key
now = R.month(ag, 2026, 12, entries, sums=[("Simple Quizzer", 125, 2762500), ("Simple Slides", 382, 4580880)])
assert now["revenue"] == 7343380 and now["spent"] == 413000 and now["profit"] == 6930380
before = R.month(ag, 2026, 11, entries, sums=[("Simple Quizzer", 120, 1906000), ("Simple Slides", 388, 3968000)])
title, secs, _ = R.card(ag, 2026, 12, entries, now=now, before=before)
assert title == "Bots as a business · December 2026"
assert "Total: 7 343 380 UZS</b> (+25% vs Nov)" in secs[0][1][-1] and "Profit: 6 930 380 UZS" in secs[2][1][0]
ag.cfg = {**cfg, "business": {"expense_words": ["railway"]}}
assert R.costs(ag, 2026, 12, entries) == [("Railway - bots", 158000)]                     # config.yaml decides
# ---- spending alerts: well above the usual (months with data only), budgets, once a month
from linda.business import spending as SP  # noqa: E402
assert SP.key("Electiricity - for December overall") == SP.key("Electiricity - for November overall")
H = [E(2026, 10, 3, "expense", 100000, "Obed"), E(2026, 11, 3, "expense", 120000, "Obed"),
     E(2026, 12, 3, "expense", 400000, "Obed"), E(2026, 12, 4, "expense", 160000, "Taxi"),
     E(2026, 11, 4, "expense", 150000, "Taxi"), E(2026, 12, 9, "expense", 4600000, "Dadam sanatoriya")]
al = SP.alerts(H, 2026, 12)
assert [(a[1], a[2], int(a[3])) for a in al] == [("Obed", 400000, 110000)]   # taxi is normal, one-offs are not habits
assert [a[1] for a in SP.alerts(H, 2026, 12, budgets={"taxi": 150000})] == ["Obed", "Taxi"]
assert SP.alerts(H[:1], 2026, 10) == []                                        # no history: no alert
cards = []
ag.tg = type("TG", (), {"send_styled": lambda self, *a, **k: cards.append(k.get("intro", ""))})()
ag.store = Store()
ag.finance = type("F", (), {"_adapter": lambda self, s: type("S", (), {"read_all": lambda self: H})()})()
SP.job(ag, today=dt.date(2026, 12, 20))
SP.job(ag, today=dt.date(2026, 12, 21))
assert len(cards) == 1                                                         # once a month per category
print("all payments tests passed")
