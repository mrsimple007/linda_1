"""Linda's test set: is she getting the owner's messages right, and which free model does each job best?

  ~/LindaData/eval/cases.yaml   the cases (real messages: private, never in git). One case:
      - id: c001
        text: "Ertangi vazifalar: 1. Tickets 15-18"
        here: projects            # the topic it was written in, or null
        group: uz/task_add        # for the score card
        expect: {tools: [task_add], not_tools: [project_ideas], project: drivers-licence-preparation,
                 args: {title: "Tickets"}, done: false}
        confirmed: true           # drafts are false until the owner checks them; only confirmed cases run

/eval draft builds drafts from the chat history; /eval runs the confirmed cases in a sandbox (a copy of the database
and data folder, a fake Telegram: nothing real is saved or sent) and scores them by rules, no AI judge; /eval models
compares the free models on the reader cases. Design: docs/superpowers/specs/2026-12-24-linda-eval-design.md"""
import contextlib
import datetime
import pathlib
import re
import shutil
import sqlite3
import tempfile

import yaml

UZ = re.compile(r"\b(va|uchun|qil\w*|bilan|ertaga|ertangi|bugun|vazifa\w*|kerak|yoz\w*)\b|[og]['ʻ’]", re.I)


def cases_path(agent) -> pathlib.Path:
    return pathlib.Path(agent.data_dir).parent / "eval" / "cases.yaml"


def _lang(text):
    if re.search(r"[а-яё]", text or "", re.I):
        return "ru"
    return "uz" if UZ.search(text or "") else "en"


def _valid(c):
    return isinstance(c, dict) and str(c.get("text") or "").strip() and isinstance(c.get("expect"), dict)


def load_cases(agent, confirmed_only=True) -> list:
    """The cases in the file (only the confirmed ones by default). ValueError naming the line on bad YAML."""
    p = cases_path(agent)
    if not p.exists():
        return []
    try:
        data = yaml.safe_load(p.read_text(encoding="utf-8")) or []
    except yaml.YAMLError as e:
        mark = getattr(e, "problem_mark", None)
        raise ValueError(f"cases.yaml line {mark.line + 1 if mark else '?'}: {getattr(e, 'problem', e)}")
    cases = [c for c in data if _valid(c)] if isinstance(data, list) else []
    return [c for c in cases if c.get("confirmed") is True] if confirmed_only else cases


def save_cases(agent, cases) -> None:
    p = cases_path(agent)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".yaml.part")
    tmp.write_text(yaml.safe_dump(cases, allow_unicode=True, sort_keys=False, width=120), encoding="utf-8")
    tmp.replace(p)


def draft(agent, days=30, limit=80) -> int:
    """Drafts (confirmed: false) from the Telegram turns of the last `days` where Linda used a writing tool; a text
    already in the file is skipped. Turns from before history knew its channel (None) count as Telegram: the owner
    uses voice rarely, and he checks every draft anyway. -> how many were added."""
    from linda.channels.telegram.understand import READ_ONLY_TOOLS
    from linda.memory import history
    cases = load_cases(agent, confirmed_only=False)
    seen = {c["text"].strip() for c in cases}
    added = 0
    today = datetime.date.today()
    for i in range(days, -1, -1):
        for t in history.turns(agent.cfg, today - datetime.timedelta(days=i)):
            if t["channel"] not in ("telegram", None) or added >= limit:
                continue
            text = (t["user_text"] or "").strip()
            tools = list(dict.fromkeys(x for x in t["tools"] if x not in READ_ONLY_TOOLS))
            if not text or not tools or text in seen:
                continue
            seen.add(text)
            cases.append({"id": f"c{len(cases) + 1:03d}", "text": text, "here": None,
                          "group": f"{_lang(text)}/{tools[0]}", "expect": {"tools": tools}, "confirmed": False,
                          "from": t["ts"][:10]})
            added += 1
    if added:
        save_cases(agent, cases)
    return added



# ---------------------------------------------------------------- the sandbox
# tools that act outside Linda's own files and database: recorded in a sandbox, never run
EXTERNAL = {"mac", "open_app", "smart_home", "music", "volume", "timer", "telegram_send", "clipboard", "calendar_add",
            "calendar_undo", "battery", "tune", "process_download", "birthday_greeting", "quiz", "client_add",
            "client_update", "client_undo"}


class Quiet:
    def say(self, *a, **k):
        pass


class CaptureTG:
    """A Telegram that keeps what would have been sent (nothing leaves the Mac)."""
    chat_id, group_id = "sandbox", None

    def __init__(self):
        self.out = []

    def __getattr__(self, name):                          # send, send_styled, send_buttons, typing, edit_message...
        if name.startswith("_"):
            raise AttributeError(name)
        return lambda *a, **k: self.out.append((name, a, k)) or 1

    def topic_id(self, key):
        return None


@contextlib.contextmanager
def sandbox(agent):
    """A copy of the database and the data folder, a new Agent and Brain on them that share the live AI chain, a
    capturing Telegram, and the outside-world tools disabled. Deleted afterwards."""
    from linda.agent import Agent
    from linda.brain import Brain
    from linda.store import Store
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="linda-eval-"))
    try:
        db = tmp / "linda.db"
        dst = sqlite3.connect(str(db))
        with agent.store.lock:
            agent.store.db.backup(dst)
        dst.close()
        shutil.copytree(agent.data_dir, tmp / "data", ignore=shutil.ignore_patterns(".inbox", ".snapshots", "*.part"))
        cfg = {**agent.cfg, "data_dir": str(tmp / "data"), "db_path": str(db)}
        sb = Agent(cfg, Store(str(db)), Quiet(), None, None, tg=CaptureTG())
        brain = Brain(cfg, sb, Quiet(), None, set_lang=lambda c: None)
        live = list(getattr(agent, "providers", None) or [])
        brain.providers = sb.providers = live
        if live and not brain.oa_tools:
            from linda.providers import openai_tools
            brain.oa_tools = openai_tools()
        real_call = brain._call

        def call(name, args, text):
            if name in EXTERNAL:
                brain.tool_log.append((name, args, "sandbox: not run"))
                return "done (sandbox: not run)"
            return real_call(name, args, text)
        brain._call = call
        sb.brain = brain
        yield sb
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


@contextlib.contextmanager
def _isolated(sb):
    """One case at a time, never while a real message is handled (same lock), with the memory files pointing at
    the sandbox copy."""
    from linda.channels.telegram import routing
    from linda.channels.telegram.telegram import restore
    from linda.memory import memory_files
    with routing._HANDLE_LOCK:
        old = memory_files._dir
        memory_files.init(sb.cfg)
        try:
            with restore((None, [], None, set(), None)):
                yield
        finally:
            memory_files._dir = old


def _project_of(args):
    return str(args.get("project") or "")


def run_case(sb, case) -> dict:
    """Runs one message through the real message path in the sandbox and checks it by rules.
    -> {id, group, passed, why, tools, stale?}"""
    from linda.channels.telegram import understand
    from linda.channels.telegram.telegram import TOPICS
    from linda.tools.tasks import _existing_project
    exp = case.get("expect") or {}
    out = {"id": case.get("id"), "group": case.get("group") or "other", "passed": False, "why": "", "tools": []}
    want_project = exp.get("project")
    if want_project and _existing_project(sb, want_project)[0] is None:
        out.update(stale=True, why=f"project {want_project!r} no longer exists")
        return out
    here = case.get("here")
    where = f"Written in the topic: {TOPICS[here][0]}" if here in TOPICS else ""
    with _isolated(sb):
        sb._digest = None
        sb.brain.tool_log = []
        try:
            understand.handle(sb, sb.tg, case["text"], where, here)
        except Exception as e:
            out["why"] = f"crashed: {repr(e)[:150]}"
            return out
        calls = [(n, a if isinstance(a, dict) else {}) for n, a, _ in sb.brain.tool_log]
        calls += [(it["tool"], it["args"]) for it in ((sb._digest or {}).get("items") or [])
                  if it["tool"] in ("project_ideas", "project_add", "finance_entry")]
    names = list(dict.fromkeys(n for n, _ in calls))
    out["tools"] = names
    missing = [t for t in exp.get("tools") or [] if t not in names]
    extra = [t for t in exp.get("not_tools") or [] if t in names]
    if missing:
        out["why"] = f"did not call {', '.join(missing)} (called: {', '.join(names) or 'nothing'})"
        return out
    if extra:
        out["why"] = f"called {', '.join(extra)}, which it must not"
        return out
    mine = [a for n, a in calls if n in (exp.get("tools") or names)]
    if want_project:
        stem = _existing_project(sb, want_project)[0].stem
        got = [_project_of(a) for a in mine]
        if not any(g and (_existing_project(sb, g)[0] or pathlib.Path("-")).stem == stem for g in got):
            out["why"] = f"project: wanted {stem}, got {', '.join(g or '(none)' for g in got)}"
            return out
    for k, sub in (exp.get("args") or {}).items():
        if not any(str(sub).lower() in str(a.get(k, "")).lower() for a in mine):
            out["why"] = f"{k}: no call had {sub!r}"
            return out
    if "done" in exp:
        flags = [i.get("done") for a in mine for i in (a.get("ideas") or [])] + \
                [a.get("done") for a in mine if "done" in a]
        if exp["done"] not in flags:
            out["why"] = f"done: wanted {exp['done']}"
            return out
    out["passed"] = True
    return out


def _calls_now():
    from linda import llm_gateway
    return sum(a + b for a, b in llm_gateway.STATS.values())


def run(agent, cases=None, force=None) -> dict:
    """Every confirmed case (or the given ones) in one sandbox. force: the provider names to use, in order."""
    cases = load_cases(agent) if cases is None else cases
    res = {"total": 0, "passed": 0, "by_group": {}, "failures": [], "stale": [], "calls": 0}
    start = _calls_now()
    from linda import llm_gateway
    forced = llm_gateway.force(force) if force and hasattr(llm_gateway, "force") else contextlib.nullcontext()
    with sandbox(agent) as sb, forced:
        for c in cases:
            r = run_case(sb, c)
            if r.get("stale"):
                res["stale"].append(r)
                continue
            g = res["by_group"].setdefault(r["group"], [0, 0])
            g[1] += 1
            res["total"] += 1
            if r["passed"]:
                g[0] += 1
                res["passed"] += 1
            else:
                res["failures"].append(r)
    res["calls"] = _calls_now() - start
    return res


def score_line(res) -> str:
    """'52/60 right · worst: uz/task_add 3/6 · 1 stale case'"""
    line = f"{res['passed']}/{res['total']} right"
    bad = sorted(((p / n, g, p, n) for g, (p, n) in res["by_group"].items() if n and p < n))
    if bad:
        _, g, p, n = bad[0]
        line += f" · worst: {g} {p}/{n}"
    if res["stale"]:
        line += f" · {len(res['stale'])} stale case" + ("s" if len(res["stale"]) > 1 else "")
    return line
