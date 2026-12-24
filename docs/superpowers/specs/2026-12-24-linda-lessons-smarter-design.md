# Linda gets smarter day by day (lessons that improve)

Date: 2026-12-24 · Status: approved by the owner ("both, run with it") · Builds on `2026-12-24-linda-lessons-design.md`

## Intent

Lessons exist (nightly review → text lessons → used in prompts), but Linda never checks whether a lesson helped,
lessons only pile up, and nothing shows whether she is improving. The owner wants her to get smarter day by day,
measured both ways: **fewer corrections and undos**, and **doing new things well on her own**.

## Goals

- Every use of a lesson is linked to what happened next: corrected (an undo / "no, wrong" / a fix within 15 min of
  that message) or kept. The nightly review sees each lesson's results and rewrites or drops one that keeps getting
  corrected.
- A lesson kept 3+ times and never corrected is **trusted**: it ranks first when several match.
- Once a week (the Monday 00:15 run, reviewing Sunday) a **tidy-up** looks at all lessons with the real messages
  each one matched: merges near-copies, sharpens vague ones, adds the owner's real trigger words in every language he
  used, retires the ones that keep getting corrected. Up to 5 changes; one "🧹 Weekly tidy-up" report with one
  ↩️ Undo for the whole tidy-up.
- The Sunday weekly report gets a "🧠 Learning" line: corrections this week vs last, lessons (trusted), learned from
  successes this week, retired this week.

## Non-goals / anti-goals

Same as the lessons design: text only, the money/safety guard on everything written, ≤3 changes a night (≤5 in the
weekly tidy-up), everything undoable, `/lessons off` stops it all. A lesson is never retired or rewritten without
appearing in a report.

## Approaches

1. **Outcome tracking + weekly tidy-up + score (chosen).** Cheap bookkeeping during the day, the existing nightly
   call gets results, one extra AI call a week. Measurable.
2. Re-review every lesson every night: more AI calls on free models, churn, no measure. Rejected.
3. Embedding-based matching that "learns": heavier, opaque, and matching was not the problem. Rejected.

## Design (builder's calls marked)

- **Use log:** `block()` appends `{name, at, text[:200]}` to kv `lessons:used:<date>` (cap 200) when it counts a use.
- **Outcomes (nightly, before the review):** for the reviewed day, a use is *corrected* when a signal of that day
  has `at` within 15 min after the use's `at`, else *kept*. Totals go to kv `lessons:results` `{name: [kept,
  corrected]}`; per-day results go into the review prompt as "LESSON RESULTS YESTERDAY: name: used N, corrected M".
  The review prompt says: a lesson corrected after use → update or say it should go (`"action": "retire"` allowed
  in the nightly review too, counted in the 3).
- **Trusted:** kept ≥ 3 and corrected = 0. `relevant()` adds +5 to a trusted lesson's score. `/lessons` shows ⭐.
- **Retire:** moves the file to `lessons/archive/` (same as the 60-day archive); undo moves it back.
- **Weekly tidy-up (builder's call: when `job_day` is a Sunday):** snapshot all lesson files to
  `lessons/.snapshots/<date>/`; one AI call with every lesson, its results, and up to 5 messages it matched that
  week; actions `merge {from: [names], name, when, rule}`, `rewrite {name, when, rule}`, `retire {name}`; guard,
  ≤5; report with one `↩️ Undo tidy-up` (`ls:t:<date>`: restore the snapshot).
- **Score:** `lessons.week_line(agent, start, end) -> str` from the per-day signals, results and lesson files;
  added by `weekly_report.sections` as `("🧠 Learning", [line])` when there is anything to say.
- **Housekeeping:** signals and use logs older than 30 days are deleted by the nightly job.
