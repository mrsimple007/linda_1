# Linda as a friend: follow-ups, celebrations, streaks, slumps

Date: 2026-12-24 · Status: approved by the owner ("go next", the fourth agreed step) · Free models only

## Intent

Linda already writes first (deadline reminders, 3-5 random check-ins about saved items, the Sunday review). What a
friend does that she doesn't: asks how yesterday's thing went, notices when he finished something, sees a streak
and cheers it, notices a project gone quiet and asks gently. One warm message a day at most, the most meaningful one.

## Goals

- **Follow-up:** an open task that was due yesterday → "How did <task> go?" with ✅ Done / 📅 Tomorrow.
- **Celebrate:** tasks finished in the last 24 h → name the one (or "N things done today") warmly.
- **Streak:** practice days in a row reaching 3, 7, 14, 21, 30, 50, 100 → cheer it.
- **Slump:** a project with progress in the last 60 days but none for 7-21 days → a gentle, specific question.
- One message a day at most, at 20:00 (grace 2 h), to the private chat; follow-up first, then streak/celebration,
  then slump. Nothing on a day with nothing meaningful. The same item never twice within 7 days, and never one the
  random check-ins mentioned in the last 3 days.
- The wording comes from one free-model call (1-2 sentences, friend tone, only the given facts); a fixed template
  when the AI is busy. `/friend` sends today's now; `/friend off|on`.

## Non-goals / anti-goals

- No guilt-tripping, no lists, no more than one message a day, nothing invented.
- No private data in the AI call beyond the item's own title and dates (scrubbed like the About me page).

## Approaches

1. **One daily pick from computed facts, AI only for wording (chosen):** predictable, cheap, never invents.
2. Let the AI read the day and decide: more natural, but costs a long call daily and can invent or nag.
3. More random check-ins: already exist; they lack the "what happened yesterday" and "you finished it" moments.

## Builder's calls

- Module `linda/skills/friend.py`; job `friend` 20:00 grace 2; buttons `fr:d:<task id>`, `fr:t:<task id>`; kv
  `friend:seen` {key: date}, `friend:off`.
