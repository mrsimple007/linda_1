# Linda's "About me" page

Date: 2026-12-24 · Status: approved by the owner ("start the About me page, run with it") · Free models only

## Intent

Linda should understand the owner like a friend who knows him: who he is, his people, his projects and where they
stand, how he writes, what matters this month. Today that knowledge is scattered (profile.md, goals.md, ideas.md,
projects/*.md, the chat history) and mostly never reaches the AI: the profile/goals/ideas block is only sent when the
chat loop runs in "think" mode, and the reader never gets it.

## Goals

- `~/LindaData/data/about_me.md`: one short page (≤ 1500 characters), sections **Who I am**, **People** (by role,
  no names, no contact details), **Projects now** (name + where it stands), **How I write** (languages, his words:
  "vojdenie", "qildim"…), **This month**.
- Rebuilt every Sunday at 21:30 (after the 19:00 weekly review) by one AI call from: profile.md, open goals, idea
  titles, each project's name and last 2 progress lines, the last 14 days of his Telegram messages (his words only),
  the lessons' rules, the current page (his own edits are kept: lines ending with "(mine)" are never changed).
- Sent into every AI call that reads his messages: the agent loop (every provider, both prompt modes), Gemini
  streaming, the reader, the project-file reader.
- A Telegram report after each rebuild: "🪪 About you, updated" + what changed in short, ↩️ Undo (previous
  version), and `/about` shows it, `/about update` rebuilds now, `/about off|on`.

## Non-goals / anti-goals

- No contact details, ID numbers, card numbers, money amounts or other people's names on the page: a scrubber
  removes phone numbers, emails, 5+ digit numbers and long digit runs before saving, and the prompt forbids them.
- The page is never longer than 1500 characters (prompt bloat on small models).
- Nothing is invented: the prompt says "only what the sources show".
- A bad rebuild never replaces a good page silently: it is shown, and undoable.

## Approaches

1. **Weekly AI summary into one page (chosen):** one call a week, small, readable, editable.
2. Send all raw files every time: 22 KB per call on free models: too big, slower, worse answers.
3. Retrieval of matching snippets per message: already partly exists (`recall`); misses the "who he is" picture.

## Builder's calls

- Module `linda/skills/about.py`; job id `about`, Sundays 21:30, grace 12 h.
- Prompt slot: the same mechanism as lessons (`brain` adds it to the system prompt for every provider; the reader
  and project-file reader append it).
- Undo keeps one previous version (`about_me.prev.md`).
