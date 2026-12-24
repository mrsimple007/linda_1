# Linda learns lessons (self-improvement review)

Date: 2026-12-24 · Status: approved by the owner ("both, corrections and good ones. run with it")

## Intent

Linda (the owner's personal Telegram assistant, `telegram_bot.py`) makes the same kind of mistake until someone
changes her Python code: a copied `/ideas` list + "done" re-added the ideas, "Vojdenie - 40 mins" lost its driving
licence project, a plan was saved twice. Most of these are corrections a person makes once. Hermes Agent shows the
pattern the owner wants: after work, the agent reviews it and saves what it learned as a reusable, named piece of
know-how, and says so in chat ("💾 Skill 'x' created · patched").

Linda should do the same: learn from the owner's **corrections** and from **things that went well**, keep it as short
written lessons, use the matching lessons on later messages, and report what she learned.

## Goals

- Corrections the owner makes (undo, "no / wrong", fixing an entry) become lessons, so the same mistake is not made
  again without a code change.
- A kind of request Linda handled well (a new kind, several steps, not undone or corrected) becomes a lesson that
  describes how she did it, so she does it the same way next time.
- One Telegram report when something was learned, in the Hermes style, with Undo / Edit.
- Lessons are plain Markdown the owner can read and edit: `~/LindaData/data/lessons/<slug>.md`.
- Matching lessons reach the prompt on **every** model path (Groq, Gemini, Mistral, local), and the reader
  (`digest.plan`) too.

## Non-goals

- Linda writing or running code (Hermes writes scripts; Linda will not). Lessons are text only.
- Changing Linda's Python. A lesson that needs code is reported as "needs a code fix" in the report, not attempted.
- Learning from other people (clients, group members): only the owner's own chat.

## Anti-goals (a failure even if it "works")

- A wrong lesson silently followed forever. Every lesson is visible, can be undone in one tap, and expires unused.
- A lesson loosening money or safety rules: lessons can never touch finance entries, payments, deleting data,
  sending messages to other people, or the safety guard (`linda/safety.py`). The review refuses those topics and the
  loader drops any lesson mentioning them.
- Prompt bloat that makes the free models worse: at most 3 lessons, at most ~1200 characters in all, per message.
- Noise: no report on a night with nothing learned; at most 3 new/changed lessons a night.
- Personal data in lessons: a lesson states a rule ("a copied idea list followed by 'done' means tick them"), never
  copies the owner's private content (phone numbers, amounts, names of clients).

## Constraints

- Free models only (gateway `linda/llm_gateway.py`, task routes). The review is one long call; it uses the
  `reader` route (Gemini first, long context) with the JSON `accept` check.
- Python 3.12 for the bot, but code must also compile on 3.9 (`main.py`).
- Runs on the owner's Mac; the bot is restarted via launchd (`com.linda.telegram`).
- Tests are offline scripts in `tests/`, listed in `tests/run_all.py`.

## Approaches considered

1. **Nightly review of the day into text lessons (chosen).** Corrections are flagged as they happen (cheap,
   no AI); once a night one AI call reads the day's turns + flags and writes/updates up to 3 lessons; one report.
   Trade-off: learns the next day, not instantly. Picked because one careful call a day on free models is more
   reliable than judging every message, costs little quota, and gives one clear report like Hermes.
2. **Instant lesson after each correction.** Learns at once, but one rushed call per correction on a busy free model
   makes more wrong lessons and more messages. Rejected.
3. **Hermes-style skills with scripts.** Most powerful, but unreviewed self-written code running on the Mac with the
   owner's finance sheets and Telegram is a real security risk. Rejected (see Non-goals).

## Design

### Signals (during the day, no AI)

`linda/skills/lessons.py` keeps today's signals in the kv store (`lessons:signals:<date>`, a JSON list, capped at 50):

- `undo`: digest undo (`undo 2`, `undo all`) and the project-file ↩️ Undo button. Holds the original message text and
  what was undone (labels). Finance undo is **not** collected: money is a forbidden lesson topic, so it could never
  become a lesson (builder's call).
- `wrong`: the owner's next message within 10 minutes after a Linda answer starts with or is mostly a correction word
  (no, wrong, not that, noto'g'ri, yo'q, неправильно, нет, не то) or is a reply to Linda's card saying so. Holds the
  previous message, Linda's reply, and the correction.
- `fix`: the owner edits what Linda just saved within 10 minutes (refile a document, `document_fix`; project chosen
  on a "which project?" card after Linda guessed wrong; a task re-assigned).

The day's turns are in the `history` table (`ts, lang, user_text, tools, reply`), which has no channel column:
voice (`server.py`), Telegram (`chat.py`) and reader (`digest.py`) turns are mixed. **Builder's call:** add a nullable
`channel` column (`create table` + `alter table ... add column` when missing, old rows stay NULL) and pass `channel`
from the existing `log_turn(..., channel=...)` argument. The review reads **Telegram turns only** (where the owner
corrects Linda); lessons are then used on every channel.

### The nightly review (scheduler job `lessons`, 23:30, grace 6 h)

1. Collect: today's history turns (owner's chat only, truncated per turn) + today's signals + the list of existing
   lessons (name, one-line rule, uses).
2. One AI call (`reader` route, `accept` = valid JSON) with a prompt that asks for at most 3 actions:
   `{"create"|"update", "name": "<kebab-slug>", "when": "<when it applies, one line, with trigger words>", "rule": "<what to do, 1-4
   lines>", "example": "<a short made-up example, no private data>", "from": "correction"|"success"}` and an optional
   list of `"needs_code": ["<short description>"]`.
   - corrections: what the owner wanted instead, as a rule;
   - successes: a request that needed 3+ tool calls, was not undone or corrected, and is not already covered by a
     lesson: how it was done.
3. Guard each action (below); write `data/lessons/<name>.md` (frontmatter: name, when, from, created, updated, uses,
   last_used; body: rule + example). An update keeps the previous text under `## Before` for one level of undo.
4. Report (only if something was written), to the General topic:
   `💾 Learned: 'ideas-done-list' created · 'driving-tasks' updated` + one line per lesson (its rule) + buttons per
   lesson: `↩️ Undo` (create → delete file; update → restore `## Before`) and `✏️ Edit` (reply with the new rule
   text). `needs_code` items are listed as "Needs a code fix: …" (no button).

**Language (builder's call):** the owner writes English, Uzbek (Latin, often transliterated Russian like
"Vojdenie") and Russian. The rule is written in English (the models follow it best); `when` must carry the trigger
words **as the owner actually wrote them** in the turns it learned from, plus their English, e.g.
`when: a pasted idea list ending with done / qildim / готово / tayyor`. Matching (below) runs on `when` + `rule`, so a
Russian or Uzbek message still finds the lesson. Embeddings (`bge-m3`) are not used: one more moving part, and the
word lists are enough for 3-lesson matching.

### Guards

- Forbidden topics **(builder's call: both layers)**. (1) The review prompt tells the model never to write a lesson
  about entering or changing money / finance rows, payments, PINs, passwords, tokens or keys, deleting the owner's
  data, sending messages to other people, or the safety rules. (2) A narrow multilingual phrase list checked on
  write and on load, matching only those concepts, not ordinary words: e.g. `finance entr`, `finance row`, `payment
  amount`, `pin`, `password`, `parol`, `пароль`, `token`, `api key`, `delete all`, `o'chir`, `удали`, `send to
  <name>`, `safety`. Words like "send a task to the Tasks topic" or "remove the duplicate idea" do not match. A lesson
  caught by (2) is dropped and named in the report as "Not learned (touches money/safety): …".
- Max 3 actions a night, rule ≤ 400 characters, name `^[a-z0-9-]{3,40}$`.
- A lesson not used for 60 days is moved to `data/lessons/archive/` by the same nightly job.

### Using lessons

`lessons.relevant(agent, text, k=3)`: scores each lesson by word overlap between the message and the lesson's
`when` + `rule` (same normalisation as `tools._norm`, stop words dropped); top k with a score above a threshold, at
most ~1200 characters. Every lesson used gets `uses += 1, last_used = today`.

Injected as "Lessons you learned from the owner (follow them):" into a **new prompt slot `brain.lessons`**, never
into `brain.extra_rules`: `extra_rules` is also the "in Telegram" switch (`max_steps` 8 vs 4, the quick exit at
`brain.py` `_agent_loop`, checks in `tools/handlers.py`, `business/bot_stats.py`, `business/clients.py`), and it is
overwritten at each call site. `brain.lessons` is set per message from the message text and read by:
- the provider agent loop (`_agent_loop`), the Gemini streaming path (`_llm`) and the local path (`_local`), so
  voice and Alice get lessons too;
- the reader: appended to the `where` text given to `digest.plan`;
- `project_files.analyze`: appended to the prompt.

Regression test: with and without lessons, `max_steps` and the quick exit behave the same.

### Commands

- `/lessons`: lists lessons (name, rule, uses, last used) with ↩️ per lesson.
- `/lessons off` / `/lessons on`: a kill switch (kv `lessons:off`): nothing is learned or used while off.

## Settled after the builder check (builder's calls)

- Lessons in a new `brain.lessons` slot read by all three model paths, not `extra_rules`.
- Review reads Telegram turns only (new `history.channel` column); lessons used on every channel.
- Rule in English, `when` with the owner's own trigger words in every language they used.
- Finance undo not collected as a signal.
- Forbidden-topic guard: model instruction + narrow multilingual phrase list (concepts, not single common words).
- The 6 h grace may push the run past midnight: the review covers "the day before the run" when it runs after
  midnight (the history `ts` date of the scheduled day).
- `wrong` signal: ignored when Linda's previous message asked a yes/no question (a "no" there is an answer).
- `uses` counted once per incoming message, not per agent-loop step.
- ✏️ Edit: the reply to the lesson's report message (matched like `project_files.reply`, by the lesson name in the
  replied-to text) replaces the rule; the old rule goes under `## Before`.

## Left to the builder

- Exact scoring threshold for `relevant()` (tune on the tests so the example messages match their lessons and
  unrelated messages do not).
- Exact prompt wording for the review, within the rules above.
- Where exactly to hook the `wrong` signal in the router (before or inside the existing handlers), as long as it never
  changes how the message itself is handled.
- Button callback prefix (suggested `ls:`), within the 64-byte limit.
