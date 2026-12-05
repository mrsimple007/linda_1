"""Linda's tools as an MCP server (stdio), for Telegram's Dictator or any MCP client (Claude Code, Claude Desktop).

    python linda_mcp.py            (Dictator starts it itself; see docs/dictator/linda.md)

Only the tools in EXPOSED are offered: tasks and the day summary, notes, birthdays, songs and practice. Finance,
clients, sending messages, Mac control and anything that deletes are NOT exposed: what a tool returns goes to the
client's AI model, and deleting needs a spoken confirmation phrase that an MCP client can't give.

Linda is built once, like the Telegram bot, but with no speaker and no Telegram: a tool can't message you or speak.
What Linda would have said becomes the tool's result. Calls run one at a time (the agent is not thread-safe) and are
written to the audit log like any other action.
"""
import io
import json
import os
import sys
import threading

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
        return out

    def call(self, name, args):
        """-> (text, is_error)."""
        args = {k: v for k, v in (args or {}).items() if k not in DROP_PARAMS}
        if name != RECALL_TOOL and name not in EXPOSED:
            return f"error: {name} is not available to this client.", True
        text = " ".join(str(v) for v in args.values() if v not in (None, ""))   # stands in for what the user said
        with self._lock:
            a = self.agent
            speaker, a.speaker = a.speaker, _Collect()
            try:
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
    print(f"[mcp] Linda ready: {len(EXPOSED) + 1} tools", file=sys.stderr)
    anyio.run(serve, linda)
