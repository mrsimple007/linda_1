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
