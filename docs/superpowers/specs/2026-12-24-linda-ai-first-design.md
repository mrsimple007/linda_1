# Linda understands first: one AI call decides what every message is for

Date: 2026-12-24 · Status: approved by the owner ("run with it": "it should read, understand the whole context and
do the actions; we have AI for this")

## Intent

Messages were routed by a chain of hand-written rules; the AI only saw what the rules let through, and it could not
do applications (letters, packages, interview prep) at all. "Lets prep for 1 MSCA 233", a reply to the deadlines
card, became a task. A pasted ad became a client. Linda should read the whole message with its context and act.

## Design

- **One AI routing call** for every ordinary message, before the old rules. It sees: the message, the message he is
  replying to (the deadlines card: "1" = row 233), his last 3 turns, and the list of what Linda can do. It returns
  `{"route": ..., "target": ..., "say": ...}`:
  - `letter` (target: a sheet row like "233" / "norway 3", a link, or "pasted" for the ad in this message) →
    the letter + 📦 package flow; `interview_prep`; `applied`; `deadlines`;
  - `file` (save what the message holds: tasks, ideas, progress, notes, project plans) → the reader;
  - `chat` (a question, a request to a tool, small talk) → the agent loop with all its tools;
  - `client` (agency client details) → the clients flow;
  - `ask` (it cannot tell) → his short question with buttons, never a guess.
- **Exact rules stay only where exactness matters, and run first:** commands typed with "/", button taps, money
  entries and the PIN flow, answers to a question Linda just asked (yes / undo / which project / edit a lesson).
- **AI down or no answer:** the old chain runs, with the ad guard (an ad is never a client or a project file).
- **Ads he pasted are remembered** (`data/phd/ads/`), and a sheet row Linda cannot read (EURAXESS) uses the
  pasted ad that matches its title instead of asking again.
- The call uses the fast route (Groq first, short prompt, JSON); every decision is logged as `[ai-route]`.

## Non-goals / anti-goals

- No action that spends money, sends email or deletes without the existing confirmations.
- No second AI call for messages the AI already routed to `file` or `chat` (they go straight there).
