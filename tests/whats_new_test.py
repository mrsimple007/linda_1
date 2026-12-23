"""Linda's weekly 'what's new' (linda/skills/whats_new.py), offline: a fake git log and a fake AI.
Run: python tests/whats_new_test.py"""
import datetime as dt
import pathlib
import sys
import tempfile

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from linda.skills import whats_new as W  # noqa: E402

tmp = pathlib.Path(tempfile.mkdtemp())
(tmp / "notes").mkdir()
(tmp / "projects").mkdir()
(tmp / "notes" / "linda-whats-new.md").write_text("# Linda, what's new in you\n\nIntro.\n\n## 23 December 2026\n\nOld.\n")
(tmp / "projects" / "linda.md").write_text("# Linda: progress log\n\n- 2026-12-23 · old line\n\n## Ideas\n- [ ] x\n")


class Store(dict):
    def get(self, k):
        return dict.get(self, k)

    def set(self, k, v):
        self[k] = v


class Agent:
    cfg, store = {"data_dir": str(tmp)}, Store()


a = Agent()
log = [("2026-12-24", "/payments check: compare without writing"), ("2026-12-25", "tests: more cases"),
       ("2026-12-26", "Voice notes in Telegram")]
seen = []
llm = lambda s, u: (seen.append(u), "- **Payments check.** You now compare without writing.\n"
                                    "- **Voice.** I can talk to you.\nLOG: You learned to check payments and hear me.")[1]
sec = W.write_week(a, today=dt.date(2026, 12, 27), log=log, llm=llm)
assert sec.startswith("## Week of 2026-12-24 to 2026-12-26") and "**Voice.**" in sec
assert "tests: more cases" not in seen[0]                                         # tests-only commits are left out
text = (tmp / "notes" / "linda-whats-new.md").read_text()
assert text.index("## Week of") < text.index("## 23 December 2026") and text.startswith("# Linda")   # newest on top
log_text = (tmp / "projects" / "linda.md").read_text()
assert "- 2026-12-27 · You learned to check payments and hear me." in log_text
assert log_text.index("hear me") < log_text.index("## Ideas")
assert a.store["whats_new:last"] == "2026-12-28"
assert W.write_week(a, today=dt.date(2027, 1, 3), log=[], llm=llm) == ""          # a quiet week writes nothing
sec = W.write_week(a, today=dt.date(2027, 1, 10), log=[("2027-01-05", "Fix x")], llm=lambda s, u: "")
assert "- Fix x" in sec                                                           # the AI busy: the commits themselves
print("all whats_new tests passed")
