"""One structured index over your hand-written files: ideas.md, goals.md and projects/*.md.

The markdown files stay the record (you and Linda both write them, in their rich format). This module reads them
with ONE parser into the `items` table, and everything that needs structure (check-ins, /ideas, /goals, /projects,
stats) queries the table instead of keeping its own regexes. A file is re-read only when it changed (its mtime), so
your hand edits show up at once.

Kinds:  idea, goal               "### Title" (+ Status / Priority / Potential / Added lines), or a "## 3. Piano"
                                  section with a Status right under it, or a "- [ ] text" checklist line
        area                      a bullet of the list after "Areas worth exploring:" (ideas.md sections without entries)
        project_idea              "- [ ] text (22.12.2026)" lines under "## Ideas" in projects/<name>.md
        progress                  "- 2026-12-20 · text" lines in projects/<name>.md"""
import datetime
import pathlib
import re

SCHEMA = """CREATE TABLE IF NOT EXISTS items(
    id INTEGER PRIMARY KEY, kind TEXT, file TEXT, line INT, section TEXT, title TEXT, body TEXT, status TEXT,
    priority INT, potential TEXT, added TEXT, done INT DEFAULT 0, project TEXT)"""
ACTIVE = {"in_progress", "ongoing", "exploring", "planned", "not_started", "open"}
CLOSED = {"implemented", "rejected", "archived", "completed", "cancelled", "done"}
META = re.compile(r"instruction|how linda|for linda|my daily system", re.I)     # sections that are not entries
FIELD = re.compile(r"^\s*[-*]?\s*\*\*(Status|Priority|Potential|Added):?\*\*:?\s*(.+?)\s*$", re.I)
CHECK = re.compile(r"^\s*[-*]\s+\[([ xX])\]\s+(.+?)\s*$")
DATED = re.compile(r"\s*\((\d\d)\.(\d\d)\.(\d{4})\)\s*$")
AREA_INTRO = re.compile(r"(areas?\b|worth exploring|to explore|of interest).*:\s*$", re.I)   # "Areas worth exploring:"
BULLET = re.compile(r"^\s*[-*]\s+(?!\[)(?!\*\*)(.+?)\s*$")
PROGRESS = re.compile(r"^\s*-\s+(\d{4}-\d\d-\d\d)\s+·\s+(.+?)\s*$")


def _heading(line):
    m = re.match(r"^(#{2,3})\s+(?:\d+\.\s*)?(.+?)\s*$", line)
    return (len(m.group(1)), m.group(2)) if m else (0, "")


def _date(s):
    s = (s or "").strip()
    m = re.match(r"(\d{4})-(\d\d)-(\d\d)", s)
    if m:
        return s[:10]
    m = re.match(r"(\d\d)\.(\d\d)\.(\d{4})", s)
    return f"{m[3]}-{m[2]}-{m[1]}" if m else None


def parse(text, kind, project=None):
    """Markdown -> list of item dicts. kind = 'idea' / 'goal' for the memory files, 'project' for projects/*.md."""
    lines = text.splitlines()
    items, section, cur, in_ideas = [], "", None, False
    area, area_done = False, set()                        # inside the first "Areas ...:" list of a section

    def close():
        nonlocal cur
        if cur is not None:
            cur["body"] = " ".join(x.strip() for x in cur.pop("_body") if x.strip())[:400]
            items.append(cur)
            cur = None

    for n, line in enumerate(lines, 1):
        level, name = _heading(line)
        if level:
            close()
            if level == 2:
                section, in_ideas = name, name.lower().startswith("ideas")
            area = False
            if kind != "project" and not META.search(section) and not META.search(name):
                # a "### Title" entry, or a "## 3. Piano" section that carries its own Status
                cur = {"kind": kind, "line": n, "section": section, "title": name, "_body": [], "status": None,
                       "priority": None, "potential": None, "added": None, "done": 0, "project": project,
                       "_level": level}
            continue
        if kind == "project":
            m = CHECK.match(line)
            if m and in_ideas:
                d = DATED.search(m[2])
                items.append({"kind": "project_idea", "line": n, "section": "Ideas", "title": DATED.sub("", m[2]),
                              "body": "", "status": "done" if m[1] != " " else "open", "priority": None,
                              "potential": None, "added": f"{d[3]}-{d[2]}-{d[1]}" if d else None,
                              "done": int(m[1] != " "), "project": project})
                continue
            m = PROGRESS.match(line)
            if m:
                items.append({"kind": "progress", "line": n, "section": section, "title": m[2][:300], "body": "",
                              "status": None, "priority": None, "potential": None, "added": m[1], "done": 1,
                              "project": project})
            continue
        if META.search(section):
            continue
        if kind == "idea" and (cur is None or cur["status"] is None) and section not in area_done \
                and AREA_INTRO.search(line):
            area, cur = True, None                        # the list after this line: interest areas
            continue
        if area:
            b = BULLET.match(line)
            if b:
                items.append({"kind": "area", "line": n, "section": section, "title": b[1].rstrip("."), "body": "",
                              "status": "area", "priority": None, "potential": None, "added": None, "done": 0,
                              "project": project})
                continue
            if line.strip():                              # the list ended: only the first one counts
                area = False
                area_done.add(section)
            continue
        f = FIELD.match(line)
        if f and cur is not None:
            key, val = f[1].lower(), f[2].strip()
            if key == "added":
                cur["added"] = _date(val)
            elif key == "priority":
                cur["priority"] = int(re.match(r"\d", val)[0]) if re.match(r"\d", val) else None
            else:
                word = re.match(r"[a-z_]+", val.lower())     # "planned (now a project: ...)" -> planned
                cur[key] = word[0] if word else val.lower()
            continue
        m = CHECK.match(line)
        if m:                                             # "- [ ] Buy a Cobalt car..." is an entry of its own
            if cur is not None and cur.get("status") is None:
                cur = None                                # a section heading without fields: not an entry
            d = DATED.search(m[2])
            items.append({"kind": kind, "line": n, "section": section, "title": DATED.sub("", m[2]).strip("~ "),
                          "body": "", "status": "done" if m[1] != " " else "open", "priority": None, "potential": None,
                          "added": f"{d[3]}-{d[2]}-{d[1]}" if d else None, "done": int(m[1] != " "),
                          "project": project})
            continue
        if cur is not None:
            cur["_body"].append(line)
    close()
    out = []
    for it in items:                                      # a heading is an entry only when it has a Status
        if it.pop("_level", None) is not None and it["status"] is None:
            continue
        it["done"] = int(it["done"] or (it["status"] in CLOSED))
        out.append(it)
    return out


def sources(cfg):
    """(path, kind, project) of every file the index reads."""
    d = pathlib.Path(cfg.get("data_dir", "data")).expanduser()
    out = []
    for kind in ("ideas", "goals"):
        main = d / f"{kind}.md"
        f = main if main.exists() else d / "notes" / f"root_{kind}.md"
        if f.exists():
            out.append((f, kind[:-1], None))
    proj = d / "projects"
    for f in sorted(proj.glob("*.md")) if proj.is_dir() else []:
        if f.stem.lower() != "readme":
            out.append((f, "project", f.stem))
    return out


def refresh(agent):
    """Re-reads the files that changed since the last time (or all of them the first time). Cheap to call often."""
    db = agent.store.db
    db.execute(SCHEMA)
    seen = []
    for path, kind, project in sources(agent.cfg):
        key = str(path)
        seen.append(key)
        mtime = str(path.stat().st_mtime_ns)
        if agent.store.get(f"index:mtime:{key}") == mtime:
            continue
        db.execute("DELETE FROM items WHERE file = ?", (key,))
        for it in parse(path.read_text(encoding="utf-8"), kind, project):
            db.execute("INSERT INTO items(kind, file, line, section, title, body, status, priority, potential, added, "
                       "done, project) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                       (it["kind"], key, it["line"], it["section"], it["title"], it["body"], it["status"],
                        it["priority"], it["potential"], it["added"], it["done"], it["project"]))
        db.commit()
        agent.store.set(f"index:mtime:{key}", mtime)
    if seen:                                              # a file that is no longer read leaves the index too
        marks = ",".join("?" * len(seen))
        gone = [r[0] for r in db.execute(f"SELECT DISTINCT file FROM items WHERE file NOT IN ({marks})", seen)]
        db.execute(f"DELETE FROM items WHERE file NOT IN ({marks})", seen)
        db.commit()
        for f in gone:                                    # read it again if it ever comes back
            agent.store.set(f"index:mtime:{f}", "")


def items(agent, kind, active=None, project=None):
    """Rows of the index as dicts. active=True: open entries with an active status; False: closed ones."""
    refresh(agent)
    q, args = "SELECT * FROM items WHERE kind = ?", [kind]
    if project:
        q += " AND project = ?"
        args.append(project)
    rows = agent.store.db.execute(q + " ORDER BY file, line", args).fetchall()
    cols = [c[0] for c in agent.store.db.execute("SELECT * FROM items LIMIT 0").description]
    out = [dict(zip(cols, r)) for r in rows]
    if active is True:
        out = [r for r in out if not r["done"] and (r["status"] in ACTIVE or r["status"] is None)]
    elif active is False:
        out = [r for r in out if r["done"]]
    return out


def added_date(row):
    try:
        return datetime.date.fromisoformat(row["added"]) if row.get("added") else None
    except ValueError:
        return None
