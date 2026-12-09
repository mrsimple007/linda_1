"""Linda's tools as an MCP server (stdio), for Telegram's Dictator or any MCP client (Claude Code, Claude Desktop).

    python linda_mcp.py            (Dictator starts it itself; see docs/dictator/linda.md)

READ everything, WRITE only through Linda:
- linda_sql: read-only SQL over linda.db (finance mirror of both Google Sheets refreshed first, tasks, songs,
  practice, birthdays, clients, chat history ...). Opened read-only; an authorizer allows SELECT only.
- linda_files: list / read the .md and .yaml files in Linda's data folder.
- ask_linda: any request, handled by Linda exactly like a Telegram message (finance entries with yes/no and
  add/new, clients, /commands, her brain, multi-turn), so her rules, undo and the sheet totals stay safe.
- the direct tools in EXPOSED (tasks, notes, birthdays, songs, practice, linda_recall).
Secrets never leave: client account passwords and client undo snapshots read as NULL, and "password: x" in any text
is masked. Finance reports through ask_linda still need the PIN; use linda_sql for money questions instead.

Linda is built once, like the Telegram bot, but with no speaker and no Telegram: a tool can't message you or speak.
What Linda would have said becomes the tool's result. Calls run one at a time (the agent is not thread-safe) and are
written to the audit log like any other action.
"""
import html as _html
import io
import json
import os
import re
import sqlite3
import sys
import threading
import time

# MCP speaks JSON-RPC on stdout; Linda prints logs everywhere. Keep the real stdout for the protocol and send
# everything else (Python prints and C-level writes alike) to stderr.
_PROTOCOL_FD = os.dup(1)
os.dup2(2, 1)
sys.stdout = sys.stderr

# tool -> what to tell the client. Linda's own descriptions and parameters are reused from tools/registry.py.
EXPOSED = (
    # tasks and the day
    "task_list", "task_add", "task_done", "log_progress", "plan",
    # notes
    "search_notes", "read_note", "save_note", "journal_add", "complete_goal",
    # birthdays
    "list_birthdays", "birthday_lookup", "add_birthday",
    # songs and practice
    "song_add", "song_status", "song_suggest", "practice_log",
)
DROP_PARAMS = {"telegram"}            # 'send it to Telegram' switches: there is no Telegram here
RECALL_KINDS = ["day", "tasks", "progress", "journal", "notes", "profile", "goals", "ideas", "decisions",
                "birthdays", "songs", "practice"]          # no 'conversations' / 'all': they can hold client or money talk
RECALL_TOOL = "linda_recall"
SQL_TOOL, FILES_TOOL, ASK_TOOL = "linda_sql", "linda_files", "ask_linda"
HIDDEN = {("client_accounts", "password"), ("client_log", "data")}   # read as NULL: other people's logins
SECRET_TEXT = re.compile(r"(?i)\b(pass(?:word)?|parol|пароль|pwd|pin)\b(\s*[:=\-–]?\s*)(\S+)")
MAX_ROWS, MAX_FILE = 200, 200_000
FILE_TYPES = (".md", ".yaml", ".yml", ".txt")


def _mask(v):
    return SECRET_TEXT.sub(lambda m: f"{m.group(1)}{m.group(2)}[hidden]", v) if isinstance(v, str) else v


def _plain(html):
    """Telegram HTML -> text for the MCP client."""
    t = re.sub(r"<br\s*/?>", "\n", str(html or ""))
    return _html.unescape(re.sub(r"<[^>]+>", "", t)).strip()


class _CaptureTG:
    """Stands in for the Telegram bot during ask_linda: records what Linda would send, sends nothing."""
    last_message_id = None

    def __init__(self):
        self.out = []

    def _add(self, *parts):
        text = "\n".join(p for p in parts if p)
        if text.strip():
            self.out.append(text.strip())
        return len(self.out)

    def send(self, text, *a, **k):
        return self._add(_plain(text))

    def send_html(self, body, plain=None):
        return self._add(_plain(body))

    def send_pretty(self, text, kind=None):
        return self._add(_plain(text))

    def send_widget(self, html_text, caption=""):
        return self._add(_plain(caption), _plain(html_text))

    def send_file(self, path, caption=""):
        return self._add(f"[file: {os.path.basename(str(path))}]", _plain(caption))

    def send_styled(self, title, sections=(), footer="", icon="", intro=""):
        lines = [f"{icon} {_plain(title)}".strip(), _plain(intro)]
        for head, items in sections or ():
            lines.append(_plain(head))
            lines += [_plain(i) for i in items]
        return self._add(*lines, _plain(footer))

    def __getattr__(self, name):            # typing, send_status, delete_message, delete_later, set_commands ...
        return lambda *a, **k: None


class _Collect:
    """Stands in for the speaker: keeps what Linda would say."""
    def __init__(self):
        self.lines = []

    def say(self, text, lang="en", **_):
        if str(text).strip():
            self.lines.append(str(text).strip())

    def stop(self):
        pass

    def is_speaking(self):
        return False

    def __getattr__(self, name):
        return lambda *a, **k: None


class LindaTools:
    def __init__(self, agent):
        self.agent, self._lock = agent, threading.Lock()
        from linda import tools
        from linda.providers import RECALL_DESC
        self.tools = tools
        self.recall_desc = RECALL_DESC
        import pathlib
        self.db_path = str(pathlib.Path(agent.cfg["db_path"]).expanduser())
        self.data_dir = agent.data_dir.resolve()
        self._synced = 0.0
        self.schema = self._schema()

    # ---------- read: SQL ----------
    def _schema(self):
        con = sqlite3.connect(f"file:{self.db_path}?mode=ro", uri=True)
        try:
            out = []
            for (t,) in con.execute("SELECT name FROM sqlite_master WHERE type IN ('table','view') AND name NOT LIKE "
                                    "'sqlite_%' ORDER BY type, name"):
                cols = [r[1] for r in con.execute(f"PRAGMA table_info('{t}')") if (t, r[1]) not in HIDDEN]
                out.append(f"{t}({', '.join(cols)})")
            return "; ".join(out)
        finally:
            con.close()

    @staticmethod
    def _auth(action, a1, a2, db, trigger):
        if action == sqlite3.SQLITE_READ:
            return sqlite3.SQLITE_IGNORE if (a1, a2) in HIDDEN else sqlite3.SQLITE_OK
        if action in (sqlite3.SQLITE_SELECT, sqlite3.SQLITE_FUNCTION, getattr(sqlite3, "SQLITE_RECURSIVE", -1)):
            return sqlite3.SQLITE_OK
        return sqlite3.SQLITE_DENY

    def sql(self, query):
        q = str(query or "").strip().rstrip(";").strip()
        if not re.match(r"(?is)^(select|with)\b", q) or ";" in q:
            return "error: one read-only SELECT (or WITH ... SELECT) statement only.", True
        if re.search(r"\bfinance\b|q_finance", q, re.I) and time.time() - self._synced > 60:
            svc = getattr(self.agent, "finance", None)
            if svc is not None:
                try:
                    print("[mcp] finance mirror:", svc.sync())
                    self._synced = time.time()
                except Exception as e:
                    print("[mcp] finance sync failed:", repr(e)[:150])
        con = sqlite3.connect(f"file:{self.db_path}?mode=ro", uri=True, timeout=5)
        started = time.time()
        try:
            con.set_authorizer(self._auth)
            con.set_progress_handler(lambda: 1 if time.time() - started > 10 else 0, 20_000)   # 10 s limit
            cur = con.execute(q)
            cols = [d[0] for d in cur.description or ()]
            rows = cur.fetchmany(MAX_ROWS + 1)
        except sqlite3.Error as e:
            return f"error: {e}. Tables: {self.schema}", True
        finally:
            con.close()
        more = len(rows) > MAX_ROWS
        data = [{c: _mask(v) for c, v in zip(cols, r)} for r in rows[:MAX_ROWS]]
        return json.dumps({"rows": data, "count": len(data), "truncated": more}, ensure_ascii=False, default=str), False

    # ---------- read: files ----------
    def files(self, action, path=""):
        root = self.data_dir
        if action == "list":
            out = [f"{p.relative_to(root)} ({p.stat().st_size} bytes)" for p in sorted(root.rglob("*"))
                   if p.is_file() and p.suffix.lower() in FILE_TYPES and not p.name.startswith(".")]
            return "\n".join(out) or "No files.", False
        if action != "read":
            return "error: action is list or read.", True
        target = (root / str(path or "")).resolve()
        if root not in target.parents or not target.is_file() or target.suffix.lower() not in FILE_TYPES:
            return "error: not a Linda data file. Use action list first.", True
        text = target.read_text(encoding="utf-8", errors="replace")
        cut = len(text) > MAX_FILE
        return _mask(text[:MAX_FILE]) + ("\n[... cut: file is longer]" if cut else ""), False

    def search(self, args):
        """search_notes for MCP: the matching excerpts with their file names, in well under a second. The client's
        model writes the answer (Linda's do_search_notes would first run a local model on them, 20-30 s)."""
        docs = self.agent.docs
        q = str(args.get("query") or "").strip()
        if not docs or not q:
            return "error: give a query." if not q else "No notes are indexed.", not q
        folder = args.get("source") if args.get("source") in getattr(docs, "folders", {}) else None
        hits = docs.search(q, self.agent.cfg["docs"]["top_k"], folder)
        if not hits:
            return "Nothing in the notes matches that.", False
        return "\n\n".join(f"[{os.path.basename(str(h.path))}]\n{_mask(h.text)}" for h in hits), False

    # ---------- ask Linda (write path) ----------
    def ask(self, message):
        from linda.channels.telegram import routing
        text = str(message or "").strip()
        if not text:
            return "error: message is empty.", True
        tg, old = _CaptureTG(), self.agent.tg
        self.agent.tg = tg
        try:
            routing._on_telegram_text(self.agent, tg, text)
        finally:
            self.agent.tg = old
        said = "\n".join(getattr(self.agent.speaker, "lines", []))
        return "\n\n".join(x for x in tg.out + [said] if x.strip()) or "Done (Linda sent no reply).", False

    def list(self):
        from linda.providers import _T
        out = []
        for name in EXPOSED:
            _, desc, params, required, _ = self.tools.SPEC[name]
            props = {k: {"type": _T[tp], "description": d} for k, (tp, d) in params.items() if k not in DROP_PARAMS}
            out.append((name, desc, {"type": "object", "properties": props,
                                     "required": [r for r in (required or []) if r not in DROP_PARAMS]}))
        out.append((RECALL_TOOL, "Read Linda's saved data (call it before answering about the user's day, tasks, "
                    "notes, birthdays, songs or practice). " + self.recall_desc.split(" kind: ")[0],
                    {"type": "object", "properties": {
                        "kind": {"type": "string", "enum": RECALL_KINDS,
                                 "description": "day = everything for one date (finished tasks, work log, practice, "
                                                "journal): use it for 'what did I do today / yesterday'"},
                        "query": {"type": "string", "description": "a date, names or topic words; may be empty"}},
                     "required": ["kind"]}))
        out.append((SQL_TOOL, "Read-only SQL (SQLite) over Linda's database: finance (both Google Sheets mirrored, "
                    "source='sheet'; sheet my_finance = personal, company = business; type income/expense; whole UZS), "
                    "tasks, songs, practice_logs, birthdays, clients and client_steps, history (past chats), and more. "
                    "For money totals count only rows where status='active' AND source='sheet' (the q_finance view "
                    "does this). One SELECT; at most 200 rows. Tables: " + self.schema,
                    {"type": "object", "properties": {"query": {"type": "string", "description": "one SELECT statement"}},
                     "required": ["query"]}))
        out.append((FILES_TOOL, "List or read Linda's own data files (.md notes: profile, goals, ideas, decisions, "
                    "journal, birthdays, projects; songs.yaml).",
                    {"type": "object", "properties": {
                        "action": {"type": "string", "enum": ["list", "read"]},
                        "path": {"type": "string", "description": "for read: a path exactly as list shows it"}},
                     "required": ["action"]}))
        out.append((ASK_TOOL, "Send a message to Linda herself, exactly as if the user wrote it to her in Telegram, and "
                    "get her reply. Use it for EVERY change (tasks, notes, finance entries like '-40 000 lunch' or "
                    "'+4 500 000 fee company', clients, songs, practice), for chess and quizzes, and to answer her "
                    "follow-up questions ('yes', 'add', 'new', 'undo'). Pass the user's words as they are. "
                    "Never send a PIN here; for money questions read linda_sql instead.",
                    {"type": "object", "properties": {"message": {"type": "string", "description": "the user's words"}},
                     "required": ["message"]}))
        return out

    def call(self, name, args):
        """-> (text, is_error)."""
        args = {k: v for k, v in (args or {}).items() if k not in DROP_PARAMS}
        if name not in EXPOSED and name not in (RECALL_TOOL, SQL_TOOL, FILES_TOOL, ASK_TOOL):
            return f"error: {name} is not available to this client.", True
        if name == SQL_TOOL:
            with self._lock:
                return self.sql(args.get("query"))
        if name == FILES_TOOL:
            return self.files(args.get("action"), args.get("path", ""))
        text = " ".join(str(v) for v in args.values() if v not in (None, ""))   # stands in for what the user said
        with self._lock:
            a = self.agent
            speaker, a.speaker = a.speaker, _Collect()
            try:
                if name == ASK_TOOL:
                    return self.ask(args.get("message"))
                if name == "search_notes":        # excerpts only: Linda's own answer step runs a local model (20-30 s)
                    return self.search(args)
                if name == RECALL_TOOL:
                    if args.get("kind") not in RECALL_KINDS:
                        return f"error: kind must be one of {', '.join(RECALL_KINDS)}.", True
                    from linda.memory.recall import recall_data
                    data = recall_data(a, args, text)
                    return (data if isinstance(data, str) else json.dumps(data, ensure_ascii=False, default=str)), False
                self.tools.execute(a, name, args, text)
                if a.pending_actions:             # it wants a spoken confirmation phrase: not from here
                    a.cancel_pending_actions("needs_confirmation_outside_mcp")
                    return ("error: this needs your confirmation. Do it in Telegram or by voice with Linda.", True)
                said = "\n".join(a.speaker.lines).strip()
                return said or "Done.", said.lower().startswith("error")
            except Exception as e:
                print(f"[mcp] {name} failed:", repr(e)[:200])
                return f"error: {type(e).__name__}: {str(e)[:200]}", True
            finally:
                a.speaker = speaker


def build_agent():
    """Linda as the Telegram bot builds her, minus Telegram, the microphone and the speaker."""
    from dotenv import load_dotenv
    import pathlib
    root = pathlib.Path(__file__).resolve().parents[2]
    os.chdir(root)
    load_dotenv(root / ".env")
    from linda.config import load
    from linda.memory import memory_files
    from linda.agent import Agent
    import server
    cfg = load()
    memory_files.init(cfg)
    cfg["calendar"]["enabled"] = False            # no Calendar permission prompts from a background process
    deps = server.build_deps(cfg)
    speaker = _Collect()

    def no_recorder(secs):
        raise RuntimeError("There is no microphone here.")
    agent = Agent(cfg, deps.store, speaker, deps.gemini, None, cal=None, tg=None, docs=deps.docs,
                  recorder=no_recorder)
    try:                                          # providers (Groq/Mistral/Gemini) some tools use, e.g. song titles
        from linda.brain import Brain
        agent.brain = Brain(cfg, agent, speaker, deps.gemini, set_lang=lambda code: None)
    except Exception as e:
        print("[mcp] Brain not started:", repr(e)[:120])
    try:                                          # finance entries / undo / mirror, as the Telegram bot sets them up
        from linda.business.finance import FinanceService
        from linda.business.finance_chat import FinanceChat
        from linda.business.finance_ask import DataAsk, DOMAINS
        from linda.channels.telegram.common import llm_text
        agent.finance = FinanceService.from_config(chooser=lambda system, user: llm_text(agent, system, user, temp=0))
        agent.finance_chat = FinanceChat(agent.finance)
        agent.data_ask = DataAsk(agent.finance.db_path, llm=lambda system, user: llm_text(agent, system, user, temp=0),
                                 domains=DOMAINS, llm_answer=True)
    except Exception as e:
        print("[mcp] finance disabled:", repr(e)[:150])
    return agent


async def serve(linda):
    import anyio
    import mcp.types as types
    from mcp.server.lowlevel import NotificationOptions, Server
    from mcp.server.models import InitializationOptions
    from mcp.server.stdio import stdio_server

    app = Server("linda")

    @app.list_tools()
    async def list_tools():
        return [types.Tool(name=n, description=d, inputSchema=s) for n, d, s in linda.list()]

    @app.call_tool()
    async def call_tool(name, arguments):
        text, err = await anyio.to_thread.run_sync(linda.call, name, arguments or {})
        if err:
            raise RuntimeError(text.removeprefix("error:").strip())    # the SDK turns this into isError=true
        return [types.TextContent(type="text", text=text)]

    out = anyio.wrap_file(io.TextIOWrapper(os.fdopen(_PROTOCOL_FD, "wb"), encoding="utf-8"))
    async with stdio_server(stdout=out) as (read, write):
        await app.run(read, write, InitializationOptions(
            server_name="linda", server_version="1.0",
            capabilities=app.get_capabilities(NotificationOptions(), {})))


def main():
    import anyio
    linda = LindaTools(build_agent())
    print(f"[mcp] Linda ready: {len(linda.list())} tools", file=sys.stderr)
    anyio.run(serve, linda)
