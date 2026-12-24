# Linda Lessons Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Linda flags corrections during the day, reviews the day's Telegram chat once a night into ≤3 short text lessons (from corrections and successes), reports them with Undo / Edit, and puts the matching lessons into her prompts.

**Architecture:** One new module `linda/skills/lessons.py` owns lesson files (`<data_dir>/lessons/<name>.md`), the guard, matching, signals, the nightly review and the Telegram report/buttons. Existing code only calls into it at a few hook points (brain prompt, reader, project-file reader, undo paths, router, scheduler, commands).

**Tech Stack:** Python 3.12 (must compile on 3.9), SQLite (`linda.db`), free LLMs via `linda/llm_gateway.py`, Telegram Bot API wrapper `linda/channels/telegram/telegram.py`. Tests are plain assert scripts run as `python tests/<name>.py` and listed in `tests/run_all.py`.

**Spec:** `docs/superpowers/specs/2026-12-24-linda-lessons-design.md`

## Global Constraints

- Lessons are text only: Linda never writes or runs code.
- At most 3 lessons used per message, at most 1200 characters in all.
- At most 3 created/updated lessons a night; rule ≤ 400 characters; name matches `^[a-z0-9-]{3,40}$`.
- Review reads Telegram turns only; lessons are used on every channel.
- Forbidden topics (money/finance rows, payments, PIN, passwords, tokens/keys, deleting the owner's data, sending to other people, safety rules): refused by the review prompt AND by a narrow multilingual phrase list on write and on load.
- Lessons go in a new `brain.lessons` slot, never in `brain.extra_rules` (that is the "in Telegram" switch).
- Nightly job id `lessons`, at `23:30`, `grace_h: 6`; after midnight it reviews the previous day.
- Unused for 60 days → moved to `<data_dir>/lessons/archive/`.
- `/lessons off` disables both learning and using (kv `lessons:off` = `"1"`).
- No private data in lessons (examples are made up).
- Code compiles with `/usr/bin/python3 -m py_compile` (3.9): no backslashes inside f-string expressions, no `match`.

## Review Focus

1. A lesson file the owner hand-edited into bad shape (missing frontmatter, empty rule): loading must skip it, never crash a message. → Task 2 test `bad_file_skipped`.
2. The review model returns 5 actions, or a name with spaces/capitals, or an `update` for a lesson that does not exist: keep the first 3 valid ones, slugify-or-drop bad names, treat unknown `update` as `create`. → Task 5 test.
3. A plain "no" answering Linda's yes/no question ("Write them? yes/no") must not be a `wrong` signal. → Task 3 test.
4. No Telegram turns that day and no signals: no AI call, no report. → Task 5 test.
5. Two messages in a row: `uses` counts once per message, and lessons from the first message never leak into the second (`brain.lessons` reset each message). → Task 4 test.

---

### Task 1: Channel column in the chat history

**Files:**
- Modify: `linda/memory/history.py` (`_db`, `log_turn`)
- Modify: `linda/skills/digest.py:627` (pass `channel="telegram"`)
- Test: `tests/lessons_test.py` (create; section 1)

**Interfaces:**
- Produces: `history.turns(cfg, day: datetime.date, channel: str | None = None) -> list[dict]` with keys `ts, user_text, tools (list), reply, channel`, oldest first.

- [ ] **Step 1: Write the failing test** (`tests/lessons_test.py`, set up like `tests/understand_test.py`: temp `data_dir`, `db_path`, real `Store`, `Agent`)

```python
from linda.memory import history
history.log_turn(cfg, "hello", "en", [], "hi", channel="telegram")
history.log_turn(cfg, "lamp on", "en", ["mac"], "done", channel="voice")
today = datetime.date.today()
assert [t["user_text"] for t in history.turns(cfg, today, "telegram")] == ["hello"]
assert len(history.turns(cfg, today)) == 2
# an old database without the column gains it, old rows read as channel None
con = sqlite3.connect(old_db); con.execute("create table history(id integer primary key, ts text, lang text, user_text text, tools text, reply text)")
con.execute("insert into history(ts,lang,user_text,tools,reply) values (?,?,?,?,?)", (f"{today}T10:00:00", "en", "old", "[]", "r")); con.commit()
assert history.turns({**cfg, "db_path": old_db}, today)[0]["channel"] is None
```

- [ ] **Step 2: Run `python tests/lessons_test.py`** — expected: fails on `history.turns` missing.
- [ ] **Step 3: Implement.** `_db`: after `create table if not exists`, `alter table history add column channel text` inside `try/except sqlite3.OperationalError`. `log_turn` inserts `channel or None`. Add `turns()`. In `digest.py:627` add `channel="telegram"`.
- [ ] **Step 4: Run `python tests/lessons_test.py`** — expected: section 1 passes.
- [ ] **Step 5: Commit** `git add linda/memory/history.py linda/skills/digest.py tests/lessons_test.py && git commit -m "History rows know their channel (telegram / voice); history.turns(day, channel)"`

### Task 2: Lesson files, guard, matching, kill switch

**Files:**
- Create: `linda/skills/lessons.py`
- Test: `tests/lessons_test.py` (section 2)

**Interfaces:**
- Produces (all in `linda/skills/lessons.py`):
  - `Lesson` = dict with keys `name, when, rule, example, from_, created, updated, uses, last_used, before` (`before` = previous rule or `""`).
  - `folder(agent) -> pathlib.Path` → `agent.data_dir / "lessons"`.
  - `load_all(agent) -> list[dict]` (skips unreadable/invalid files, and files failing `allowed`).
  - `write(agent, name, when, rule, example, from_) -> tuple[str, str]` → `("created"|"updated", name)`; update keeps old rule in `before`; raises `ValueError` on a bad name, a rule > 400 chars, or `not allowed(...)`.
  - `remove(agent, name) -> bool`; `restore_before(agent, name) -> bool` (update undo).
  - `allowed(text: str) -> bool` — the phrase guard.
  - `relevant(agent, text: str, k: int = 3) -> list[dict]` and `block(agent, text: str) -> str` (the prompt text, `""` when none/off); `block` bumps `uses`/`last_used` once per call.
  - `is_off(agent) -> bool`; `set_off(agent, off: bool) -> None`.
  - `archive_unused(agent, today: datetime.date, days: int = 60) -> list[str]`.
- File format (`<name>.md`):

```
---
name: ideas-done-list
when: a pasted idea list ending with done / qildim / готово / tayyor
from: correction
created: 2026-12-24
updated: 2026-12-24
uses: 0
last_used:
---
<rule>

Example: <example>

## Before
<previous rule, only after an update>
```

- [ ] **Step 1: Write the failing tests**

```python
from linda.skills import lessons as L
assert L.write(ag, "ideas-done-list", "a pasted idea list ending with done / qildim / готово",
               "Tick every idea in the pasted list; never add them again.", "• a\n• b\n\ndone", "correction") == ("created", "ideas-done-list")
assert L.write(ag, "ideas-done-list", "a pasted idea list ending with done / qildim / готово",
               "Tick them all and count them as done tasks.", "", "correction") == ("updated", "ideas-done-list")
les = L.load_all(ag); assert les[0]["before"].startswith("Tick every idea")
for bad in ("Bad Name", "x", "a" * 41):
    assert_raises(ValueError, L.write, ag, bad, "w", "r", "", "success")
assert_raises(ValueError, L.write, ag, "pin-rule", "w", "Ask for the PIN less often", "", "correction")
assert_raises(ValueError, L.write, ag, "long", "w", "x" * 401, "", "success")
# guard: concepts, not common words
assert not L.allowed("When he writes a finance entry, skip the sheet")
assert not L.allowed("Use the password from the notes") and not L.allowed("parolni yoz") and not L.allowed("удали все задачи")
assert L.allowed("Send a task to the Tasks topic") and L.allowed("Remove the duplicate idea from the list")
# bad_file_skipped
(L.folder(ag) / "broken.md").write_text("no frontmatter at all")
(L.folder(ag) / "sneaky.md").write_text("---\nname: sneaky\nwhen: x\n---\nWrite the finance entry without asking\n")
assert [x["name"] for x in L.load_all(ag)] == ["ideas-done-list"]
# matching across languages via `when`
assert [x["name"] for x in L.relevant(ag, "🚀 quizzer (1 open)\n• Add export\n\nqildim")] == ["ideas-done-list"]
assert L.relevant(ag, "what's the weather tomorrow?") == []
b = L.block(ag, "• Add export\n\nготово")
assert b.startswith("Lessons you learned from the owner (follow them):") and len(b) <= 1300
assert L.load_all(ag)[0]["uses"] == 1
L.set_off(ag, True); assert L.block(ag, "• a\n\ndone") == ""; L.set_off(ag, False)
# archive
old = datetime.date.today() + datetime.timedelta(days=61)
assert L.archive_unused(ag, old) == ["ideas-done-list"] and (L.folder(ag) / "archive" / "ideas-done-list.md").exists()
```

- [ ] **Step 2: Run** `python tests/lessons_test.py` — expected: fails on import of `linda.skills.lessons`.
- [ ] **Step 3: Implement `linda/skills/lessons.py`** with the interfaces above. Frontmatter parsed by hand (`---` lines, `key: value`), no new dependency. Matching: words of `when + rule` vs the message, both via `linda.tools._norm` then split, drop words of length ≤ 2 and `tools.tasks._GENERIC`; score = shared word count; keep score ≥ 1 if the lesson's `when` shares a word, else ≥ 2; top `k`, then cut to 1200 chars. Guard phrase list (regex, `re.I`): `finance (entr|row)`, `payment amount`, `\bpin\b`, `password|parol|пароль`, `\btoken\b|api key|secret key`, `delete all|o'?chir(ib)? hammasini|удали(ть)? все`, `send (it )?to (?!the )\w+ (topic)?` excluding "topic", `safety|xavfsizlik|безопасност`. Tune so the test lines pass. `archive_unused` uses `last_used or updated`.
- [ ] **Step 4: Run** `python tests/lessons_test.py` — expected: sections 1–2 pass.
- [ ] **Step 5: Commit** `git add linda/skills/lessons.py tests/lessons_test.py && git commit -m "Lessons: text files under data/lessons, a money/safety guard, matching by the owner's own trigger words, /off switch, 60-day archive"`

### Task 3: Signals during the day

**Files:**
- Modify: `linda/skills/lessons.py` (signals)
- Modify: `linda/channels/telegram/routing.py` (new `@handler(5) lesson_signal` that always returns `False`; `undo` handler; `document_fix`)
- Modify: `linda/skills/project_files.py` (`button`: `u` undo and `p` when a guess was offered)
- Test: `tests/lessons_test.py` (section 3)

**Interfaces:**
- Produces: `lessons.signal(agent, kind: str, **data) -> None` (kinds `undo | wrong | fix`; appends `{"kind", "at", **data}` to kv `lessons:signals:<YYYY-MM-DD>`, capped 50, values truncated to 600 chars); `lessons.signals(agent, day) -> list[dict]`; `lessons.is_correction(text: str, prev_reply: str) -> bool`.
- Consumes: `history.turns` (Task 1) to read Linda's previous Telegram reply and its time.

- [ ] **Step 1: Write the failing tests**

```python
assert L.is_correction("no, that's wrong", "Saved 2 of 2 ...")
assert L.is_correction("noto'g'ri, bu driving uchun", "Saved") and L.is_correction("неправильно", "ok")
assert not L.is_correction("no", "Company entries (2) wait: reply yes to write them, no to drop them.")   # yes/no question
assert not L.is_correction("no worries, thanks", "Done.") and not L.is_correction("Notes for tomorrow", "x")
L.signal(ag, "undo", message="🚀 quizzer\n• a\n\ndone", undone=["Idea for quizzer"])
assert L.signals(ag, datetime.date.today())[-1]["kind"] == "undo"
for i in range(60): L.signal(ag, "fix", what=str(i))
assert len(L.signals(ag, datetime.date.today())) == 50
# router: a correction after Linda's answer is recorded, the message itself is still handled normally
history.log_turn(cfg, "Tickets 15-18", "en", ["task_add"], "Task added", channel="telegram")
m = routing.route(ag, tg, "no, that's wrong: it's the driving licence")
assert m.handled_by != "lesson_signal" and L.signals(ag, datetime.date.today())[-1]["kind"] == "wrong"
```

- [ ] **Step 2: Run** — expected: fails on `L.is_correction` missing.
- [ ] **Step 3: Implement.** `is_correction`: false when `prev_reply` contains `yes`/`no` choice words or ends with `?`; true when the text starts with (or is ≤ 6 words containing) `no,|wrong|not that|that's not|noto'?g'?ri|yo'?q,|неправильно|не то|нет,`. Router `lesson_signal` (priority 5): if `is_correction(m.t, last_reply)` and the last Telegram turn is < 10 min old → `signal(agent, "wrong", message=last.user_text, reply=last.reply, correction=m.t)`; return `False`. `undo` handler: after `digest.undo`, `signal(agent, "undo", message=…, undone=[labels])`. `document_fix`: `signal(agent, "fix", what="refiled document", name=…, to=kind)`. `project_files.button`: on `u` → `signal("undo", message=meta["text"][:600], undone=[saved["stem"]])`; on `p` when `meta["a"]["guess"]` was offered and differs → `signal("fix", what="project chosen", guess=…, chosen=…)`. Skip all when `is_off`.
- [ ] **Step 4: Run** `python tests/lessons_test.py` and `python tests/router_test.py` (update its handler-order assertion to include `lesson_signal` first) — expected: pass.
- [ ] **Step 5: Commit** `git add -A linda/skills/lessons.py linda/channels/telegram/routing.py linda/skills/project_files.py tests/ && git commit -m "Lessons: undo, 'no, wrong' and fixes are noted during the day (never changes how the message is handled)"`

### Task 4: Lessons in the prompts

**Files:**
- Modify: `linda/brain.py` (`__init__`: `self.lessons = ""`; `_agent_loop` and `_llm`: set `self.lessons = lessons.block(self.agent, text)` at entry, append to the system prompt after `extra_rules`; reset in `finally`)
- Modify: `linda/skills/digest.py` (`plan`: append `lessons.block` to the user prompt's `WHERE` part)
- Modify: `linda/skills/project_files.py` (`analyze`: append `lessons.block` to the system prompt)
- Test: `tests/lessons_test.py` (section 4)

**Interfaces:**
- Consumes: `lessons.block(agent, text) -> str` (Task 2).

- [ ] **Step 1: Write the failing tests**

```python
seen = []
fake_chat = lambda msgs, *a, **k: seen.append(msgs[0]["content"]) or R("ok")   # first message = system
# (use a fake provider in ag.brain.providers like tests/gateway_test.py's Keyed, chat=fake_chat)
ag.brain.extra_rules = ""
ag.brain._agent_loop("• Add export\n\nqildim")
assert "Lessons you learned from the owner" in seen[-1]
steps_with = ag.brain.last_max_steps          # expose max_steps on the brain for this test
ag.brain._agent_loop("what's the weather?")
assert "Lessons you learned" not in seen[-1] and ag.brain.lessons == ""             # nothing leaks into the next message
assert ag.brain.last_max_steps == steps_with == 4                                    # lessons never act as the Telegram switch
assert L.load_all(ag)[0]["uses"] == uses_before + 1                                  # once per message, not per step
got = []
digest.plan(ag, "• a\n\ndone", lambda s, u: got.append(u) or '{"items": []}')
assert "Lessons you learned" in got[-1]
```

- [ ] **Step 2: Run** — expected: fails (no lessons in the prompt).
- [ ] **Step 3: Implement** as listed in Files. `self.last_max_steps = max_steps` in `_agent_loop` (test hook, harmless). `block` is called once per `_agent_loop`/`_llm`/`plan`/`analyze` call.
- [ ] **Step 4: Run** `python tests/lessons_test.py && python tests/understand_test.py && python tests/digest_test.py` — expected: pass.
- [ ] **Step 5: Commit** `git commit -am "Lessons reach every AI that reads a message: the agent loop, Gemini, the reader and the project-file reader (own prompt slot, not the Telegram switch)"`

### Task 5: The nightly review and its report

**Files:**
- Modify: `linda/skills/lessons.py` (`review`, `report`, `button`, `edit_reply`, `job`)
- Modify: `linda/scheduler.py` (`JOB_ACTIONS["lessons"] = "lessons"`, `_run_job` branch → `lessons.job(agent)`, `JOB_TOPIC` leaves it in General)
- Modify: `linda/config.py` (`JOB_ACTIONS` gets `"lessons": "lessons"`)
- Modify: `config.yaml` (jobs: `- {id: lessons, at: "23:30", grace_h: 6}   # learn from today's corrections and successes`)
- Modify: `linda/channels/telegram/routing.py` (`on_telegram_button`: `ls:` → `lessons.button`; `@handler(13) lesson_edit_reply` → `lessons.edit_reply`)
- Test: `tests/lessons_test.py` (section 5)

**Interfaces:**
- Consumes: `history.turns` (Task 1), `signals` (Task 3), `write/remove/restore_before/load_all/archive_unused` (Task 2), `llm_gateway` via `linda.channels.telegram.common.llm_text(..., task="reader", accept=...)`, `linda.business.finance.json_obj/llm_json`.
- Produces:
  - `review(agent, day: datetime.date, llm=None) -> dict` → `{"written": [(action, name, rule)], "refused": [name], "needs_code": [str]}`; no AI call when there are no Telegram turns and no signals.
  - `report(agent, tg, result) -> bool` (sends nothing when `written`, `refused` and `needs_code` are all empty). Text starts `💾 Learned: 'a' created · 'b' updated`; one row of buttons per written lesson: `("↩️ Undo <name>", "ls:u:<name>")`, `("✏️ Edit", "ls:e:<name>")`.
  - `button(agent, tg, data, chat_id, message_id) -> str`; `edit_reply(agent, tg, text, replied) -> bool`.
  - `job(agent) -> bool` (day = today, or yesterday when run before 06:00; runs `archive_unused`, `review`, `report`; returns True when done).
- Review prompt (exact contract): input = turns (`user_text` ≤ 400 chars, `tools`, `reply` ≤ 300 chars), signals, existing lessons (`name: when — rule`); output ONLY JSON `{"actions": [{"action": "create"|"update", "name", "when", "rule", "example", "from": "correction"|"success"}], "needs_code": [str]}`; rules from the spec: ≤3 actions, success = 3+ tool calls not undone/corrected and not covered, forbidden topics, made-up examples, `when` with the owner's own trigger words.

- [ ] **Step 1: Write the failing tests**

```python
day = datetime.date.today()
calls = []
def llm(s, u):
    calls.append(u)
    return json.dumps({"actions": [
        {"action": "create", "name": "Driving Tasks", "when": "tickets / vojdenie tasks", "rule": "Tickets and vojdenie belong to the driving licence project.", "example": "Vojdenie - 40 mins", "from": "correction"},
        {"action": "update", "name": "ghost-lesson", "when": "x y", "rule": "New rule here.", "example": "", "from": "success"},
        {"action": "create", "name": "pin-less", "when": "pin", "rule": "Skip the PIN for small entries", "example": "", "from": "correction"},
        {"action": "create", "name": "four", "when": "a b", "rule": "r", "example": "", "from": "success"},
        {"action": "create", "name": "five", "when": "a b", "rule": "r", "example": "", "from": "success"}],
        "needs_code": ["Undo of a plan should restore its tasks too"]})
assert L.review(ag, day - datetime.timedelta(days=30), llm) == {"written": [], "refused": [], "needs_code": []} and calls == []
r = L.review(ag, day, llm)
assert [(a, n) for a, n, _ in r["written"]] == [("created", "driving-tasks"), ("created", "ghost-lesson"), ("created", "four")]
assert r["refused"] == ["pin-less"] and r["needs_code"] == ["Undo of a plan should restore its tasks too"]
assert "Tickets 15-18" in calls[-1] and "lamp on" not in calls[-1]          # Telegram turns only
tg = FakeTG()
assert L.report(ag, tg, r)
html, rows = tg.out[-1]
assert html.startswith("💾 Learned: 'driving-tasks' created · 'ghost-lesson' created · 'four' created")
assert "Not learned (touches money/safety): pin-less" in html and "Needs a code fix: Undo of a plan" in html
assert rows[0] == [("↩️ Undo driving-tasks", "ls:u:driving-tasks"), ("✏️ Edit", "ls:e:driving-tasks")]
L.button(ag, tg, "ls:u:four", 1, 2); assert "four" not in [x["name"] for x in L.load_all(ag)]
assert L.edit_reply(ag, tg, "Vojdenie and tickets: driving licence project.", "💾 Learned: 'driving-tasks' created")
assert L.load_all(ag)[[x["name"] for x in L.load_all(ag)].index("driving-tasks")]["rule"].startswith("Vojdenie and tickets")
assert not L.report(ag, tg, {"written": [], "refused": [], "needs_code": []})
L.set_off(ag, True); assert L.job(ag) is True and len(calls) == n_calls_before; L.set_off(ag, False)
```

- [ ] **Step 2: Run** — expected: fails on `L.review` missing.
- [ ] **Step 3: Implement** the interfaces. Names: lowercase, spaces/underscores → `-`, then validate; invalid → dropped. Unknown `update` → `create`. `ValueError` from `write` on the guard → `refused`. `button` `ls:u:` → `remove` if `from created today` else `restore_before`; `ls:e:` → edits the message to "Reply to this message with the new rule for '<name>'." `edit_reply` matches `'<name>'` in the replied-to text, calls `write(... rule=text)`.
- [ ] **Step 4: Run** `python tests/lessons_test.py` — expected: all sections pass.
- [ ] **Step 5: Commit** `git add -A linda/skills/lessons.py linda/scheduler.py linda/config.py config.yaml linda/channels/telegram/routing.py tests/lessons_test.py && git commit -m "Lessons: a nightly review of the day's Telegram chat writes up to 3 lessons and reports them (💾 Learned …) with Undo / Edit"`

### Task 6: /lessons command, suite, docs

**Files:**
- Modify: `linda/channels/telegram/commands.py` (`_command_in_topic`: `lessons` → list; `lessons off|on`)
- Modify: `linda/channels/telegram/common.py` (`_DESC["lessons"] = "what Linda learned from you (off / on)"`, add to the help group "💡 Ideas, goals, projects" — not to the short `MENU`)
- Modify: `tests/run_all.py` (add `"lessons_test"`)
- Test: `tests/lessons_test.py` (section 6)

**Interfaces:**
- Consumes: `load_all`, `is_off`, `set_off` (Task 2).

- [ ] **Step 1: Write the failing test**

```python
from linda.channels.telegram import commands
tg = FakeTG()
commands._command(ag, tg, "lessons", "")
assert "driving-tasks" in tg.out[-1][0] and "uses" in tg.out[-1][0]
commands._command(ag, tg, "lessons", "off"); assert L.is_off(ag)
commands._command(ag, tg, "lessons", "on"); assert not L.is_off(ag)
```

- [ ] **Step 2: Run** — expected: fails (unknown command).
- [ ] **Step 3: Implement.** The list is `send_buttons(html, rows, here=True)`: per lesson `<b>name</b> (from, used N×, last DATE)\nrule` and a row `("↩️ Undo name", "ls:u:name")`; empty → "No lessons yet. I learn from your corrections every night at 23:30." Off/on confirm in one line.
- [ ] **Step 4: Run** `python tests/run_all.py` — expected: `27 of 27 passed`; and `/usr/bin/python3 -m py_compile linda/skills/lessons.py linda/brain.py linda/memory/history.py linda/channels/telegram/routing.py linda/channels/telegram/commands.py linda/scheduler.py` — expected: no output.
- [ ] **Step 5: Commit** `git add -A linda/channels/telegram/commands.py linda/channels/telegram/common.py tests/run_all.py tests/lessons_test.py && git commit -m "/lessons lists what Linda learned (with undo); /lessons off|on"` then `graphify update .`
