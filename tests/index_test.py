"""The structured index over ideas.md / goals.md / projects/*.md (linda/memory/index.py). Run: python tests/index_test.py"""
import os
import pathlib
import sqlite3
import sys
import tempfile
import time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from linda.memory import index  # noqa: E402

IDEAS = """# Ideas

**Status:** raw | exploring

---

## 1. AI Projects

### Linda
- **Status:** in_progress
- **Potential:** high

Build a local-first assistant.

### LingoMatch
- **Status:** planned (now a project: projects/lingomatch.md)
- **Potential:** medium

## 7. How Linda Should Manage Ideas

### Idea Evaluation
- **Status:** not an entry

## Added by Linda

### Quiz app
- **Status:** raw
- **Added:** 2026-11-05

Lectures into quizzes.

### Old one
- **Status:** rejected
"""
GOALS = """# Goals

## 1. Career

### Become an excellent ML engineer
- **Priority:** 3
- **Status:** in_progress
- Deepen knowledge.

## 3. Piano

- **Priority:** 2
- **Status:** in_progress

Become expressive.

## Instructions for Linda

1. Help me.

## Added by Linda

- [ ] Buy a Cobalt car
- [x] ~~Plan a plov outing~~
"""
PROJECT = """# Simple Slides: progress log

- 2026-11-21 · Fixed footnotes.
- 2026-12-20 · Mini app works.

## Ideas
- [x] Make 16:9 the ppts (22.12.2026)
- [ ] Add hamyon api (22.12.2026)
"""

AREAS = """## 4. Research Ideas

Areas worth exploring:

- Improving LLM robustness.
- Privacy-preserving AI.

Linda should help me:
- Save research questions.
"""
areas = index.parse(AREAS, "idea")
assert [(a["kind"], a["title"]) for a in areas] == [("area", "Improving LLM robustness"), ("area", "Privacy-preserving AI")]
ideas = index.parse(IDEAS, "idea")
assert [(i["title"], i["status"], i["section"]) for i in ideas] == [
    ("Linda", "in_progress", "AI Projects"), ("LingoMatch", "planned", "AI Projects"),
    ("Quiz app", "raw", "Added by Linda"), ("Old one", "rejected", "Added by Linda")]       # instructions skipped
assert ideas[0]["potential"] == "high" and "local-first" in ideas[0]["body"] and ideas[2]["added"] == "2026-11-05"
assert ideas[3]["done"] == 1 and ideas[0]["done"] == 0                                     # rejected counts as closed
goals = index.parse(GOALS, "goal")
assert [(g["title"], g["status"], g["priority"], g["done"]) for g in goals] == [
    ("Become an excellent ML engineer", "in_progress", 3, 0), ("Piano", "in_progress", 2, 0),
    ("Buy a Cobalt car", "open", None, 0), ("Plan a plov outing", "done", None, 1)]
proj = index.parse(PROJECT, "project", "simple-slides-bot")
assert [(p["kind"], p["title"], p["added"], p["done"]) for p in proj] == [
    ("progress", "Fixed footnotes.", "2026-11-21", 1), ("progress", "Mini app works.", "2026-12-20", 1),
    ("project_idea", "Make 16:9 the ppts", "2026-12-22", 1), ("project_idea", "Add hamyon api", "2026-12-22", 0)]


# ---- the table: filled once, refreshed when a file changes (hand edits show at once)
class Store:
    def __init__(self):
        self.db, self.kv = sqlite3.connect(":memory:"), {}

    def get(self, k):
        return self.kv.get(k)

    def set(self, k, v):
        self.kv[k] = v


tmp = pathlib.Path(tempfile.mkdtemp())
(tmp / "projects").mkdir()
(tmp / "ideas.md").write_text(IDEAS)
(tmp / "goals.md").write_text(GOALS)
(tmp / "projects" / "simple-slides-bot.md").write_text(PROJECT)
(tmp / "projects" / "README.md").write_text("# not a project\n- [ ] not an idea\n")


class Agent:
    cfg, store = {"data_dir": str(tmp)}, Store()


a = Agent()
assert [r["title"] for r in index.items(a, "idea", active=True)] == ["Linda", "LingoMatch"]   # raw is not active
assert [r["title"] for r in index.items(a, "goal", active=True)] == ["Become an excellent ML engineer", "Piano",
                                                                    "Buy a Cobalt car"]
assert [r["title"] for r in index.items(a, "project_idea", active=True)] == ["Add hamyon api"]
time.sleep(0.01)
(tmp / "ideas.md").write_text(IDEAS.replace("### LingoMatch\n- **Status:** planned", "### LingoMatch\n- **Status:** archived"))
os.utime(tmp / "ideas.md")
assert [r["title"] for r in index.items(a, "idea", active=True)] == ["Linda"]               # the hand edit, at once
(tmp / "projects" / "simple-slides-bot.md").unlink()
assert index.items(a, "project_idea") == [] and index.items(a, "progress") == []          # a deleted file leaves
print("all index tests passed")
