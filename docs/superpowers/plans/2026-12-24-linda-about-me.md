# Linda "About me" Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A weekly-rebuilt, ≤1500-character "About me" page that every AI call reading the owner's messages gets.

**Architecture:** `linda/skills/about.py` (sources → one AI call → scrub → page; prompt text; Telegram); hooks in `linda/brain.py`, `linda/skills/digest.py`, `linda/skills/project_files.py`, scheduler/config, commands/routing.

**Tech Stack:** as before (Python 3.12, compiles on 3.9, free LLMs via `llm_text(..., task="reader")`). Tests: `tests/about_test.py`.

**Spec:** `docs/superpowers/specs/2026-12-24-linda-about-me-design.md`

## Global Constraints

- Page ≤ 1500 chars; sections Who I am / People / Projects now / How I write / This month.
- Scrub before saving: phone numbers, emails, digit runs of 5+ (amounts, IDs, cards). People by role only.
- Lines ending "(mine)" are kept verbatim through every rebuild.
- `/about off` stops building and using it.

## Review Focus

1. The AI returns nothing / garbage: the old page stays, no report. → Task 1 test.
2. The AI writes a phone number, an email, an amount or a long ID: scrubbed. → Task 1 test.
3. The owner's "(mine)" lines dropped or changed by the AI: put back. → Task 1 test.
4. No page yet: prompts get nothing, nothing crashes. → Task 2 test.
5. Page over 1500 chars: cut at a line boundary. → Task 1 test.

---

### Task 1: Build the page

**Files:** Create `linda/skills/about.py`; Test `tests/about_test.py`; Modify `tests/run_all.py`.

**Interfaces — produces:** `path(agent)`, `sources(agent, today) -> str`, `scrub(text) -> str`, `build(agent, llm=None, today=None) -> dict {changed: bool, summary: str}` (keeps `about_me.prev.md`), `undo(agent) -> bool`, `is_off/set_off`.

- [ ] Steps: tests (sources include profile/goals/projects/his words, not other channels; scrub; (mine) lines kept; garbage → no change; cap) → FAIL → implement → PASS → commit.

### Task 2: Into the prompts

**Files:** Modify `linda/brain.py` (`_about_for()` next to `_lessons_for`, both `_agent_loop` and `_llm`), `linda/skills/digest.py` (`plan` user prompt), `linda/skills/project_files.py` (`analyze`); Test `tests/about_test.py`.

**Interfaces — produces:** `about.block(agent) -> str` ("What you know about the owner (his own page, keep it in mind):\n…", "" when off or missing).

- [ ] Steps: tests (agent loop system prompt contains the page for a provider in non-think mode; reader prompt contains it; off → absent; missing page → absent) → FAIL → implement → PASS → commit.

### Task 3: Telegram and the Sunday job

**Files:** Modify `linda/skills/about.py` (`command`, `button`, `job`, `report`), `linda/channels/telegram/commands.py`, `linda/channels/telegram/routing.py` (`ab:` buttons), `linda/channels/telegram/common.py` (help), `linda/scheduler.py` + `linda/config.py` (job `about`, Sundays 21:30, grace 12), `tests/smoke_v3.py` (pinned jobs); Test `tests/about_test.py`.

- [ ] Steps: tests (`/about` shows the page or how to build it; `/about update` builds and reports with ↩️ Undo `ab:u`; Undo restores the previous page; off/on; job wired and silent when nothing changed) → FAIL → implement → `python3 tests/run_all.py` all pass, py3.9 compile → commit.
