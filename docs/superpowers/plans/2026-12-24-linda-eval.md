# Linda Test Set and Free-Model Tuning Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A private test set from the owner's real messages, a sandboxed `/eval` score card (also weekly), a per-free-model comparison that can set the reader's model order, JSON mode where it helps, and optional OpenRouter free providers.

**Architecture:** New `linda/skills/evals.py` (cases, sandbox runner, scoring, Telegram card, job); `linda/llm_gateway.py` gains a per-thread forced provider list, a kv route override and a `json` flag; `linda/providers.py` passes `response_format`. Cases live in `~/LindaData/eval/cases.yaml` (never in git).

**Tech Stack:** Python 3.12 (compiles on 3.9), PyYAML (already used by `config.py`), SQLite backup API for the sandbox copy. Tests: `tests/eval_test.py` (plain asserts, offline, made-up cases), added to `tests/run_all.py`.

**Spec:** `docs/superpowers/specs/2026-12-24-linda-eval-design.md`

## Global Constraints

- Free models only. No real message in git: real cases only under `<data_dir>/../eval/` (`~/LindaData/eval/`).
- An eval never writes the real database or data folder, never sends a case's card to Telegram, and runs inside the bot (keys); `/eval` states the number of AI calls before running and runs in a background thread.
- A case passes only by rule checks (tools, not_tools, project, args substrings, done flag) — no AI judge.
- OpenRouter providers are optional: named `openrouter-N`, `key_env: OPENROUTER_API_KEY[_N]`, disabled without a key; model ids are filled in by the owner (never invented in code).
- JSON mode is used only for the reader and only when it does not lower the reader score.

## Review Focus

1. A case whose expected project no longer exists (renamed): reported as "stale case", not as a model failure. → Task 2 test.
2. An eval run while a real message arrives: the real message is handled normally (separate agent, separate brain state, no shared `_digest`/`tool_log`). → Task 2 test.
3. A provider that rejects `response_format` (400): the call is retried once without it, never counted as a model failure. → Task 3 test.
4. `cases.yaml` hand-edited into invalid YAML: `/eval` says which line, runs nothing. → Task 1 test.
5. The forced provider list must not leak into real messages handled on other threads during `/eval models`. → Task 3 test.

---

### Task 1: Cases — format, load, draft from history

**Files:** Create `linda/skills/evals.py`; Test `tests/eval_test.py` (sections 1–2); Modify `tests/run_all.py`.

**Interfaces — produces:** `cases_path(agent) -> Path`; `load_cases(agent) -> list[dict]` (raises `ValueError("cases.yaml line N: …")` on bad YAML; drops cases without `text`/`expect`); `draft(agent, days=30, limit=80) -> int` (appends `confirmed: false` drafts from Telegram history turns with tools, skipping texts already in the file; groups by language + first tool, e.g. `uz/task_add`); `save_cases(agent, cases)`.

- [ ] Step 1: tests — draft from 3 fake history turns writes 3 unconfirmed cases with `expect.tools` from the turn's tools, a second `draft` adds none, a confirmed case is never overwritten, bad YAML → `ValueError` naming the line, `load_cases` keeps only valid cases.
- [ ] Step 2: run `python3 tests/eval_test.py` → FAIL.  Step 3: implement.  Step 4: PASS.  Step 5: commit.

### Task 2: Sandbox runner and scoring

**Files:** Modify `linda/skills/evals.py`; Test `tests/eval_test.py` (sections 3–4).

**Interfaces — produces:** `sandbox(agent) -> contextmanager[Agent]` (temp copies of the db via `sqlite3.backup` and of `data/`; a new `Agent` with the live `providers`, a fresh `Brain` sharing them, a `CaptureTG`); `run_case(sb_agent, case) -> dict {id, passed, why, tools, project}`; `run(agent, cases=None, force=None) -> dict {total, passed, by_group: {g: [p, n]}, failures: [...], stale: [...], calls: int}`; `score_line(result) -> str` ("52/60 right · reader 45/48 · chat 7/12 · worst: uz/task_add 3/6").

- [ ] Step 1: tests (fake AI returning fixed reader JSON): a case expecting `task_add` with project `driving` passes when the plan files it there, fails with `why` naming the missing project; `not_tools` violation fails; real db and data untouched after a run (file hashes equal); a case naming a project that doesn't exist → in `stale`, not `failures`; while a sandbox run is in progress the live agent's `_digest` and `brain.tool_log` are unchanged.
- [ ] Step 2: FAIL.  Step 3: implement (`understand.handle(sb, tg, text, where, here)`; tools from `sb.brain.tool_log` + digest items).  Step 4: PASS.  Step 5: commit.

### Task 3: Gateway — forced providers, route override, JSON mode

**Files:** Modify `linda/llm_gateway.py`, `linda/providers.py`, `linda/channels/telegram/common.py` (`llm_text(..., json=False)`), `linda/skills/digest.py` + `linda/skills/project_files.py` + `linda/skills/lessons.py` reader calls pass `json=True`; Test `tests/gateway_test.py`.

**Interfaces — produces:** `llm_gateway.force(names: list[str]) -> contextmanager` (thread-local; only that thread's calls use exactly those providers, in that order); `llm_gateway.set_route(agent, task, names)` / kv `llm:route:<task>` read by `_order` before config routes; `ask(..., json=False)` → `p.chat(..., response_format={"type": "json_object"})`, on an error mentioning `response_format` or HTTP 400: retry once without, not counted as a failure.

- [ ] Step 1: tests — `force(["groq"])` makes a reader call use only groq on this thread while another thread's call uses the normal order; `set_route` changes `_order` for that task only; `json=True` passes `response_format`; a provider raising 400 "response_format" answers on the retry and is not cooled.
- [ ] Step 2: FAIL.  Step 3: implement.  Step 4: `python3 tests/gateway_test.py && python3 tests/eval_test.py` PASS.  Step 5: commit.

### Task 4: /eval in Telegram, weekly score, model comparison, OpenRouter

**Files:** Modify `linda/skills/evals.py` (`command`, `button`, `job`), `linda/channels/telegram/commands.py` (`eval` → `evals.command`), `linda/channels/telegram/routing.py` (`ev:` buttons), `linda/channels/telegram/common.py` (help line), `linda/scheduler.py` + `linda/config.py` (job `eval`, Sundays 18:00, grace 6 — before the 19:00 weekly review), `linda/skills/weekly_report.py` (score next to 🧠 Learning), `config.yaml` (commented OpenRouter template lines, local file); Test `tests/eval_test.py` (sections 5–6).

**Interfaces — produces:** `/eval` (no args: card "This runs N cases, about M AI calls. ▶️ Run" button → background run → score card + top 5 failures); `/eval draft`; `/eval models` (button per provider set; table "reader: gemini 44/48 · groq 39/48 · mistral 41/48 · openrouter-1 46/48" + `✅ Use this order` → `set_route(agent, "reader", best_first)`); kv `eval:last` = `{date, line}`; `job(agent)` runs `/eval` silently and stores `eval:last`.

- [ ] Step 1: tests — `/eval` with no confirmed cases says how to draft; the ▶️ button runs in a thread and sends the score card; `/eval models` table sorts best first and the ✅ button sets the reader route; weekly report includes `eval:last` line; job wired (`JOB_ACTIONS["eval"]`, `_fix_schedule` adds it); OpenRouter template present only as comments.
- [ ] Step 2: FAIL.  Step 3: implement.  Step 4: `python3 tests/run_all.py` → all pass; py3.9 compile.  Step 5: commit.
