"""Long texts: read the whole message once, save every item where it belongs, answer it, undo per item.

Flow (Telegram): routing joins the parts Telegram splits a long message into -> is_long() -> handle():
  1. plan:  one LLM call lists every item as a tool call (task_add, log_progress, save_note, journal_add,
            save_reference, client_add, finance_entry, ...) plus the questions the text asks;
  2. save:  each item runs through the normal tool (brain._call); a Recorder notes exactly what it changed
            (lines added to Linda's files, rows in linda.db, client log entries, finance entries);
  3. answer: a read-only agent loop answers the questions from stored data and adds 2-4 lines of advice;
  4. reply:  numbered list of what went where + "undo 3" / "undo all".
Company finance entries still wait for "yes" (FinanceChat). Amounts always come from the user's own text.
"""
from __future__ import annotations

import datetime
import difflib
import json
import re
import threading
import time
from pathlib import Path

LONG_CHARS, LONG_LINES = 700, 8
MIN_CHARS = 20                                   # 2+ lines and at least this long -> the long-message reader
_MONEY_LINE = re.compile(r"^\s*[•*]?\s*[+\-\u2212\u2013\u2014]?\s*\d")   # "-83000 taxi", "83000 taxi"
UNDO_TTL = 48 * 3600
TOOLS = ("task_add", "task_done", "log_progress", "save_note", "journal_add", "save_reference", "remember",
         "add_birthday", "song_add", "practice_log", "client_add", "client_update")
TABLES = ("tasks", "task_times", "notes", "birthdays", "practice_logs", "songs", "song_meta")
TEXT_EXT = {".md", ".yaml", ".yml", ".txt"}
UNDO_CMD = re.compile(r"^\s*(?:undo|bekor qil\w*|qaytar\w*|отмени\w*)\s+"
                      r"(?P<what>all|everything|hammasi\w*|barchasi\w*|вс[её]|(?:\d+[\s,]*(?:and|va|и)?\s*)+)\s*[.!]?\s*$",
                      re.I)
ICONS = {"task_add": "➕", "task_done": "☑️", "log_progress": "🛠", "save_note": "📌", "journal_add": "📓",
         "save_reference": "📚", "remember": "📝", "add_birthday": "🎂", "song_add": "🎵", "practice_log": "🎹",
         "client_add": "🧑‍🎓", "client_update": "🧑‍🎓", "finance_entry": "💰"}

PLAN_SYSTEM = (
    "You file ONE long message from the user into their personal assistant's memory. Read ALL of it (English, "
    "Russian, Uzbek, often mixed) and list EVERY separate thing worth keeping, in the order it appears, as tool calls. "
    "Tools (name: what it is for; args):\n{tools}\n"
    "- finance_entry: money the user spent or received, with the amount they wrote. args: {{\"entry\": \"-83000 "
    "taxi\"}}: - for spending, + for money received, the amount exactly as written, a few words of what it was, and "
    "the word company at the end only if the user says it is for the company/business sheet.\n"
    "Rules: one item per separate thing, never merge two to-dos or two facts. A line listing several to-dos with "
    "commas or 'and' is several tasks; keep its shared prefix in each title (\"Claude - a, b, c\" -> \"Claude - a\", "
    "\"Claude - b\", \"Claude - c\"). A weekday word (dushanba, seshanba, chorshanba, payshanba, juma, shanba, "
    "yakshanba; понедельник ... воскресенье; Monday ... Sunday) sets due to that day, the next one from Today. Set due "
    "ONLY when the message names a day or date for that item; otherwise leave due out. If the message is a plan for "
    "the week (in any words or language), set week_plan true: its undated tasks get the end of the week. Keep the user's own words, do not "
    "translate. Use the exact ids / project names / client names from CONTEXT. A finished thing that matches an open "
    "task -> task_done with its id; finished work with no task -> log_progress. A plan for a later day -> task_add with "
    "the real date in due. Lasting facts about the user -> save_note file=profile; goals -> goals; ideas -> ideas; "
    "decisions -> decisions; feelings and reflections -> journal_add; a long outline, list or schedule to keep as it "
    "is -> save_reference with the full text. A QUESTION is not an item: put it in questions. Skip greetings and "
    "chit-chat. Never invent anything that is not in the message.\n"
    'Return ONLY JSON: {{"items": [{{"tool": "task_add", "args": {{"title": "Call Aziz", "due": "2026-12-21"}}, '
    '"label": "Call Aziz tomorrow"}}], "questions": ["..."], "week_plan": false}}. label = a few words for the user, in their language.'
)

ANSWER_RULES = (
    "The user sent a long message. Everything worth keeping from it is ALREADY saved (listed below): do not save, "
    "add or change anything. Answer every question in it from their stored data (call recall when you need it). "
    "Then give 2-4 short lines of advice: what stands out, anything that clashes with their goals or open tasks, "
    "and the next concrete step. Write in the language of their message, plain sentences, no list of what was saved."
)


# ------------------------------------------------------------------ detection
_WEEKLY = re.compile(r"\b(weekly\s+plan|plan\s+for\s+(the|this)\s+week|this\s+week'?s?\s+(plan|tasks|goals)|"
                     r"week(ly)?\s+goals|haftalik|bu\s+hafta|shu\s+hafta|hafta\s+uchun|"
                     r"на\s+(эту\s+)?неделю|недельн\w*|план\s+на\s+неделю)\b", re.I)


def week_end(today=None):
    """The deadline of a weekly plan: this Sunday (written on a Sunday: next Sunday)."""
    today = today or datetime.date.today()
    return today + datetime.timedelta(days=(6 - today.weekday()) or 7)


def week_deadline(text: str, today=None):
    """A heading that plainly says 'Weekly plan' -> week_end(); None otherwise. Only a backup for the reader's own
    week_plan answer (a small fallback model sometimes forgets it)."""
    head = "\n".join((text or "").strip().splitlines()[:2])
    return week_end(today) if _WEEKLY.search(head) else None


def is_long(text: str) -> bool:
    t = (text or "").strip()
    if not t or t.startswith("/"):
        return False
    if len(t) >= LONG_CHARS:
        return True
    lines = [x for x in t.splitlines() if x.strip()]
    if len(lines) < 2 or len(t) < MIN_CHARS:
        return False                     # one line ("call Aziz tomorrow") stays a chat command
    if all(_MONEY_LINE.match(x) for x in lines):
        return False                     # "-83000 taxi / -12000 coffee": the finance path takes it
    return True                          # 2+ lines: the reader (an LLM) decides what is in it, not a word list


# ------------------------------------------------------------------ recording what each item changed
class Recorder:
    """Snapshots Linda's text files and the small memory tables; diff() says what one item added or changed."""

    def __init__(self, agent):
        self.agent = agent
        self.root = Path(agent.data_dir)
        self.files = {}                                    # path -> (mtime_ns, size, text)
        for p in self._paths():
            self.files[p] = self._read(p)
        self.rows = self._rows()

    def _paths(self):
        if not self.root.is_dir():
            return []
        return [p for p in self.root.rglob("*") if p.is_file() and p.suffix.lower() in TEXT_EXT
                and p.name != "tasks.md"]                  # tasks.md is rebuilt from the tasks table

    @staticmethod
    def _read(p):
        st = p.stat()
        return (st.st_mtime_ns, st.st_size, p.read_text(encoding="utf-8", errors="ignore"))

    def _rows(self):
        st, out = self.agent.store, {}
        with st.lock:
            for t in TABLES:
                try:
                    cur = st.db.execute(f"SELECT rowid, * FROM {t}")
                    out[t] = {r[0]: tuple(r[1:]) for r in cur.fetchall()}
                except Exception:
                    continue
        return out

    def step(self):
        """What changed since the last step: {'files': {path: (added, removed)}, 'rows': {...}}."""
        files = {}
        for p in self._paths():
            st = p.stat()
            old = self.files.get(p)
            if old and old[0] == st.st_mtime_ns and old[1] == st.st_size:
                continue
            new = self._read(p)
            a, b = (old[2] if old else "").splitlines(), new[2].splitlines()
            added, removed = [], []
            for op in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
                if op[0] in ("insert", "replace"):
                    added += b[op[3]:op[4]]
                if op[0] in ("delete", "replace"):
                    removed += a[op[1]:op[2]]
            if added or removed:
                files[str(p)] = {"added": added, "removed": removed, "new_file": old is None}
            self.files[p] = new
        rows_now, rows = self._rows(), {}
        for t, now in rows_now.items():
            before = self.rows.get(t, {})
            ins = {k: v for k, v in now.items() if k not in before}
            chg = {k: (before[k], v) for k, v in now.items() if k in before and before[k] != v}
            if ins or chg:
                rows[t] = {"inserted": ins, "changed": chg}
        self.rows = rows_now
        return {"files": files, "rows": rows}


def _undo_changes(agent, ch) -> list:
    """Reverse one item's changes. Returns problems (things it could not put back)."""
    problems = []
    for path, d in ch.get("files", {}).items():
        p = Path(path)
        if not p.exists():
            continue
        lines = p.read_text(encoding="utf-8", errors="ignore").splitlines()
        for line in reversed(d["added"]):
            for i in range(len(lines) - 1, -1, -1):        # the newest copy of that line
                if lines[i] == line:
                    del lines[i]
                    break
        body = "\n".join(lines).strip()
        if d.get("new_file") and (not body or re.fullmatch(r"#[^\n]*", body)):
            p.unlink()                                     # the item created this file: nothing else is in it
        else:
            p.write_text("\n".join(lines) + "\n", encoding="utf-8")
        if d["removed"]:
            problems.append(f"{p.name}: lines it removed are not put back")
        _reindex(agent, p)
    st = agent.store
    with st.lock:
        for t, d in ch.get("rows", {}).items():
            cols = [r[1] for r in st.db.execute(f"PRAGMA table_info({t})")]
            for rowid, vals in d["inserted"].items():
                st.db.execute(f"DELETE FROM {t} WHERE rowid=?", (int(rowid),))
            for rowid, (old, new) in d["changed"].items():
                st.db.execute(f"UPDATE {t} SET {', '.join(f'{c}=?' for c in cols)} WHERE rowid=?",
                              list(old) + [int(rowid)])
        st.db.commit()
    if "tasks" in ch.get("rows", {}):
        try:
            from linda.tools.tasks import sync_tasks_md
            sync_tasks_md(agent)
        except Exception as e:
            problems.append(f"tasks.md not rebuilt: {e}")
    return problems


def _reindex(agent, p):
    docs = getattr(agent, "docs", None)
    kind = {"journal": "journal", "notes": "notes", "projects": "projects"}.get(p.parent.name)
    if docs and kind and p.exists():
        threading.Thread(target=lambda: _safe(docs.index_file, p, kind), daemon=True).start()


def _safe(fn, *a):
    try:
        fn(*a)
    except Exception as e:
        print("[digest index]", repr(e)[:120])


# ------------------------------------------------------------------ plan
def _context(agent) -> str:
    from linda.tools.tasks import open_tasks_text
    import datetime
    parts = [f"Today: {datetime.date.today()} ({datetime.date.today():%A}); end of this week: {week_end()}",
             f"Open tasks: {open_tasks_text(agent)}"]
    proj = Path(agent.data_dir) / "projects"
    if proj.is_dir():
        parts.append("Projects: " + ", ".join(sorted(p.stem for p in proj.glob("*.md"))[:60]))
    try:
        names = [r[0] for r in agent.store.db.execute("SELECT name FROM clients ORDER BY rowid DESC LIMIT 80")]
        if names:
            parts.append("Clients: " + ", ".join(names))
    except Exception:
        pass
    return "\n".join(parts)


def _tool_lines() -> str:
    from linda.tools.registry import SPEC
    out = []
    for name in TOOLS:
        spec = SPEC.get(name)
        if not spec:
            continue
        params = spec[2] if len(spec) > 2 and isinstance(spec[2], dict) else {}
        args = ", ".join(f"{k} ({d[1] if isinstance(d, tuple) else d})" for k, d in params.items() if k != "telegram")
        out.append(f"- {name}: {spec[1][:300]} args: {args or 'none'}")
    return "\n".join(out)


def plan(agent, text, llm) -> dict | None:
    from linda.business.finance import llm_json
    obj = llm_json(llm, PLAN_SYSTEM.format(tools=_tool_lines()), f"CONTEXT:\n{_context(agent)}\n\nMESSAGE:\n{text}")
    if not obj or not isinstance(obj.get("items"), list):
        return None
    from linda.tools.registry import SPEC
    items = []
    for it in obj["items"][:40]:
        if not isinstance(it, dict):
            continue
        tool, args = it.get("tool"), it.get("args") if isinstance(it.get("args"), dict) else {}
        if tool == "finance_entry":
            entry = str(args.get("entry") or "").strip()
            if not entry or not _amount_in(entry, text):
                continue                                   # an amount the user never wrote: never written
            args = {"entry": entry}
        elif tool in TOOLS and tool in SPEC:
            allowed = set(SPEC[tool][2] or {}) if len(SPEC[tool]) > 2 and isinstance(SPEC[tool][2], dict) else set()
            args = {k: v for k, v in args.items() if k in allowed and k != "telegram"}
        else:
            continue
        label = str(it.get("label") or "").strip()[:120] or _guess_label(tool, args)
        items.append({"tool": tool, "args": args, "label": label})
    qs = [str(q).strip() for q in (obj.get("questions") or []) if str(q).strip()][:10]
    return {"items": items, "questions": qs, "week_plan": obj.get("week_plan") is True}


_NUM = re.compile(r"(?<![\d.,])(\d{1,3}(?:[ \u00a0\u202f.,]\d{3})+|\d+(?:[.,]\d+)?)\s*"
                  r"(mlrd|mln|million|млн|ming|тыс|k)?(?![a-zа-я])", re.I)
_MULT = {"mlrd": 10**9, "mln": 10**6, "million": 10**6, "млн": 10**6, "ming": 1000, "тыс": 1000, "k": 1000}


def _values(text) -> set:
    """Every amount written in the text, as a number: '83 000' -> 83000, '1.2 mln' -> 1200000, '40k' -> 40000."""
    out = set()
    for num, mult in _NUM.findall(text or ""):
        if re.fullmatch(r"\d{1,3}(?:[ \u00a0\u202f.,]\d{3})+", num):
            v = float(re.sub(r"\D", "", num))
        else:
            v = float(num.replace(",", "."))
        out.add(round(v * _MULT.get(mult.lower(), 1)) if mult else round(v))
    return out


def _amount_in(entry, text) -> bool:
    """The planner's amount must be one the user actually wrote."""
    got = _values(re.sub(r"^\s*[+\-\u2212\u2013\u2014]\s*", "", entry))
    return bool(got) and next(iter(sorted(got, reverse=True))) in _values(text)


def _guess_label(tool, args):
    for k in ("title", "text", "entry", "topic", "name", "details", "project"):
        if args.get(k):
            return str(args[k]).splitlines()[0][:80]
    return tool


# ------------------------------------------------------------------ save
def _finance(agent, entry, held):
    """One money line. Company entries are held for one 'yes'; a guessed row match becomes its own row."""
    svc = getattr(agent, "finance", None)
    if svc is None:
        return "error: finance is not set up", None
    from linda.business.finance import FinanceError, ParseError, fmt_amount
    entry = re.sub(r"\s+(company|kompaniya|компания)\s*$", r"\n\1", entry.strip(), flags=re.I)  # the sheet word
    try:
        tx = svc.parse(entry)
        if svc.needs_confirmation(tx):
            held.append(tx)
            return f"{tx.sheet}: waits for your yes ({fmt_amount(tx.amount)} {tx.description})", None
        tx = svc.add(tx, source="digest")
        note = ""
        if tx.ask:
            looked = tx.ask
            tx.ask = None
            tx = svc.add(tx, source="digest", merge=False)
            note = f" (own row; it looked like “{looked}”)"
        return f"{tx.sheet} row {tx.row}: {fmt_amount(tx.amount)} {tx.description}{note}", tx.db_id
    except (ParseError, FinanceError) as e:
        return f"error: {e}", None


def _client_log_id(agent):
    try:
        r = agent.store.db.execute("SELECT max(id) FROM client_log").fetchone()
        return r[0] or 0
    except Exception:
        return 0


def save(agent, brain, text, items):
    rec, held = Recorder(agent), []
    for it in items:
        c0 = _client_log_id(agent)
        if it["tool"] == "finance_entry":
            it["result"], it["finance_id"] = _finance(agent, it["args"]["entry"], held)
        else:
            it["result"] = brain._call(it["tool"], it["args"], text) or "done"
        it["changes"] = rec.step()
        it["client_logs"] = _client_log_id(agent) - c0
        it["ok"] = not str(it["result"]).lower().startswith("error") and (
            bool(it.get("finance_id")) or it["client_logs"] > 0 or bool(it["changes"]["files"])
            or bool(it["changes"]["rows"]) or "waits for your yes" in str(it["result"]))
    return held


def undo(agent, which) -> list:
    """which: 'all' or a list of 1-based numbers. Returns reply lines."""
    batch = getattr(agent, "_digest", None)
    if not batch or time.time() - batch["ts"] > UNDO_TTL:
        return ["Nothing from a long message to undo (it is kept for 48 hours)."]
    items = batch["items"]
    nums = list(range(1, len(items) + 1)) if which == "all" else which
    out = []
    for n in sorted(set(nums), reverse=True):              # newest first, so client/finance undo stays in order
        if not 1 <= n <= len(items):
            out.append(f"{n}: there is no item {n}.")
            continue
        it = items[n - 1]
        if it.get("undone"):
            out.append(f"{n}: already undone.")
            continue
        if not it.get("ok"):
            out.append(f"{n}: nothing was saved for it.")
            continue
        problems = []
        try:
            if it.get("finance_id"):
                agent.finance.undo_last(db_id=it["finance_id"])
            if it.get("client_logs"):
                from linda.business.clients import service
                for _ in range(it["client_logs"]):
                    service(agent).undo_last()
            problems = _undo_changes(agent, it.get("changes") or {})
        except Exception as e:
            out.append(f"{n}: ⚠️ could not undo: {e}")
            continue
        it["undone"] = True
        out.append(f"{n}: ↩️ {it['label']}" + (f" ({'; '.join(problems)})" if problems else ""))
    return list(reversed(out))


# ------------------------------------------------------------------ Telegram
def handle(agent, tg, text) -> bool:
    """True when the long message was handled here; False = let the normal flow take it (LLM down, nothing found)."""
    brain = getattr(agent, "brain", None)
    if brain is None or not getattr(brain, "providers", None):
        return False
    from linda.channels.telegram.common import llm_text
    from linda.channels.telegram.news import muted
    from linda.channels.telegram.telegram import esc
    from linda.memory import reference
    p = plan(agent, text, lambda s, u: llm_text(agent, s, u, temp=0))
    if p is None or (not p["items"] and not p["questions"]):
        return False
    print(f"[digest] {len(p['items'])} items, {len(p['questions'])} questions")
    week = week_end() if p.get("week_plan") else week_deadline(text)
    if week:                                             # a weekly plan: its tasks are due this Sunday
        for it in p["items"]:
            due = str(it["args"].get("due") or "")[:10]
            if it["tool"] == "task_add" and (not due or due <= str(datetime.date.today())):
                it["args"]["due"] = str(week)            # models like to put "today" on undated items
    brain.tool_log = []
    agent.card_sent = False
    with muted(agent, text):
        held = save(agent, brain, text, p["items"])
    if held:
        fc = getattr(agent, "finance_chat", None)
        if fc is not None:
            fc.pending = (held, fc.clock() + 600)            # one "yes" writes them all
    agent._digest = {"ts": time.time(), "items": p["items"]}

    answer = ""
    saved_list = "\n".join(f"- {it['label']}" for it in p["items"] if it.get("ok")) or "(nothing)"
    qs = "\n".join(f"- {q}" for q in p["questions"]) or "(no direct questions)"
    try:
        with muted(agent, text) as mute:
            brain.read_only, brain.extra_rules = True, ANSWER_RULES
            try:
                ok = brain._agent_loop(f"SAVED:\n{saved_list}\n\nQUESTIONS:\n{qs}\n\nMESSAGE:\n{text[:8000]}")
            finally:
                brain.read_only, brain.extra_rules = False, ""
            answer = " ".join(mute.lines).strip() if ok else ""
    except Exception as e:
        print("[digest answer]", repr(e)[:200])

    lines = []
    for i, it in enumerate(p["items"], 1):
        icon = ICONS.get(it["tool"], "•")
        where = reference.where_saved(agent, it["tool"], it["args"]) if it["tool"] != "finance_entry" else ""
        if it.get("ok"):
            tail = f" <i>({esc(where)})</i>" if where else ""
            if it["tool"] == "finance_entry":
                tail = f" <i>({esc(str(it['result']))})</i>"
            lines.append(f"{i}. {icon} {esc(it['label'])}{tail}")
        else:
            lines.append(f"{i}. ⚠️ {esc(it['label'])}: not saved ({esc(str(it['result'])[:120])})")
    footer = "Reply undo 3 (or undo 2 5, undo all) to take items back."
    if held:
        footer = f"Company entries ({len(held)}) wait: reply yes to write them, no to drop them.\n" + footer
    from linda.channels.telegram.telegram import items_topic, topic
    saved = [(it["tool"], it.get("args") or {}) for it in p["items"] if it.get("ok")]
    with topic(tg, items_topic(saved or [(it["tool"], it.get("args") or {}) for it in p["items"]])):
        tg.send_styled("Read your message", [(f"Saved {sum(1 for it in p['items'] if it.get('ok'))} "
                                               f"of {len(p['items'])}", lines)] if lines else [],
                       footer=footer, icon="🧾", intro=answer or ("Nothing to answer." if not lines else ""))
    try:
        from linda.memory import history
        history.log_turn(agent.cfg, text, getattr(agent, "lang", "en"), [it["tool"] for it in p["items"]],
                         (answer + " | " + "; ".join(it["label"] for it in p["items"]))[:2000], channel="telegram")
        history.reindex(agent)
    except Exception as e:
        print("[digest history]", repr(e)[:150])
    return True


def undo_command(text):
    """'undo 3', 'undo 2 5', 'undo all' -> 'all' | [numbers] | None."""
    m = UNDO_CMD.match(text or "")
    if not m:
        return None
    w = m.group("what").lower()
    if not re.search(r"\d", w):
        return "all"
    return [int(n) for n in re.findall(r"\d+", w)]


# ------------------------------------------------------------------ Telegram splits long messages: join the parts
SPLIT_AT = 3500          # Telegram cuts at 4096 characters; a part this long is probably not the last one
_join = {"parts": [], "timer": None}
_join_lock = threading.Lock()


def join_parts(text, deliver, wait=4.0):
    """Buffers parts of a split message. Returns the text to handle now, or None (buffered; deliver(full) is
    called later from a timer if no further part arrives)."""
    with _join_lock:
        if _join["timer"]:
            _join["timer"].cancel()
            _join["timer"] = None
        if len(text) >= SPLIT_AT:
            _join["parts"].append(text)

            def flush():
                with _join_lock:
                    full, _join["parts"], _join["timer"] = "\n".join(_join["parts"]), [], None
                if full:
                    deliver(full)
            _join["timer"] = threading.Timer(wait, flush)
            _join["timer"].daemon = True
            _join["timer"].start()
            return None
        if _join["parts"]:
            full, _join["parts"] = "\n".join(_join["parts"] + [text]), []
            return full
        return text
