"""Linda's nightly save self-check: is what she saved right? No AI: every rule is certain or it asks.

Fixed (one ↩️ Undo for all): open tasks saved twice; a task without a project whose title names exactly one; the same
idea twice in a project (a ticked copy wins); the same '### ' entry twice in a project file.
Asked (one tap each): a task without a project that fits one project's log; a plan whose dated items were offered as
tasks but never made; a file still waiting for "which project?". A question is asked once.
Design: docs/superpowers/specs/2026-12-24-linda-selfcheck-design.md"""
import datetime
import hashlib
import json
import pathlib
import re
import time


# ---------------------------------------------------------------- certain fixes
def _projects_dir(agent):
    return pathlib.Path(agent.data_dir) / "projects"


def _stem(agent, project):
    from linda.tools.tasks import _existing_project
    p, _ = _existing_project(agent, project) if project else (None, "")
    return p.stem if p else ""


def _fix_tasks(agent, snap, fixed):
    from linda.tools.tasks import _existing_project, _norm, _projects_named
    rows = agent.store.q("SELECT id, title, due, priority, project, status, created, done_ts FROM tasks "
                         "WHERE status='open' ORDER BY id")
    groups = {}
    for r in rows:
        groups.setdefault(_norm(r[1]).rstrip(" ."), []).append(r)
    for same in groups.values():
        kept = []
        for r in same:
            s = _stem(agent, r[4])
            twin = next((k for k in kept if not s or not k[1] or s == k[1]), None)
            if twin is None:
                kept.append((r, s))
                continue
            agent.store.x("DELETE FROM tasks WHERE id=? AND status='open'", (r[0],))
            snap["deleted"].append(list(r))
            fixed.append(f"removed a second copy of the task “{r[1]}”")
    for r in agent.store.q("SELECT id, title, project FROM tasks WHERE status='open' AND (project='' OR project IS NULL)"):
        named = _projects_named(agent, r[1])
        if len(named) == 1:
            _, name = _existing_project(agent, named[0])
            agent.store.x("UPDATE tasks SET project=? WHERE id=?", (name or named[0], r[0]))
            snap["relinked"].append([r[0], r[2] or ""])
            fixed.append(f"linked “{r[1]}” to {named[0]}")
    if snap["deleted"] or snap["relinked"]:
        from linda.tools.tasks import sync_tasks_md
        sync_tasks_md(agent)


def _fix_ideas(text, fixed, stem):
    from linda.skills.digest import IDEA_LINE, _idea_key
    lines = text.split("\n")
    if "## Ideas" not in lines:
        return text
    start = lines.index("## Ideas")
    end = next((i for i in range(start + 1, len(lines)) if lines[i].startswith("## ")), len(lines))
    seen = {}
    for i in range(start + 1, end):
        m = IDEA_LINE.match(lines[i])
        if m:
            seen.setdefault(_idea_key(m.group(2)), []).append(i)
    drop = set()
    for idx in seen.values():
        if len(idx) < 2:
            continue
        keep = next((i for i in idx if lines[i].startswith("- [x]")), idx[0])
        drop |= {i for i in idx if i != keep}
        fixed.append(f"removed a duplicate idea in {stem}: “{IDEA_LINE.match(lines[keep]).group(2)[:60]}”")
    return "\n".join(l for i, l in enumerate(lines) if i not in drop)


def _fix_blocks(text, fixed, stem):
    parts = re.split(r"(?m)^(?=### )", text)
    out, seen = [], set()
    for p in parts:
        key = p.strip()
        if p.startswith("### ") and key in seen:
            fixed.append(f"removed a second copy of “{p.splitlines()[0][4:60]}” in {stem}")
            continue
        seen.add(key)
        out.append(p)
    return "".join(out)


def fix(agent, today) -> dict:
    """The certain fixes, all at once. -> {"fixed": [what was done], "undo_id": "" when nothing}"""
    snap, fixed = {"deleted": [], "relinked": [], "files": {}}, []
    _fix_tasks(agent, snap, fixed)
    d = _projects_dir(agent)
    for f in sorted(d.glob("*.md")) if d.is_dir() else []:
        before = f.read_text(encoding="utf-8")
        after = _fix_blocks(_fix_ideas(before, fixed, f.stem), fixed, f.stem)
        if after != before:
            f.write_text(after, encoding="utf-8")
            snap["files"][str(f)] = [before, hashlib.sha1(after.encode()).hexdigest()]
    if not fixed:
        return {"fixed": [], "undo_id": ""}
    uid = f"{today}-{int(time.time()) % 100000}"
    agent.store.set(f"selfcheck:undo:{uid}", json.dumps(snap, ensure_ascii=False))
    print(f"[selfcheck] fixed {len(fixed)}: {fixed[:5]}")
    return {"fixed": fixed, "undo_id": uid}


def undo(agent, undo_id) -> str:
    """Everything that fix put right goes back -> "ok" | "partly" (a file changed since is left as it is) | "nothing"."""
    raw = agent.store.get(f"selfcheck:undo:{undo_id}")
    if not raw:
        return "nothing"
    snap, skipped = json.loads(raw), 0
    for row in snap["deleted"]:
        if not agent.store.q("SELECT 1 FROM tasks WHERE id=?", (row[0],)):
            agent.store.x("INSERT INTO tasks(id, title, due, priority, project, status, created, done_ts) "
                          "VALUES (?,?,?,?,?,?,?,?)", tuple(row))
    for tid, old in snap["relinked"]:
        agent.store.x("UPDATE tasks SET project=? WHERE id=?", (old, tid))
    for path, (before, after_hash) in snap["files"].items():
        p = pathlib.Path(path)
        if p.exists() and hashlib.sha1(p.read_text(encoding="utf-8").encode()).hexdigest() == after_hash:
            p.write_text(before, encoding="utf-8")
        else:
            skipped += 1                                   # he changed it since: his version stays
    if snap["deleted"] or snap["relinked"]:
        from linda.tools.tasks import sync_tasks_md
        sync_tasks_md(agent)
    agent.store.set(f"selfcheck:undo:{undo_id}", "")
    return "partly" if skipped else "ok"


# ---------------------------------------------------------------- questions (one tap each, asked once)
PLAN_MIN_S, PLAN_MAX_S, INBOX_S = 12 * 3600, 48 * 3600, 86400


def _asked(agent):
    try:
        return set(json.loads(agent.store.get("selfcheck:asked") or "[]"))
    except ValueError:
        return set()


def _q(agent, qid):
    try:
        return json.loads(agent.store.get(f"selfcheck:q:{qid}") or "null")
    except ValueError:
        return None


def _esc(s):
    return str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def questions(agent, now) -> list:
    """What is not certain, not asked before: [{key, kind, text, yes, ...}]."""
    from linda.tools.tasks import _belongs, _existing_project
    asked, out = _asked(agent), []
    d = _projects_dir(agent)
    stems = [p.stem for p in sorted(d.glob("*.md"))
             if p.stem.lower() not in ("readme", "general")] if d.is_dir() else []
    for tid, title in agent.store.q("SELECT id, title FROM tasks WHERE status='open' AND (project='' OR project IS NULL)"):
        fits = [s for s in stems if _belongs(agent, s, title)]
        if len(fits) == 1:
            out.append({"key": f"link:{tid}:{fits[0]}", "kind": "link", "task": tid, "project": fits[0],
                        "text": f"Link the task “{title}” to {fits[0]}?", "yes": "Link"})
    for (k,) in agent.store.q("SELECT k FROM kv WHERE k LIKE 'pf:%' AND k NOT LIKE 'pf:seen:%' AND k != 'pf:await'"):
        meta = _q_meta(agent, k)
        if not meta:
            continue
        rid, age = k[3:], now - float(meta.get("at") or 0)
        tasks = (meta.get("a") or {}).get("tasks") or []
        if meta.get("saved") and tasks and meta.get("tasks_made") is None and PLAN_MIN_S <= age <= PLAN_MAX_S:
            out.append({"key": f"plan:{rid}", "kind": "plan", "rid": rid,
                        "text": f"Make {len(tasks)} tasks from “{(meta.get('a') or {}).get('title', 'the plan')}” "
                                f"({meta['saved']['stem']})?", "yes": f"Make {len(tasks)} tasks"})
        inbox = d / ".inbox" / rid
        if not meta.get("saved") and inbox.exists() and now - inbox.stat().st_mtime > INBOX_S:
            out.append({"key": f"inbox:{rid}", "kind": "inbox", "rid": rid,
                        "text": f"The file “{meta.get('name', rid)}” is still waiting for a project. Drop it? (you "
                                "can send it again)", "yes": "Drop it"})
    return [q for q in out if q["key"] not in asked]


def _q_meta(agent, key):
    try:
        v = agent.store.get(key)
        return json.loads(v) if v and v != "null" else None
    except ValueError:
        return None


def run(agent, tg, now=None) -> bool:
    """The check: fixes, questions, one message (in Tasks). False when there was nothing (no message)."""
    now = now or time.time()
    r = fix(agent, datetime.date.fromtimestamp(now))
    qs = questions(agent, now)
    if not r["fixed"] and not qs:
        return False
    asked = _asked(agent)
    rows = []
    for i, q in enumerate(qs):
        qid = f"{int(now) % 1000000}{i}"
        agent.store.set(f"selfcheck:q:{qid}", json.dumps(q, ensure_ascii=False))
        asked.add(q["key"])
        rows.append([(f"✅ {q['yes']}", f"sc:y:{qid}"), ("✖", f"sc:n:{qid}")])
    agent.store.set("selfcheck:asked", json.dumps(sorted(asked)[-500:]))
    head = "🧹 Daily check: " + " · ".join(x for x in (f"fixed {len(r['fixed'])}" if r["fixed"] else "",
                                                       f"{len(qs)} question{'s' if len(qs) != 1 else ''}" if qs else "")
                                         if x)
    lines = [head] + [f"• {_esc(x)}" for x in r["fixed"][:8]] + [f"❓ {_esc(q['text'])}" for q in qs]
    if r["undo_id"]:
        rows.append([("↩️ Undo fixes", f"sc:u:{r['undo_id']}")])
    text = "\n".join(lines)
    from linda.channels.telegram.telegram import topic
    with topic(tg, "tasks"):
        mid = tg.send_buttons(text, rows, here=True)
    if mid:
        agent.store.set(f"selfcheck:card:{mid}", json.dumps({"text": text, "rows": rows}, ensure_ascii=False))
    return True


def _answer(agent, q):
    """Does what a ✅ asks. -> one line for the card."""
    if q["kind"] == "link":
        from linda.tools.tasks import _existing_project, sync_tasks_md
        _, name = _existing_project(agent, q["project"])
        agent.store.x("UPDATE tasks SET project=? WHERE id=? AND status='open'", (name or q["project"], q["task"]))
        sync_tasks_md(agent)
        return f"linked to {q['project']}"
    if q["kind"] == "plan":
        from linda.skills.project_files import make_tasks
        meta = _q_meta(agent, f"pf:{q['rid']}")
        if not meta or meta.get("tasks_made") is not None:
            return "those tasks were already made"
        made = make_tasks(agent, meta["a"]["tasks"], meta["saved"]["stem"])
        meta["tasks_made"] = made
        agent.store.set(f"pf:{q['rid']}", json.dumps(meta, ensure_ascii=False))
        return f"{len(made)} tasks made"
    if q["kind"] == "inbox":
        (_projects_dir(agent) / ".inbox" / q["rid"]).unlink(missing_ok=True)
        agent.store.set(f"pf:{q['rid']}", "null")
        return "dropped"
    return "done"


def button(agent, tg, data, chat_id, message_id) -> str:
    parts = data.split(":", 2)
    if len(parts) < 3:
        return ""
    _, act, ref = parts
    if act == "u":
        res = undo(agent, ref)
        tg.edit_message(chat_id, message_id, {"ok": "↩️ The fixes are undone.",
                                              "partly": "↩️ Undone, except files you changed since (kept as they are).",
                                              "nothing": "These fixes were already undone."}[res])
        return "Undone"
    q = _q(agent, ref)
    if not q:
        return "Already answered"
    note = _answer(agent, q) if act == "y" else "skipped"
    agent.store.set(f"selfcheck:q:{ref}", "")
    try:
        card = json.loads(agent.store.get(f"selfcheck:card:{message_id}") or "null")
    except ValueError:
        card = None
    if card:
        card["rows"] = [r for r in card["rows"] if not any(ref in d for _, d in r)]
        card["text"] = card["text"].replace(f"❓ {_esc(q['text'])}", f"✓ {_esc(q['text'])} — {note}")
        agent.store.set(f"selfcheck:card:{message_id}", json.dumps(card, ensure_ascii=False))
        tg.edit_message(chat_id, message_id, card["text"], card["rows"])
    return note[:60]


def command(agent, tg, rest="") -> None:
    """/check: the self-check now."""
    if not run(agent, tg):
        tg.send("🧹 Everything saved looks right: no duplicates, no tasks to link, nothing waiting.")


def job(agent) -> bool:
    tg = getattr(agent, "tg", None)
    if tg is not None:
        run(agent, tg)
    return True
