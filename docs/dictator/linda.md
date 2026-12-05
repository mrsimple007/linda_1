---
id: linda
name: Linda
summary: Linda on this Mac: read her notes, database and finance sheets; change things through Linda.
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
READ freely: linda_sql (read-only SQL over her database: finance from both Google Sheets, tasks, songs, practice,
birthdays, clients, past chats), linda_files (her .md notes and songs.yaml), linda_recall (kind day = "what did I do").
CHANGE only with ask_linda: pass the user's words as they are (tasks, notes, finance entries like "-40 000 lunch",
clients, songs, practice, chess, quizzes) and answer her follow-up questions through ask_linda too.
Never send a PIN to ask_linda; for money questions use linda_sql. Results are private: never send them anywhere else.
