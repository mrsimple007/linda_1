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
# the only tools that run in a sandbox: they touch nothing but Linda's own files and database (copied). Every other
# tool (the lamp, the Mac, chess windows, Sheets, the web, any tool added later) is recorded, never run.
SAFE = {"task_add", "task_done", "task_list", "log_progress", "save_note", "journal_add", "save_reference",
        "remember", "remove_note", "read_note", "search_notes", "read_reference", "query_data", "add_birthday",
        "delete_birthday", "list_birthdays", "birthday_lookup", "practice_log", "practice_delete", "song_add",
        "song_status", "song_suggest", "log_driving", "complete_goal", "stats", "plan", "time"}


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
def sandbox(agent, force=None):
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
        if force:                                          # a model comparison: the chat loop uses only these too
            live = [p for n in force for p in live if getattr(p, "name", p) == n]
        brain.providers = sb.providers = live
        if live and not brain.oa_tools:
            from linda.providers import openai_tools
            brain.oa_tools = openai_tools()
        real_call = brain._call

        def call(name, args, text):
            if name not in SAFE:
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
    with routing._HANDLE_LOCK, memory_files.use(sb.data_dir):
        with restore((None, [], None, set(), None)):
            yield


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
        sb.brain.tool_log, sb.brain.history = [], []
        sb.pending_actions, sb.lang = [], "en"
        sb.quiz = sb.chess = None
        queued = len(sb.store.get("understand:queue") or "")
        try:
            understand.handle(sb, sb.tg, case["text"], where, here)
        except Exception as e:
            out["why"] = f"crashed: {repr(e)[:150]}"
            return out
        if len(sb.store.get("understand:queue") or "") > queued:
            sb.store.set("understand:queue", "[]")
            out.update(no_answer=True, why="no model answered (busy or rate-limited)")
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


REAL_WAIT_MAX_S = 600


def _yield_to_real():
    """Before each case: while a real message waits for its turn, the eval waits (real messages first)."""
    from linda.channels.telegram import routing
    t0 = __import__("time").time()
    while routing.REAL_WAITING.count() and __import__("time").time() - t0 < REAL_WAIT_MAX_S:
        __import__("time").sleep(0.2)


def _calls_now():
    from linda import llm_gateway
    return sum(a + b for a, b in llm_gateway.STATS.values())


def run(agent, cases=None, force=None) -> dict:
    """Every confirmed case (or the given ones) in one sandbox. force: the provider names to use, in order."""
    cases = load_cases(agent) if cases is None else cases
    res = {"total": 0, "passed": 0, "by_group": {}, "failures": [], "stale": [], "no_answer": [], "calls": 0}
    start = _calls_now()
    from linda import llm_gateway
    forced = llm_gateway.force(force) if force else contextlib.nullcontext()
    with sandbox(agent, force) as sb, forced:
        for c in cases:
            _yield_to_real()
            r = run_case(sb, c)
            if r.get("stale") or r.get("no_answer"):
                res["stale" if r.get("stale") else "no_answer"].append(r)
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
    if res.get("no_answer"):
        line += f" · {len(res['no_answer'])} not answered (busy)"
    return line


# ---------------------------------------------------------------- Telegram: /eval, /eval draft, /eval models
CALLS_PER_CASE = 2                                         # the reader, sometimes the agent loop: a rough estimate


def _spawn(fn):
    import threading
    threading.Thread(target=fn, daemon=True).start()


def _in_background(tg, fn):
    """Runs fn in a thread that sends where this message came from."""
    from linda.channels.telegram.telegram import restore, snapshot
    where = snapshot()

    def go():
        with restore(where):
            try:
                fn()
            except Exception as e:
                print("[eval] failed:", repr(e)[:200])
                tg.send(f"The test run failed: {repr(e)[:150]}")
    _spawn(go)


def _card(res) -> str:
    esc = lambda s: str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")  # noqa: E731
    lines = [f"🧪 Test set: {esc(score_line(res))} ({res['calls']} AI calls)"]
    for f in res["failures"][:5]:
        lines.append(f"• {esc(f['id'])} ({esc(f['group'])}): {esc(f['why'])}")
    for s in res["stale"][:3]:
        lines.append(f"• {esc(s['id'])}: stale, {esc(s['why'])}")
    return "\n".join(lines)


def _remember(agent, res):
    import json
    agent.store.set("eval:last", json.dumps({"date": str(datetime.date.today()), "line": score_line(res)}))


def command(agent, tg, rest="") -> None:
    arg = (rest or "").strip().lower()
    if arg == "draft":
        n = draft(agent)
        tg.send(f"Drafted {n} new case(s) in {cases_path(agent)}. Open it, fix 'expect' where Linda was wrong, set "
                "confirmed: true on each one you checked, then /eval.")
        return
    try:
        cases = load_cases(agent)
    except ValueError as e:
        tg.send(f"I can't read the test set: {e}. Fix that line in {cases_path(agent)}.")
        return
    if not cases:
        tg.send("No checked cases yet. /eval draft writes drafts from your recent messages; check them in "
                f"{cases_path(agent)} (confirmed: true), then /eval.")
        return
    if arg == "models":
        groups = model_groups(agent)
        warn = (" OpenRouter's free models allow about 50 requests a day: this uses some of them."
                if any(g[0].startswith("openrouter") for g in groups) else "")
        row = [("▶️ Compare", "ev:m")] + ([("▶️ Without OpenRouter", "ev:n")] if warn else [])
        tg.send_buttons(f"This compares {len(groups)} models on {len(cases)} cases: about "
                        f"{len(groups) * len(cases) * CALLS_PER_CASE} AI calls.{warn}", [row], here=True)
        return
    tg.send_buttons(f"This runs {len(cases)} cases in a sandbox (nothing real is saved): about "
                    f"{len(cases) * CALLS_PER_CASE} AI calls.", [[("▶️ Run", "ev:g")]], here=True)


def model_groups(agent, openrouter=True) -> list:
    """The free providers grouped by model (keys of one model together), in the configured order."""
    from linda.llm_gateway import _model
    groups = {}
    for p in getattr(agent, "providers", None) or []:
        if not openrouter and p.name.startswith("openrouter"):
            continue
        if getattr(p, "enabled", True):
            groups.setdefault(_model(p), []).append(p.name)
    return list(groups.values())


def compare(agent, cases=None, openrouter=True) -> list:
    """[(names, passed, total)] best first (ties keep the configured order)."""
    rows = []
    for names in model_groups(agent, openrouter):
        res = run(agent, cases, force=names)
        rows.append((names, res["passed"], res["total"]))
    return sorted(rows, key=lambda r: -(r[1] / r[2] if r[2] else 0))


def button(agent, tg, data, chat_id, message_id) -> str:
    import json
    act = data.split(":", 1)[1] if ":" in data else ""
    if act == "g":
        tg.edit_message(chat_id, message_id, "🧪 Running the test set… I'll send the score here.")

        def go():
            res = run(agent)
            _remember(agent, res)
            tg.send(_card(res))
        _in_background(tg, go)
        return "Running"
    if act in ("m", "n"):
        tg.edit_message(chat_id, message_id, "🧪 Comparing the models… I'll send the table here.")

        def go():
            rows = compare(agent, openrouter=act == "m")
            agent.store.set("eval:order", json.dumps([n for names, _, _ in rows for n in names]))
            lines = ["🧪 Models on your test set (best first):"]
            for i, (names, p, t) in enumerate(rows, 1):
                more = f" (+{len(names) - 1} key{'s' if len(names) > 2 else ''})" if len(names) > 1 else ""
                lines.append(f"{i}. {names[0]}{more} {p}/{t}")
            tg.send_buttons("\n".join(lines), [[("✅ Use this order", "ev:r")]], here=True)
        _in_background(tg, go)
        return "Comparing"
    if act == "r":
        from linda import llm_gateway
        order = json.loads(agent.store.get("eval:order") or "[]")
        if not order:
            tg.edit_message(chat_id, message_id, "Run /eval models first.")
            return "Nothing to apply"
        order = [n for n in order if not n.startswith("openrouter")] + [n for n in order if n.startswith("openrouter")]
        llm_gateway.set_route(agent, "reader", order)
        tg.edit_message(chat_id, message_id, "✅ The reader now tries: " + ", ".join(order)
                        + (" (OpenRouter last: its free limit is about 50 a day)" if any(
                            n.startswith("openrouter") for n in order) else ""))
        return "Applied"
    return ""


def job(agent) -> bool:
    """Sundays: the test set runs quietly; the weekly report shows its score."""
    try:
        cases = load_cases(agent)
    except ValueError as e:
        print("[eval] job:", e)
        return True
    if cases:
        _spawn(lambda: _remember(agent, run(agent, cases)))   # never blocks the scheduler (reminders, retries)
    return True


def week_line(agent) -> str:
    """'🧪 Test set: 52/60 right' when it ran in the last 8 days, else ''."""
    import json
    try:
        last = json.loads(agent.store.get("eval:last") or "{}")
        fresh = (datetime.date.today() - datetime.date.fromisoformat(last.get("date", ""))).days <= 8
    except (ValueError, TypeError):
        return ""
    return f"🧪 Test set: {last['line']}" if fresh and last.get("line") else ""
