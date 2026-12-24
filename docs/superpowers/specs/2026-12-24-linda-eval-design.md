# Linda's test set and free-model tuning

Date: 2026-12-24 · Status: approved by the owner ("yes, run with it") · Free models only (owner's constraint)

## Intent

"Smarter" must be measurable. A test set built from the owner's real messages, run on demand (`/eval`) and every
Sunday, scores how well Linda files and answers; the same set compares the free models (Gemini, Groq, Mistral,
OpenRouter `:free`) per job, so each job goes to the free model that does it best, and every change has to keep or
raise the score.

## Goals

- `~/LindaData/eval/cases.yaml` (outside git: real messages are private): 50–80 cases, each = one message (+ the
  topic it was written in) and what must happen: tools called (and not called), project, key args, ticked vs new.
- Drafted from the `history` table (the tools Linda used); every draft is `confirmed: false` until the owner checks
  it. `/eval draft` writes drafts; the owner edits the file or answers in Telegram.
- `/eval` runs the confirmed cases in a sandbox (a copy of the database and data folder; nothing real is saved, no
  Telegram message is sent for a case) and replies with a score card: total, per job (reader, chat), worst groups.
- `/eval models` runs the reader cases once per free model and shows a table; a button applies the best order for
  the reader route (kv override read by `llm_gateway`).
- JSON mode for the reader on providers that support it, kept only if the score does not drop.
- OpenRouter as optional providers (`openrouter-1..5`, keys `OPENROUTER_API_KEY`, `_2`…), off when the key is missing.
- The Sunday report shows the latest score next to the 🧠 Learning line.

## Non-goals / anti-goals

- No paid model. No real message in the git repo (only made-up examples in `tests/`).
- An eval run never changes real data, never sends to anyone but the owner, never spends the day's free quota
  blindly: `/eval` warns with the number of AI calls it will make and runs in the background.
- Scripts outside the bot never read `.env` (org guardrail): every run that needs keys runs inside the bot.

## Approaches

1. **Sandbox replay inside the bot (chosen):** the real code path (`understand.handle`) against a copy of the data,
   with a fake Telegram, scored by rules. Real behaviour, no side effects.
2. LLM-as-judge on free text answers: costs calls, unreliable on free models. Only rule checks.
3. Unit tests with mocked AI: already exist; they don't measure the models.

## Builder's calls

- Case format (YAML): `id, text, here (topic or null), expect: {tools: [...], not_tools: [...], project, args: {k:
  substring}, done: bool}, confirmed, group` (group = a label for the score card, e.g. "uz-task-list").
- Scoring: a case passes when every expected tool was called with matching project/args and no `not_tools` was.
- Sandbox: temp dir with copies of `linda.db` and `data/`, a fresh `Agent` sharing the live providers.
- Model comparison: the gateway accepts a forced provider list for one call chain (`llm_gateway.force`).
- Quota: OpenRouter free = 50 requests/day per account without credits; `/eval models` asks before including it.
