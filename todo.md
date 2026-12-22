# Linda: Status and Roadmap

Last updated: 2026-12-12 · Owner: Muslimbek · Platform: macOS (Apple Silicon), Python 3.12 (.venv)

Status legend: ✅ verified (tests pass or seen working live) · 🟡 built, not re-verified · 🔴 broken or missing · ⬜ not started

---

## 1. What Linda is

A personal assistant for one person, in English, Russian and Uzbek. She understands (LLM agent loop with tools), acts
(Python skills, SQLite, Markdown notes, Google Sheets) and answers. **Telegram is now the main channel**; voice (web or
terminal), Yandex Alice and MCP (Telegram's Dictator) are the others.

**Working principle:** code validates and stores, the LLM understands and phrases. The model looks data up itself
(`recall`, `query_data`); it is not given per-topic rules.

## 2. How it runs today

| Piece | Entry point | Status |
|---|---|---|
| Telegram bot | `python telegram_bot.py` (`install` = LaunchAgent: start at login, restart after crash) | ✅ running, but started by hand (not installed) and **without the scheduler** (see problem 1) |
| Web / voice | `python server.py` (also runs the scheduler and calendar watcher) | 🟡 not running at the moment |
| Terminal voice | `python main.py` | 🟡 |
| MCP for Dictator | `linda_mcp.py` (docs/dictator/linda.md) | 🟡 |
| Yandex Alice | `/alice/...` webhook in `server.py` (docs/alisa_integration.md) | 🟡 |

**Data** lives outside git in `~/LindaData/` (`linda.db` + `data/*.md`, `songs.yaml`). Secrets in `.env`.
**LLM chain** (`config.yaml` `providers`): Groq 120b, Groq 20b, Gemini (two keys), Mistral, Groq Qwen; then Gemini direct, then local Ollama.

**Tests**: all 8 suites pass (2026-12-12), offline, on temporary databases:

```bash
for t in test_safety test_server smoke smoke_v3 stt_smoke clients_test finance_test chess_coach_test; do .venv/bin/python tests/$t.py | tail -1; done
python check_setup.py        # keys, models, folders, mic (makes one real Gemini call)
```

## 3. What is done

- ✅ **Telegram**: free text through the Brain agent loop; reply cards read back from the DB what really changed; commands
  `/today /news /tasks /done /plans /idea /notes /birthdays /clients /client /summary /balance /finance /help`.
- ✅ **Finance**: `-40 000 lunch` / `c: +670 000 ...` into two Google Sheets + mirror in `linda.db`; reports from the
  sheets behind a PIN (5-min session, lockout); LLM reads what keywords miss, asks before merging into a guessed row.
- ✅ **Clients** (agency): Sheet + DB, step progress ("expatrio done", "8 step undone", "got the visa"), passwords hidden.
- 🟡 **Bot stats**: read-only questions over the Simple Quizzer / Simple Slides Supabase DB.
- ✅ **Tasks**: several per message, duplicates by meaning, due date + time, grouped by day, `tasks.md` mirror.
- 🟡 **Proactive** (`linda/skills/proactive.py`): deadline reminders, client follow-ups, Sunday weekly review; also by hand.
- 🟡 **Second brain**: searchable Telegram chat log, decisions file, search by meaning (bge-m3), related links.
- 🟡 **Memory**: `recall` over every store, memory consolidation into profile/journal, progress logs per project.
- 🟡 **Music**: songs with statuses + suggestions, practice log, planner, pitch/timing analysis, tuner.
- 🟡 **Other skills**: birthdays (DB ⇄ `birthdays.md`), chess (Stockfish), quizzes, smart-home lamps (Alisa), Spotify, calendar.
- ✅ **Safety**: permission tiers (read-only / reversible / confirm / confirm-delete), audit log, request guard rejects
  intents the words do not support.
- ✅ **STT**: "fast" mode (one Whisper pass, language from text), hallucination filter incl. YouTube outros.
- ✅ **Chess coach** (2026-12-12): blitz/rapid only (Lichess / PGN), adds only new games on each sync, Stockfish analysis with 3 engines in parallel, a 3-part report (numbers incl. fast vs slow moves, real example positions, AI coach's notes), weekly progress (Sundays, `/chess week`), questions in plain words ("my losses in the Caro-Kann"), puzzles from your own mistakes: repeats + 5 new a day.
- 🟡 **PhD assistant `/norway`** (2026-12-22): nearest open deadlines from PHD_LIST_2026 (every date format), `find` scans Jobbnorge (title screen, then full ad scored 1-5 against `~/LindaData/data/phd/context.md`), inserts fits >= 3 above GRADUATE PROGRAMMS and reads back (rolls back on damage), `letter <row|link|ad text>` drafts a .docx with a fact check list. EURAXESS blocks automated reading (paste the ad). Letters from the free models need the check list.
- ✅ **Applications** (`/norway`, `/germany`, `/letter`, `/applied`, `/result`, `/prep`, `/deadlines`; 2026-12-22): PhD
  positions AND ML/AI jobs from Jobbnorge + NAV (Norway sheet) and the Arbeitsagentur (Germany sheet), scored 1-5, weekly
  on Mondays; letters by Gemini with a hand-written example; applied / interview / rejected with the sheet's colours and
  the email's date; interview prep sheets; applications in the Sunday review. Sources in `linda/skills/applications/`.
- ✅ **Telegram group topics** (2026-12-22): every message lands in its topic (Finance, PhD & Jobs, Tasks, Ideas,
  Piano/Guitar...); private messages are answered privately AND in the topic; random check-ins in Reminders.
- ✅ **One message path + router** (2026-12-23): `routing.py` is a list of named handlers with priorities
  (`tests/router_test.py`: real messages and the handler that must catch each); every free-text message goes through
  `understand.py`: the reader files, the agent loop answers/acts on the rest, one card, one topic rule, one undo.
- ✅ **Reliability** (2026-12-23): bot as a launchd service; messages sent while it was off are handled; `/status`
  (jobs, backup, AI models, quiet error log); AI gateway (`llm_gateway.py`: Gemini first for the reader and scoring);
  `tests/run_all.py` (17 suites) runs in GitHub Actions on every push; voice notes transcribed locally.
- ✅ **MCP**: Dictator reads all data (`linda_sql`, `linda_files`, `linda_recall`) and changes it only via `ask_linda`.

## 4. Open problems

| # | Problem | Impact | Next step |
|---|---|---|---|
| 1 | ✅ ~~Scheduler does not run in bot-only mode~~ **fixed 2026-12-12**: `telegram_bot.py run` starts it by default (`--no-scheduler` to skip); a file lock (`logs/.scheduler.lock`) lets only one process (bot or server.py) run it | | |
| 2 | 🔴 **Messages sent while the bot is offline are dropped.** `Telegram.listen()` → `skip_backlog()` jumps past every waiting update at start | A finance entry or task sent while the Mac slept is silently lost | Process the backlog (or only messages from the last N hours) and say "catching up on 3 messages" |
| 3 | ✅ ~~No automatic backups~~ **fixed 2026-12-22**: scheduler job `backup` (first chance after 03:00) zips a checked copy of `linda.db` + `data/` to iCloud Drive/Linda backups, keeps 7 daily + 4 weekly, Telegram alert if it fails; by hand `python -m linda.backup` (`list`) | | |
| 4 | 🔴 **Bot not installed as a service** | Does not come back after a crash or reboot; `logs/telegram_bot.log` stale since 19 Nov | `python telegram_bot.py install --awake` (inside the venv), after problem 1 is fixed |
| 5 | 🟡 Provider `gemini-1` reads `GEMINI_API_KEY_1`, but `.env` has `GEMINI_API_KEY` | That fallback is silently disabled | `key_env: GEMINI_API_KEY` in `config.yaml` |
| 6 | 🟡 Default `db_path` in `linda/config.py` is the repo-relative `linda.db`; finance merges a stray repo `linda.db` into the real DB at start | Any script/test using defaults writes to a repo DB that is then merged (happened 2026-11-24) | Default to `~/LindaData/linda.db`, or merge only with a confirmation |
| 7 | 🟡 Telegram ignores voice notes, photos and files (only text/caption reach the handler) | Can't dictate on the go or send a receipt | Voice note → Whisper/Gemini → same text path; photo of a receipt → finance entry |
| 8 | 🟡 A handler crash in Telegram only prints to the log | You get no answer and don't know it failed | Reply "something went wrong, saved nothing" + error id |
| 9 | 🟡 No health signal | Bot down or all providers rate-limited goes unnoticed | Daily heartbeat / `/status` command: uptime, providers resting, last scheduler run, DB size, last backup |
| 10 | 🟡 Free tiers: Groq 8K tokens/min, Gemini daily caps | 429s, slower fallbacks | Shorter prompts / smaller tool lists per message, or one paid key |
| 11 | 🟡 Local (Ollama) path has no `recall` and no loop; Gemini direct path is single-shot | Offline and fallback answers weaker, behave differently | One agent loop for every provider |
| 12 | 🟡 Logs never rotate; `[telegram] poll error` repeats every 5 s when offline | Log noise, growing file | `RotatingFileHandler`, back-off on poll errors |
| 13 | 🟡 Two `.env` files (`linda/.env` holds an extra secret and is not loaded anywhere) | Confusing; stale secret on disk | Merge into the root `.env`, delete `linda/.env` |
| 14 | 🟡 Not re-checked since November: same name overwrites a birthday; Whisper echo on speakers; Uzbek quality on small models | | Re-test; keep or close |

## 5. Roadmap

### P0: don't lose anything (this week)
1. Scheduler in bot mode (problem 1), then install the bot as a service (problem 4).
2. Process the Telegram backlog instead of skipping it (problem 2).
3. ✅ Daily DB backups with rotation (problem 3), done 2026-12-22.
4. Fix `gemini-1` key name and the default `db_path` (problems 5, 6).

### P1: more useful every day
1. Voice notes in Telegram (problem 7): the biggest everyday win, Whisper is already local.
2. Receipt photos → finance entries (Gemini vision reads amount, shop, date; asks before writing).
3. `/status` health command + error replies (problems 8, 9).
4. Weekly review with finance (`proactive.review_finance`) behind the PIN, and a monthly money summary.
5. Inline buttons for confirmations ("Merge into row 12? ✅ / ❌"), undo and task done, instead of typed replies.

### P2: smarter and cheaper
1. One agent loop for every provider, incl. Gemini direct and Ollama (problem 11).
2. Per-message tool selection to stay under Groq's token limit (problem 10).
3. Evaluation set: 30-50 real messages (EN/RU/UZ) with the expected tool, run before each change.
4. A single `tests/run_all.py` + a git pre-commit hook that runs it.

### P3: always there
1. Wake-word daemon for voice; menu-bar app; quiet hours.
2. Secrets into the macOS Keychain.
3. Plugin-style skills: one file per skill with schema, tier and handler.

### Next (decided with the user, not built yet)

- **Structured ideas / goals / projects / applications**: SQLite tables as the record, markdown files rendered from them
  (today the markdown is the record and readers parse it back). Needs a migration of the existing files: do it with the
  user awake, file by file, with undo.
- **Bot payments into the finance sheet** (idea of 22.12): which sheet (company?), gross or net of fees, UZS or USD, and
  whether each day's payments are written automatically or proposed for a "yes".
- **Email to application status** (Gmail read-only: interview / rejection emails -> "mark germany 5 interview 20.12?").
  Needs the Gmail connection authorised.
- **Bot off the Mac** (a small server or Railway): needs an account decision; the Mac keeps voice.
- **Finish the phd.py split**: the sheet, letters and Telegram parts into `linda/skills/applications/` too.

## 6. Rules for working on Linda

- Records live in the database, prose in Markdown; never keep one fact in two places without sync.
- Reads go through `recall` / `query_data`; writes go through a domain tool that enforces safety in code.
- Every write tool is idempotent: saying it twice must not save twice.
- No per-topic rules in the prompt. If the model errs, fix the tool, the data or the context.
- A new skill: one row in `linda/tools/registry.py` (`TABLE`), one handler, a tier in `linda/safety.py`, `CORE` if it works without Gemini.
- Never say "done" unless the action succeeded; tools return a status.
- Tests use temporary databases: always set `cfg["db_path"]` and `cfg["data_dir"]` to a temp folder.
- Run all test suites before committing; test changes in all three languages.

## 7. Changelog

- **2026-12-22 to 12-23**: group topics; jobs + Germany; letters, applied/results, prep sheets; one message path and a
  router with tests; AI gateway; /status, /ideas, /goals, /projects; voice notes; CI; backlog kept across restarts.

- **2026-12-12**: chess coach (`linda/skills/chess_coach.py`, `tests/chess_coach_test.py`); Telegram can now receive files (.pgn) and send photos. Later: speed filter, incremental sync, parallel analysis, fast/slow moves, weekly card, plain-word search, 5 new puzzles a day; the bot runs the scheduler by default.
- **2026-12-12** (review): re-analysis keeps puzzle ids; daily chess job never waits for a running sync; long chess lists fit one Telegram message; scheduled jobs in bot mode send what they would say to Telegram (the evening check-in was silent but swallowed the next message); coach's notes cached per set of games; 'help' no longer gives a puzzle hint; 'no new games' is one line.
- **2026-12-12**: all 7 test suites green again (stale expectations updated after the tier and guard changes);
  fixes: "... and send it" now sends after a confirmation, "send that" works in the fallback path, "done" after a
  practice plan only counts as the very next message; STT drops YouTube-outro hallucinations; `requirements.txt` rebuilt;
  `telegram_setup.py` restored; `check_setup.py` file list matches the package layout.
- **2026-12-05 to 12-11**: MCP server for Dictator; finance reads the sheets, LLM reads what keywords miss; clients steps.
- **2026-11-21 to 11-24**: package restructure (voice/memory/skills/business/channels); proactive messages; smart home;
  second brain; finance moved to `~/LindaData/linda.db`.
- **2026-11-06**: provider fallback chain; router guard; tasks, birthdays, songs, practice reworked; new UI; memory consolidation.
