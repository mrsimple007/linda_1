# Linda Gets Smarter Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Lessons are judged by what happened after each use, trusted ones rank first, a weekly tidy-up merges / sharpens / retires them, and the Sunday report shows whether Linda is improving.

**Architecture:** All in `linda/skills/lessons.py` (kv bookkeeping + two prompts), plus one line in `linda/skills/weekly_report.py`. Tests extend `tests/lessons_test.py`.

**Tech Stack:** as the lessons plan (Python 3.12, compiles on 3.9, kv store, free LLMs via `llm_text(..., task="reader", accept=...)`).

**Spec:** `docs/superpowers/specs/2026-12-24-linda-lessons-smarter-design.md`

## Global Constraints

- Text only; every written rule passes `allowed()`; ≤3 changes a night, ≤5 in the weekly tidy-up; every change shown in a report and undoable; `/lessons off` stops all of it.
- Correction window: 15 min after a use. Trusted: kept ≥ 3 and corrected = 0 (+5 score). Use log cap 200/day. Housekeeping: 30 days.
- All kv read-modify-writes under `lessons._LOCK`.

## Review Focus

1. A lesson renamed or retired while its results are still in kv: results for missing files are ignored, never crash.
2. Tidy-up model returns a `merge` whose `from` names don't exist: dropped, nothing deleted. → Task 2 test.
3. Undo tidy-up after the owner hand-edited a lesson that day: the snapshot wins (stated in the report). → Task 2 test.
4. Weekly line with no data at all: no section. → Task 3 test.
5. Two uses of the same lesson in one message (90 s gap rule): logged once. → Task 1 test.

---

### Task 1: Use log, outcomes, trusted, retire in the nightly review

**Files:** Modify `linda/skills/lessons.py`; Test `tests/lessons_test.py` (section 9)

**Interfaces — produces:** `uses_log(agent, day) -> list[dict]`; `outcomes(agent, day) -> dict[name, [used, corrected]]` (also adds into kv `lessons:results`); `results(agent) -> dict[name, [kept, corrected]]`; `trusted(agent, name) -> bool`; `retire(agent, name) -> bool`; `unretire(agent, name) -> bool`; review action `"retire"`; `relevant()` +5 for trusted; `/lessons` ⭐ for trusted.

- [ ] Step 1: tests — a use at 10:00 + a `wrong` signal at 10:05 → `outcomes` gives `{name: [1, 1]}`; a use with no signal in 15 min → `[1, 0]`; after 3 kept → `trusted`; two lessons matching equally → the trusted one first; review action `retire` moves the file to `archive/`, `ls:u:` on it brings it back; same message twice within 90 s → one log entry.
- [ ] Step 2: run → FAIL.  Step 3: implement.  Step 4: run `python3 tests/lessons_test.py` → PASS.  Step 5: commit.

### Task 2: Weekly tidy-up

**Files:** Modify `linda/skills/lessons.py` (`tidy(agent, week_end, llm=None) -> dict`, `tidy_report`, `ls:t:<date>` undo, called from `job` when `job_day` is a Sunday); Test section 10.

- [ ] Step 1: tests — snapshot written; `merge` of 2 existing → one new lesson, the 2 archived; `merge` with an unknown name → dropped; `rewrite` keeps the old rule in `## Before`; `retire` archives; a forbidden rewrite refused; >5 actions → 5; report starts `🧹 Weekly tidy-up:`; `ls:t:<date>` restores every file exactly (hand edit that day is overwritten); `job` on a Monday 00:15 runs `review` then `tidy`, on a Tuesday only `review`.
- [ ] Step 2: FAIL.  Step 3: implement.  Step 4: PASS.  Step 5: commit.

### Task 3: The learning line in the Sunday report + housekeeping

**Files:** Modify `linda/skills/lessons.py` (`week_line`, `prune(agent, today, days=30)` called by `job`), `linda/skills/weekly_report.py` (`sections` appends `("🧠 Learning", [line])` when non-empty); Test section 11 + `tests/weekly_report_test.py` unaffected.

- [ ] Step 1: tests — signals 4 this week / 9 last week → line contains `Corrections this week: 4 (↓ from 9)`, lessons count, `⭐ 2 trusted`, `learned from successes: 1`, `retired: 1`; no data → `""` and no section; `prune` deletes `lessons:signals:*` / `lessons:used:*` older than 30 days only.
- [ ] Step 2: FAIL.  Step 3: implement.  Step 4: `python3 tests/run_all.py` → `27 of 27 passed`; py3.9 compile.  Step 5: commit.
