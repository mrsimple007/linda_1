"""What went wrong lately, kept for /status (never pushed as a message: errors stay quiet unless you ask).

    health.record(agent, "letter", exc)     from anywhere that catches an error worth knowing about
    health.errors(agent)                     -> newest first: [{"at", "where", "error"}]"""
import datetime
import json

KEY, KEEP = "health:errors", 30
STARTED = datetime.datetime.now()


def record(agent, where, err):
    store = getattr(agent, "store", None)
    if store is None:
        return
    try:
        items = json.loads(store.get(KEY) or "[]")
    except ValueError:
        items = []
    items.insert(0, {"at": f"{datetime.datetime.now():%Y-%m-%d %H:%M}", "where": str(where)[:40],
                     "error": __import__("linda.util", fromlist=["redact"]).redact(
                         repr(err) if isinstance(err, BaseException) else str(err))[:300]})   # /status shows it
    try:
        store.set(KEY, json.dumps(items[:KEEP], ensure_ascii=False))
    except Exception as e:
        print("[health] could not record:", repr(e)[:100])


def errors(agent):
    try:
        return json.loads(agent.store.get(KEY) or "[]")
    except Exception:
        return []


def status_sections(agent):
    """The /status card: (title, sections)."""
    from linda.channels.telegram.telegram import esc
    now = datetime.datetime.now()
    up = now - STARTED
    secs = []
    secs.append(("🤖 Bot", [f"Running since {STARTED:%d %b %H:%M} ({up.days}d {up.seconds // 3600}h)"]))
    jobs = []
    store = agent.store
    for j in (agent.cfg.get("schedule") or []):
        if j.get("enabled") is False:
            continue
        last = store.get(f"job:{j['id']}") or "never"
        days = f" ({', '.join(j['days'])})" if j.get("days") else ""
        jobs.append(f"• {esc(j['id'])} at {j['at']}{days}: last {esc(last)}")
    secs.append(("⏰ Scheduled jobs", jobs or ["none"]))
    backup = store.get("backup:last")
    secs.append(("💾 Backup", [esc(backup) if backup else "no backup yet"]))
    provs = getattr(agent, "providers", None) or getattr(getattr(agent, "brain", None), "providers", None) or []
    lines = []
    for p in provs:
        rest = getattr(p, "cool_until", 0) - now.timestamp()
        lines.append(f"• {esc(p.name)}: " + (f"resting {int(rest // 60)} min {int(rest % 60)} s" if rest > 0 else "ready"))
    from linda import llm_gateway
    used = llm_gateway.stats_line()
    if used:
        lines.append(f"<i>Calls since start: {esc(used)}</i>")
    secs.append(("🧠 AI models", lines or ["none configured"]))
    errs = errors(agent)
    recent = [e for e in errs if e["at"] >= f"{now - datetime.timedelta(days=2):%Y-%m-%d %H:%M}"]
    secs.append((f"⚠️ Errors, last 2 days ({len(recent)})",
                 [f"• {esc(e['at'][5:])} {esc(e['where'])}: {esc(e['error'][:160])}" for e in recent[:8]] or ["none"]))
    return "Status", secs
