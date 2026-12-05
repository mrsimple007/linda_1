---
id: linda
name: Linda
summary: Linda's tasks, day summary, notes, birthdays, songs and practice on this Mac.
kind: mcp
command: /Users/bellissimopizza/NEWER_PROJECTS/linda/.venv/bin/python /Users/bellissimopizza/NEWER_PROJECTS/linda/linda_mcp.py
commands:
  myday: Use the Linda server's linda_recall with kind day and query today, then list what I did and what is still open.
  mytasks: Use the Linda server's task_list and show my open tasks with their dates.
  practice: Use the Linda server's song_suggest with focus {args} and tell me what to practice now.
---
<!-- Command names must not reuse Dictator's built-ins (tasks, recall, memory, ...): one clash and the whole file is
     ignored without an error in the Plugins list. -->


Linda is the user's own assistant. Use mcp__macmcp__list_mac_tools and mcp__macmcp__call_mac_tool with server `linda`.
Call linda_recall before answering about the user's day, tasks, notes, birthdays, songs or practice; kind day is
"what did I do today / yesterday". Results are the user's private data: never send them anywhere else.
Ask before adding, closing or changing anything. Linda has no tools here for finance, clients or deleting; tell the
user to do those in Telegram with Linda.
