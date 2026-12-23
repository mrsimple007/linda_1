"""The Sunday 'how you did' report and practice stats, offline. Run: python tests/weekly_report_test.py"""
import datetime as dt
import json
import pathlib
import sqlite3
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from linda.skills import practice_stats as P, weekly_report as W  # noqa: E402

D = dt.date
ts = lambda d: dt.datetime.combine(d, dt.time(12)).timestamp()


class Store:
    def __init__(self):
        self.db = sqlite3.connect(":memory:")
        self.db.executescript(
            "CREATE TABLE tasks(id INTEGER PRIMARY KEY, title TEXT, due TEXT, priority INT, project TEXT, "
            "status TEXT, created REAL, done_ts REAL);"
            "CREATE TABLE practice_logs(id INTEGER PRIMARY KEY, ts REAL, day TEXT, song_id INT, instrument TEXT, "
            "minutes INT, focus TEXT, rating INT);"
            "CREATE TABLE audit_log(id INTEGER PRIMARY KEY, timestamp TEXT, tool TEXT, arguments TEXT, result TEXT, "
            "confirmed_by TEXT);")


s = Store()
x = s.db.execute
x("INSERT INTO tasks(title, due, status, created, done_ts) VALUES ('A', '2026-12-20', 'done', ?, ?)", (ts(D(2026, 12, 18)), ts(D(2026, 12, 20))))
x("INSERT INTO tasks(title, due, status, created, done_ts) VALUES ('B', '2026-12-21', 'open', ?, NULL)", (ts(D(2026, 12, 19)),))
x("INSERT INTO tasks(title, due, status, created, done_ts) VALUES ('C', NULL, 'done', ?, ?)", (ts(D(2026, 12, 5)), ts(D(2026, 12, 12))))
for d, m, f in ((D(2026, 12, 21), 20, "Idea 10"), (D(2026, 12, 22), 15, "The Nights"), (D(2026, 12, 23), 30, "Idea 10"),
                (D(2026, 12, 19), 10, "Idea 10")):
    x("INSERT INTO practice_logs(day, minutes, focus, instrument) VALUES (?, ?, ?, 'piano')", (str(d), m, f))
x("INSERT INTO audit_log(timestamp, tool, arguments) VALUES ('2026-12-20T10:00:00+00:00', 'remove_note', ?)",
  (json.dumps({"file": "profile", "text": "old fact"}),))

t = W.tasks(s, D(2026, 12, 17), D(2026, 12, 23))
assert t["done"] == ["A"] and t["added"] == ["A", "B"] and t["overdue"] == ["B"] and t["share"] == 50 and t["due"] == 2
assert P.streak(s, D(2026, 12, 23)) == 3 and P.streak(s, D(2026, 12, 24)) == 3 and P.streak(s, D(2026, 12, 26)) == 0
w = P.week(s, D(2026, 12, 17), D(2026, 12, 23))
assert w["total"] == 75 and w["days"] == 4 and w["per_song"]["Idea 10"] == 60
lines = P.chart(w["per_day"], D(2026, 12, 17), D(2026, 12, 23))
assert lines[0] == "Thu ·" and lines[-1].startswith("Wed ████████████") and lines[-1].endswith("30")


class Agent:
    cfg, store = {"data_dir": "/nonexistent"}, s


secs = dict(W.sections(Agent(), D(2026, 12, 17), D(2026, 12, 23)))
how = secs["📊 How you did"]
assert "Done <b>1</b>" in how[0] and "added <b>2</b>" in how[0] and "overdue <b>1</b>" in how[0]
assert "finished <b>50%</b>" in how[1] and "still open: B" in how[2]
assert any("Removed: <b>1</b>" in x for x in secs["Saved this week"])
assert "75 min</b> on 4 days · 🔥 3 days in a row" in secs["🎹 Practice"][0]
print("all weekly report tests passed")
