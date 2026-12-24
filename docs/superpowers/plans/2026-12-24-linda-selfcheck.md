# Linda Nightly Save Self-Check Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A nightly, AI-free check of saved tasks, ideas, project entries, plans and waiting files: certain fixes with one Undo, and one-tap questions for the rest.

**Architecture:** `linda/skills/selfcheck.py` (find → fix with snapshot → questions → one Telegram message); wiring in scheduler/config, commands, routing (`sc:` buttons). Reuses `tools.tasks` (`_norm`, `_projects_named`, `_belongs`, `_existing_project`, `sync_tasks_md`), `digest.IDEA_LINE/_idea_key`, `project_files.make_tasks`.

**Tech Stack:** as before. Tests: `tests/selfcheck_test.py`.

**Spec:** `docs/superpowers/specs/2026-12-24-linda-selfcheck-design.md`

## Global Constraints

- No AI calls. Done tasks and finance are never touched. Every fix is undoable as one batch; questions are never repeated.
- Message only when there is something; to the Tasks topic.

## Review Focus

1. Two open tasks with the same title but different projects: still duplicates? (yes only if the projects are equal or one is empty) → Task 1 test.
2. A duplicate idea where one copy is ticked: the unticked copy goes, the ticked one stays. → Task 1 test.
3. Undo after the owner edited a project file since the fix: the file is not overwritten (only the removed lines come back if the file still matches the fixed version; else skipped and said). → Task 1 test.
4. A plan card whose tasks were made meanwhile (button pressed): no question. → Task 2 test.
5. Clean night: no message, no kv noise. → Task 2 test.

---

### Task 1: Find and fix (certain), with Undo

**Files:** Create `linda/skills/selfcheck.py`; Test `tests/selfcheck_test.py`; Modify `tests/run_all.py`.

**Interfaces — produces:** `fix(agent, today) -> dict {fixed: [str], undo_id: str}`; `undo(agent, undo_id) -> str` ("ok" | "partly" | "nothing").

- [ ] Steps: tests (same-title open tasks → newer removed, different projects kept; named project linked; duplicate idea, ticked wins; duplicate `###` block removed; undo restores tasks and files; undo skips a file changed since) → FAIL → implement → PASS → commit.

### Task 2: Questions, the message, /check and the nightly job

**Files:** Modify `linda/skills/selfcheck.py` (`questions`, `run`, `command`, `button`, `job`), `linda/scheduler.py`, `linda/config.py` (job `selfcheck` 00:45 grace 11), `linda/channels/telegram/commands.py` (`check`), `linda/channels/telegram/routing.py` (`sc:`), `linda/channels/telegram/common.py` (help), `tests/smoke_v3.py`; Test `tests/selfcheck_test.py`.

**Interfaces — produces:** `questions(agent, now) -> list[dict {id, key, text, yes_label}]`; `run(agent, tg, now=None) -> bool` (sent?); buttons `sc:y:<id>`, `sc:n:<id>`, `sc:u:<undo_id>`.

- [ ] Steps: tests (fits-one-project question → yes links it; plan offered but not made → yes makes tasks; plan made meanwhile → no question; old inbox file → yes drops it; asked once only; clean → nothing sent; message format; job wired) → FAIL → implement → full suite → commit.
