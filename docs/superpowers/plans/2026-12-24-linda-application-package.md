# Linda Application Package Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** One PDF + checklist + ready email after a letter, and a tighter letter.

**Spec:** `docs/superpowers/specs/2026-12-24-linda-application-package-design.md`

## Global Constraints
- fpdf2 is the only new dependency (pinned in requirements.txt). Nothing is sent without a tap.

## Review Focus
1. A stored document that is .docx or unreadable: skipped and listed, never a crash.
2. No CV stored: the package is still made; the checklist says so.
3. Non-Latin text in the letter (ł, ±, Cyrillic): printed, not dropped.
4. Gmail not set up: the PDF and checklist still come, no email card.
5. A huge stored PDF: the package still builds (no page limit), and the email warns above 20 MB.

### Task 1: `linda/skills/applications/package.py` — letter → PDF, merge in order, checklist (tests: tests/package_test.py)
### Task 2: wire into the letter flow and the email card; tighter letter lengths and rules (tests: package_test, apply_email_test, phd_test)
