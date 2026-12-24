# Linda AI-First Routing Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Spec:** `docs/superpowers/specs/2026-12-24-linda-ai-first-design.md`

### Task 1: `linda/channels/telegram/airoute.py` (decide + dispatch) and the router handler (after the exact rules, before the old rule chain); the job-ad rules become the fallback. Tests: tests/airoute_test.py (fake AI): "Lets prep for 1 MSCA 233" replying to the deadlines card → /letter 233; a pasted ad + "Letter" → /letter <ad>; "Renew the gym tomorrow" → file; "what's the weather" → chat; client details → client; AI down → old chain; exempt messages never reach the AI.
### Task 2: remembered pasted ads + a row Linda cannot read uses the matching pasted ad. Tests: package/phd tests.
