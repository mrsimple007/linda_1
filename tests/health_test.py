"""/status and the quiet error log (linda/health.py). Run: python tests/health_test.py"""
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from linda import health  # noqa: E402


class Store(dict):
    def get(self, k):
        return dict.get(self, k)

    def set(self, k, v):
        self[k] = v


class P:
    name, cool_until = "groq", 9e12


class Agent:
    store, cfg, providers = Store(), {"schedule": [{"id": "backup", "at": "03:00"},
                                                   {"id": "off", "at": "07:00", "enabled": False}]}, [P()]


a = Agent()
for i in range(35):
    health.record(a, f"job {i}", RuntimeError(f"boom {i}"))
errs = health.errors(a)
assert len(errs) == health.KEEP and errs[0]["where"] == "job 34" and "boom 34" in errs[0]["error"]   # newest first
health.record(None, "x", "no agent: ignored")                                     # never raises
title, secs = health.status_sections(a)
names = [h for h, _ in secs]
assert title == "Status" and names[:4] == ["🤖 Bot", "⏰ Scheduled jobs", "💾 Backup", "🧠 AI models"]
jobs = dict(secs)["⏰ Scheduled jobs"]
assert jobs == ["• backup at 03:00: last never"]                                  # disabled jobs are left out
assert "resting" in dict(secs)["🧠 AI models"][0]
assert names[4].startswith("⚠️ Errors, last 2 days (30)")
print("all health tests passed")
