"""Linda's nightly save self-check: is what she saved right? Every fix is certain or it asks; a "link this task to
that project?" question is asked only when the words fit AND one short AI yes/no agrees (no AI: not asked).

Fixed (one ↩️ Undo for all): open tasks saved twice; a task without a project whose title names exactly one; the same
idea twice in a project (a ticked copy wins); the same '### ' entry twice in a project file.
Asked (one tap each, at most MAX_Q a night): a task without a project that fits one project's log; a plan whose dated
items were offered as tasks but never made (or declined); a file still waiting for "which project?". Asked once.
What the owner undid is never fixed again (kv selfcheck:keep).
Design: docs/superpowers/specs/2026-12-24-linda-selfcheck-design.md"""
import datetime
import hashlib
import json
import pathlib
import re
import time

LINK_AI = None                     # tests set a fake: LINK_AI(agent, title, stem, log) -> True / False
MAX_Q = 8                          # questions in one night's card; the rest wait for the next nights
PLAN_MIN_S, PLAN_MAX_S, INBOX_S = 12 * 3600, 48 * 3600, 86400


def _projects_dir(agent):
    return pathlib.Path(agent.data_dir) / "projects"


def _stem(agent, project):
    from linda.tools.tasks import _existing_project, _norm
    if not project:
        return ""
    p, _ = _existing_project(agent, project)
    return p.stem if p else "?" + _norm(project)          # a project without a file still differs from another


def _kv_json(agent, key, default):
    try:
        v = json.loads(agent.store.get(key) or "null")
    except (ValueError, TypeError):
        v = None
    return default if v is None else v


def _keep(agent):
    return set(_kv_json(agent, "selfcheck:keep", []))


def _sha(text):
    return hashlib.sha1(text.encode()).hexdigest()[:12]


# ---------------------------------------------------------------- certain fixes
def _fix_tasks(agent, snap, fixed, keep):
    from linda.tools.tasks import _existing_project, _norm, _projects_named
    rows = agent.store.q("SELECT id, title, due, priority, project, status, created, done_ts FROM tasks "
                         "WHERE status='open' ORDER BY id")
    groups = {}
    for r in rows:
        key = _norm(r[1]).rstrip(" .")
        if key and f"task:{key}" not in keep:              # emoji-only titles: no key, never "duplicates"
            groups.setdefault(key, []).append(r)
    for key, same in groups.items():
        kept = []
        for r in same:
            s = _stem(agent, r[4])
            if not any(not s or not k or s == k for k in kept):
                kept.append(s)
                continue
            agent.store.x("DELETE FROM tasks WHERE id=? AND status='open'", (r[0],))
            snap["deleted"].append(list(r))
            snap["keys"].append(f"task:{key}")
            fixed.append(f"removed a second copy of the task “{r[1]}”")
    for r in agent.store.q("SELECT id, title, project FROM tasks WHERE status='open' AND (project='' OR project IS NULL)"):
        if f"link:{r[0]}" in keep:
            continue
        named = _projects_named(agent, r[1])
        if len(named) == 1:
            _, name = _existing_project(agent, named[0])
            new = name or named[0]
            agent.store.x("UPDATE tasks SET project=? WHERE id=?", (new, r[0]))
            snap["relinked"].append([r[0], r[2] or "", new])
            snap["keys"].append(f"link:{r[0]}")
            fixed.append(f"linked “{r[1]}” to {named[0]}")


def _fix_ideas(text, fixed, stem, keep, keys):
    from linda.skills.digest import IDEA_LINE, _idea_key
    lines = text.split("\n")
    if "## Ideas" not in lines:
        return text
    start = lines.index("## Ideas")
    end = next((i for i in range(start + 1, len(lines)) if lines[i].startswith("## ")), len(lines))
    seen = {}
    for i in range(start + 1, end):
        m = IDEA_LINE.match(lines[i])
        if m and _idea_key(m.group(2)):
            seen.setdefault(_idea_key(m.group(2)), []).append(i)
    drop = set()
    for ikey, idx in seen.items():
        if len(idx) < 2 or f"idea:{stem}:{ikey}" in keep:
            continue
        keep_i = next((i for i in idx if lines[i].startswith("- [x]")), idx[0])
        drop |= {i for i in idx if i != keep_i}
        keys.append(f"idea:{stem}:{ikey}")
        fixed.append(f"removed a duplicate idea in {stem}: “{IDEA_LINE.match(lines[keep_i]).group(2)[:60]}”")
    return "\n".join(l for i, l in enumerate(lines) if i not in drop)


def _fix_blocks(text, fixed, stem, keep, keys):
    parts = re.split(r"(?m)^(?=### )", text)
    out, seen = [], set()
    for p in parts:
        key = p.strip()
        if p.startswith("### ") and key in seen and f"block:{stem}:{_sha(key)}" not in keep:
            keys.append(f"block:{stem}:{_sha(key)}")
            fixed.append(f"removed a second copy of “{p.splitlines()[0][4:60]}” in {stem}")
            continue
        seen.add(key)
        out.append(p)
    return "".join(out)


def fix(agent, today) -> dict:
    """The certain fixes. -> {"fixed": [what was done], "undo_id": "" when nothing}. The undo record is saved even
    when something fails half-way, so whatever was done can be undone."""
    snap, fixed, keep = {"deleted": [], "relinked": [], "files": {}, "keys": []}, [], _keep(agent)
    uid = f"{today}-{int(time.time() * 1000) % 10 ** 8}"
    try:
        _fix_tasks(agent, snap, fixed, keep)
        d = _projects_dir(agent)
        for f in sorted(d.glob("*.md")) if d.is_dir() else []:
            before = f.read_text(encoding="utf-8")
            after = _fix_blocks(_fix_ideas(before, fixed, f.stem, keep, snap["keys"]), fixed, f.stem, keep,
                                snap["keys"])
            if after != before:
                f.write_text(after, encoding="utf-8")
                snap["files"][str(f)] = [before, hashlib.sha1(after.encode()).hexdigest()]
    finally:
        if fixed:
            agent.store.set(f"selfcheck:undo:{uid}", json.dumps(snap, ensure_ascii=False))
            if snap["deleted"] or snap["relinked"]:
                from linda.tools.tasks import sync_tasks_md
                sync_tasks_md(agent)
    if not fixed:
        return {"fixed": [], "undo_id": ""}
    print(f"[selfcheck] fixed {len(fixed)}: {fixed[:5]}")
    return {"fixed": fixed, "undo_id": uid}


def undo(agent, undo_id, remember=True) -> str:
    """Everything that fix put right goes back, and (remember) is never fixed again -> "ok" | "partly" (a file or
    task changed since is left as it is) | "nothing"."""
    raw = agent.store.get(f"selfcheck:undo:{undo_id}")
    if not raw:
        return "nothing"
    snap, skipped = json.loads(raw), 0
    for row in snap["deleted"]:
        if agent.store.q("SELECT 1 FROM tasks WHERE id=?", (row[0],)):     # its id went to a newer task
            agent.store.x("INSERT INTO tasks(title, due, priority, project, status, created, done_ts) "
                          "VALUES (?,?,?,?,?,?,?)", tuple(row[1:]))
        else:
            agent.store.x("INSERT INTO tasks(id, title, due, priority, project, status, created, done_ts) "
                          "VALUES (?,?,?,?,?,?,?,?)", tuple(row))
    for tid, old, new in snap["relinked"]:
        agent.store.x("UPDATE tasks SET project=? WHERE id=? AND project=?", (old, tid, new))   # his later choice stays
    for path, (before, after_hash) in snap["files"].items():
        p = pathlib.Path(path)
        if p.exists() and hashlib.sha1(p.read_text(encoding="utf-8").encode()).hexdigest() == after_hash:
            p.write_text(before, encoding="utf-8")
        else:
            skipped += 1                                   # he changed it since: his version stays
    if snap["deleted"] or snap["relinked"]:
        from linda.tools.tasks import sync_tasks_md
        sync_tasks_md(agent)
    if remember:                                           # he said no to these fixes: never again
        agent.store.set("selfcheck:keep", json.dumps(sorted(_keep(agent) | set(snap.get("keys") or []))))
    agent.store.set(f"selfcheck:undo:{undo_id}", "")
    return "partly" if skipped else "ok"


# ---------------------------------------------------------------- questions (one tap each, asked once)
def _asked(agent):
    return set(_kv_json(agent, "selfcheck:asked", []))


def _q(agent, qid):
    return _kv_json(agent, f"selfcheck:q:{qid}", None)


def _esc(s):
    return str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _own_words(agent, stem):
    """The words of the project's OWN log: its dated progress lines and ideas, not plans or files pasted into the
    project (a long content plan matches almost anything)."""
    from linda.tools.tasks import _existing_project, _norm
    p, _ = _existing_project(agent, stem)
    if p is None:
        return None
    own = " ".join(l for l in p.read_text(encoding="utf-8", errors="ignore").splitlines()
                   if re.match(r"- (\d{4}-\d\d-\d\d ·|\[[ x]\] )", l))
    return set(_norm(own).split())


def _fits(agent, stem, title, others=None):
    """The task fits the project's own log: half of the title's words (at least one), short ones like 'PhD'
    included, and only words no other project's log has count ('positions' in Linda's log never pulls 'PhD - apply
    2 positions' there; 'exam' in two logs decides nothing). others: {stem: words} of the other projects."""
    from linda.tools.tasks import _GENERIC, _norm
    own = _own_words(agent, stem)
    if own is None:
        return False
    if others is None:
        d = _projects_dir(agent)
        others = {p.stem: _own_words(agent, p.stem) or set() for p in d.glob("*.md")
                  if p.stem != stem and p.stem.lower() not in ("readme", "general")} if d.is_dir() else {}
    shared = set().union(*[w for s, w in others.items() if s != stem]) if others else set()
    words = {w for w in _norm(title).split() if len(w) > 2 and w not in _GENERIC and not w.isdigit()}
    hits = (words & own) - shared
    return bool(words) and len(hits) >= max(1, (len(words) + 1) // 2)


LINK_SYS = ("Is this to-do task part of this project of the owner's? The project log shows what the project is. A "
            "task that only uses or mentions a topic the project's work also mentions is NOT part of it (applying "
            "for PhD positions is not work on a bot that helps with PhD applications). "
            'Return ONLY JSON {"part": true} or {"part": false}.')


def _ai_agrees(agent, title, stem):
    """One AI yes/no on a link the words suggest. Unsure, no answer or an error: False (not asked)."""
    d = _projects_dir(agent) / f"{stem}.md"
    try:
        log = "\n".join(d.read_text(encoding="utf-8", errors="ignore").splitlines()[:25])[:2500]
    except OSError:
        return False
    try:
        if LINK_AI is not None:
            return bool(LINK_AI(agent, title, stem, log))
        from linda.business.finance import json_obj
        from linda.channels.telegram.common import llm_text
        raw = llm_text(agent, LINK_SYS, f"PROJECT: {stem}\nPROJECT LOG:\n{log}\n\nTASK: {title}", temp=0,
                       task="router", timeout=20, json=True,
                       accept=lambda t: isinstance((json_obj(t) or {}).get("part"), bool))
        return (json_obj(raw or "") or {}).get("part") is True
    except Exception as e:
        print("[selfcheck] link check:", repr(e)[:100])
        return False


def questions(agent, now) -> list:
    """What is not certain and not asked before: [{key, kind, text, yes, ...}]."""
    asked, out = _asked(agent), []
    d = _projects_dir(agent)
    stems = [p.stem for p in sorted(d.glob("*.md"))
             if p.stem.lower() not in ("readme", "general")] if d.is_dir() else []
    words = {s: _own_words(agent, s) or set() for s in stems}
    for tid, title in agent.store.q("SELECT id, title FROM tasks WHERE status='open' AND (project='' OR project IS NULL)"):
        fits = [s for s in stems if _fits(agent, s, title, words)]
        if len(fits) == 1 and _ai_agrees(agent, title, fits[0]):
            out.append({"key": f"link:{tid}:{fits[0]}", "kind": "link", "task": tid, "project": fits[0],
                        "text": f"Link the task “{title}” to {fits[0]}?", "yes": "Link"})
    for (k,) in agent.store.q("SELECT k FROM kv WHERE k LIKE 'pf:%' AND k NOT LIKE 'pf:seen:%' AND k != 'pf:await'"):
        meta = _kv_json(agent, k, None)
        if not isinstance(meta, dict):
            continue
        rid, age = k[3:], now - float(meta.get("at") or 0)
        tasks = (meta.get("a") or {}).get("tasks") or []
        if (meta.get("saved") and tasks and meta.get("tasks_made") is None and not meta.get("tasks_declined")
                and PLAN_MIN_S <= age <= PLAN_MAX_S):
            title = (meta.get("a") or {}).get("title", "the plan")
            same = next((q for q in out if q["kind"] == "plan" and q["group"] == (meta["saved"]["stem"], title)), None)
            if same:                                       # the same plan saved twice: one question for both
                same["rids"].append(rid)
                continue
            out.append({"key": f"plan:{meta['saved']['stem']}:{title}"[:200], "kind": "plan", "rid": rid,
                        "rids": [rid], "group": (meta["saved"]["stem"], title),
                        "text": f"Make {len(tasks)} tasks from “{title}” ({meta['saved']['stem']})?",
                        "yes": f"Make {len(tasks)} tasks"})
        inbox = d / ".inbox" / rid
        if not meta.get("saved") and inbox.exists() and now - inbox.stat().st_mtime > INBOX_S:
            out.append({"key": f"inbox:{rid}", "kind": "inbox", "rid": rid,
                        "text": f"The file “{meta.get('name', rid)}” is still waiting for a project. Drop it? (you "
                                "can send it again)", "yes": "Drop it"})
    return [q for q in out if q["key"] not in asked]


def run(agent, tg, now=None, queue=False) -> bool:
    """The check: fixes, up to MAX_Q questions, one message (in Tasks). False when nothing was sent; if the message
    cannot be sent, the fixes are undone and nothing counts as asked."""
    now = now or time.time()
    r = fix(agent, datetime.date.fromtimestamp(now))
    qs = questions(agent, now)[:MAX_Q]
    if not r["fixed"] and not qs:
        return False
    rows, ids = [], []
    for i, q in enumerate(qs):
        qid = f"{int(now * 1000) % 10 ** 10}-{i}"
        agent.store.set(f"selfcheck:q:{qid}", json.dumps({k: v for k, v in q.items() if k != "group"},
                                                          ensure_ascii=False))
        ids.append(qid)
        rows.append([(f"✅ {q['yes']}", f"sc:y:{qid}"), ("✖", f"sc:n:{qid}")])
    head = "🧹 Daily check: " + " · ".join(x for x in (f"fixed {len(r['fixed'])}" if r["fixed"] else "",
                                                       f"{len(qs)} question{'s' if len(qs) != 1 else ''}" if qs else "")
                                         if x)
    lines = [head] + [f"• {_esc(x)}" for x in r["fixed"][:8]] + [f"❓ {_esc(q['text'])}" for q in qs]
    if r["undo_id"]:
        rows.append([("↩️ Undo fixes", f"sc:u:{r['undo_id']}")])
    text = "\n".join(lines)
    from linda.channels.telegram.telegram import topic
    with topic(tg, "tasks"):
        if queue:                                          # the nightly job: kept for the morning, sent silently
            from linda.skills import outbox
            mid = outbox.deliver(agent, tg, text, rows, card_key="selfcheck:card:")
            if mid is None and outbox.quiet(datetime.datetime.now()):
                print(f"[selfcheck] card ({len(r['fixed'])} fixed, {len(qs)} questions) kept for the morning")
                agent.store.set("selfcheck:asked", json.dumps(sorted(_asked(agent) | {q["key"] for q in qs})))
                return True
        else:
            mid = tg.send_buttons(text, rows, here=True)
    if not mid:                                            # not delivered: no fix without its Undo, nothing asked
        print("[selfcheck] the card could not be sent: fixes undone")
        if r["undo_id"]:
            undo(agent, r["undo_id"], remember=False)      # he never saw them: tried again next night
        for qid in ids:
            agent.store.set(f"selfcheck:q:{qid}", "")
        return False
    agent.store.set("selfcheck:asked", json.dumps(sorted(_asked(agent) | {q["key"] for q in qs})))
    print(f"[selfcheck] card ({len(r['fixed'])} fixed, {len(qs)} questions) sent")
    agent.store.set(f"selfcheck:card:{mid}", json.dumps({"text": text, "rows": rows}, ensure_ascii=False))
    return True


def _answer(agent, q):
    """Does what a ✅ asks. -> one line for the card."""
    if q["kind"] == "link":
        from linda.tools.tasks import _existing_project, sync_tasks_md
        _, name = _existing_project(agent, q["project"])
        agent.store.x("UPDATE tasks SET project=? WHERE id=? AND status='open' AND (project='' OR project IS NULL)",
                      (name or q["project"], q["task"]))
        sync_tasks_md(agent)
        return f"linked to {q['project']}"
    if q["kind"] == "plan":
        from linda.skills.project_files import make_tasks
        meta = _kv_json(agent, f"pf:{q['rid']}", None)
        if not isinstance(meta, dict) or meta.get("tasks_made") is not None:
            return "those tasks were already made"
        made = make_tasks(agent, meta["a"]["tasks"], meta["saved"]["stem"])
        for rid in q.get("rids") or [q["rid"]]:            # every copy of the plan is settled
            m = meta if rid == q["rid"] else _kv_json(agent, f"pf:{rid}", None)
            if isinstance(m, dict):
                m["tasks_made"] = made
                agent.store.set(f"pf:{rid}", json.dumps(m, ensure_ascii=False))
        return f"{len(made)} tasks made"
    if q["kind"] == "inbox":
        (_projects_dir(agent) / ".inbox" / q["rid"]).unlink(missing_ok=True)
        agent.store.set(f"pf:{q['rid']}", "null")
        if agent.store.get("pf:await") == q["rid"]:
            agent.store.set("pf:await", "")
        return "dropped"
    return "done"


def _card(agent, message_id):
    return _kv_json(agent, f"selfcheck:card:{message_id}", None)


def button(agent, tg, data, chat_id, message_id) -> str:
    parts = data.split(":", 2)
    if len(parts) < 3:
        return ""
    _, act, ref = parts
    card = _card(agent, message_id)
    if act == "u":
        res = undo(agent, ref)
        line = {"ok": "↩️ The fixes are undone (and won't be made again).",
                "partly": "↩️ Undone, except what you changed since (kept as it is).",
                "nothing": "These fixes were already undone."}[res]
        if card:                                           # the questions on the card stay answerable
            card["rows"] = [r for r in card["rows"] if r[0][1] != data]
            card["text"] += "\n" + line
            agent.store.set(f"selfcheck:card:{message_id}", json.dumps(card, ensure_ascii=False))
            tg.edit_message(chat_id, message_id, card["text"], card["rows"])
        else:
            tg.edit_message(chat_id, message_id, line)
        return "Undone"
    q = _q(agent, ref)
    if not q:
        return "Already answered"
    note = _answer(agent, q) if act == "y" else "skipped"
    agent.store.set(f"selfcheck:q:{ref}", "")
    if card:
        card["rows"] = [r for r in card["rows"] if not any(d.rsplit(":", 1)[-1] == ref for _, d in r)]
        card["text"] = card["text"].replace(f"❓ {_esc(q['text'])}", f"✓ {_esc(q['text'])} — {note}", 1)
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
        run(agent, tg, queue=True)
    return True
