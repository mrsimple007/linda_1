# Linda's nightly save self-check

Date: 2026-12-24 · Status: approved by the owner ("start the nightly save self-check, run with it")

## Intent

Saving must be trustworthy. This week's real problems: the same plan saved twice, the same idea added again, tasks
that lost their project, plan tasks offered but never made, files left waiting for "which project?". Once a night
Linda checks what is saved, fixes what is certain, and asks one short message about the rest.

## Goals

- **Fixed silently (certain), with one ↩️ Undo for all of them:**
  - open tasks with the same title (after normalising) → the newer copy removed;
  - an open task without a project whose title names exactly one project → linked to it;
  - the same idea twice in a project's `## Ideas` (a ticked copy wins) → the extra line removed;
  - the same `### ` entry twice with the same text in a project file → the later copy removed.
- **Asked (not certain), one tap each:**
  - an open task without a project that fits exactly one project's log (shared words) → "Link 'X' to Y?";
  - a saved plan whose dated items were offered as tasks but never made (12-48 h old) → "Make N tasks from
    'title'?";
  - a file still waiting for "which project?" for over a day → "Drop it?" (it can be sent again).
- One message, only when there is something: "🧹 Daily check: fixed N · M questions", sent to the Tasks topic.
- A question answered or dismissed is never asked again.
- `/check` runs it now. Nightly at 00:45 (grace 11 h), after the lessons review.

## Non-goals / anti-goals

- No AI calls: every rule is deterministic, so it is free and never slowed by busy models.
- Never deletes a task that is done, never touches finance, never deletes a file other than a duplicate line/block
  or an abandoned inbox file the owner confirmed.
- Never a fix without Undo; never a message on a clean night.

## Approaches

1. **Deterministic nightly check, certain fixes + questions (chosen).**
2. AI review of the day's saves: costs calls, less predictable, the lessons review already reads the day.
3. Check at save time only: misses what was saved wrong before, and the duplicates come from different paths.

## Builder's calls

- Module `linda/skills/selfcheck.py`; button prefix `sc:`; kv `selfcheck:undo:<date>` (snapshot of changed task rows
  and file texts), `selfcheck:asked` (keys of questions already asked), `selfcheck:q:<id>` (a pending question).
