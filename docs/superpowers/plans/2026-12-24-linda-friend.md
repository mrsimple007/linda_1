# Linda Friend Follow-ups Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** One meaningful friend message a day at most: follow-up on yesterday's due task, celebration, streak, or a gentle slump question.

**Architecture:** `linda/skills/friend.py` (candidates from tasks, practice streak, project logs; pick; wording via one free-model call with a template fallback; send with buttons); wiring in scheduler/config, commands, routing (`fr:`).

**Tech Stack:** as before. Tests: `tests/friend_test.py`.

**Spec:** `docs/superpowers/specs/2026-12-24-linda-friend-design.md`

## Global Constraints

- ≤ 1 message a day; private chat; priority follow-up > streak/celebrate > slump; an item not repeated within 7 days nor within 3 days of a random check-in (`nudge:seen`).
- Wording: 1-2 sentences, ≤ 300 chars, only given facts; template when the AI fails; scrubbed (about.scrub).
- `/friend off` stops it.

## Review Focus

1. A task due yesterday that was done meanwhile: no follow-up.
2. The AI returns an empty, long or invented-looking answer: the template is used.
3. Two runs the same day (job + /friend): one message only (/friend says "already said today").
4. Streak not at a milestone: no streak message.
5. A project whose log has no dated lines: never a slump.

---

### Task 1: Candidates, pick and wording

**Files:** Create `linda/skills/friend.py`; Test `tests/friend_test.py`; Modify `tests/run_all.py`.

**Interfaces — produces:** `candidates(agent, today) -> list[dict {key, kind, prio, facts, task?}]`; `pick(agent, today) -> dict | None`; `wording(agent, c, llm=None) -> str`.

- [ ] Steps: tests (each kind found from fake data; done task not followed up; milestone only; no-date project never a slump; priority order; seen/nudged skipped; AI wording used when good, template when empty/too long) → FAIL → implement → PASS → commit.

### Task 2: Sending, buttons, /friend and the daily job

**Files:** Modify `linda/skills/friend.py` (`send`, `button`, `command`, `job`), `linda/scheduler.py`, `linda/config.py`, `linda/channels/telegram/commands.py`, `linda/channels/telegram/routing.py`, `linda/channels/telegram/common.py`, `tests/smoke_v3.py`; Test `tests/friend_test.py`.

- [ ] Steps: tests (follow-up message has ✅ Done / 📅 Tomorrow; Done closes the task; Tomorrow moves its due date; one message a day; /friend off; job wired, silent when nothing) → FAIL → implement → full suite → commit.
