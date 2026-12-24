"""A file sent in the Projects topic (or with a caption about a project) -> read, saved into that project.

  1. read: .md / .txt / .csv as they are, a PDF (every page), a Word .docx (paragraphs and tables), a photo or
     image through Gemini (it writes out the text it sees);
  2. one AI call decides the project (from the caption, else from the file), whether it is a content plan or
     project info, a short title, and the dated items not done yet;
  3. the original goes to data/projects/<project>/files/, its full text under '## Content plan' or '## Info' in
     data/projects/<project>.md (a new project gets its file);
  4. one card: where it went, ↩️ Undo, and for a plan with open dated items: "Make N tasks?" (never without a yes).

Project not clear: the file waits (PENDING_S) and Linda asks which project, with a button per project, a new one
she guessed, or a reply with the name.

A plan TYPED in the Projects topic (several lines, plan words or dated lines) takes the same path, without a file:
before this the reader only made the project and the list itself was lost."""
import datetime
import io
import json
import pathlib
import re
import shutil
import time

TEXT_EXT = (".md", ".markdown", ".txt", ".csv")
IMAGE_EXT = (".jpg", ".jpeg", ".png", ".webp")
EXT = TEXT_EXT + IMAGE_EXT + (".pdf", ".docx")
MAX_TEXT = 60000                   # characters kept in the .md (a long PDF is cut, the original file stays whole)
PENDING_S = 600                    # a file waiting for "which project?"
SEEN_S = 6 * 3600                  # the same file / text again within this: not saved twice
UNDO_S = 48 * 3600
ASK_PROJECT = "Which project is this file for?"
PROJECT_WORDS = re.compile(r"\b(project|loyiha\w*|проект\w*)\b", re.I)
TYPED = "your message"
DONE = re.compile(r"✅|\b(done|finished|made|tayyor|qildim|bajarildi|готово|сделал\w*)\b", re.I)
PLAN_WORDS = re.compile(r"content[ -]?plan|kontent[ -]?(?:plan|reja)|контент[ -]?план|\bplan\s*:|\breja\s*:", re.I)
# a line with a date: "Tue 5 January", "9-yanvar", "12 января", "05.01", "2027-01-05"
DATED = re.compile(r"\b\d{1,2}[ -]?(?:-?yil\w*\s)?(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec|yanvar|fevral|"
                   r"aprel|iyun|iyul|avgust|sentabr|oktabr|noyabr|dekabr|январ|феврал|март|апрел|ма[йя]|июн|июл|"
                   r"август|сентябр|октябр|ноябр|декабр)\w*|\b(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)"
                   r"\w*\s+\d{1,2}\b|\b\d{1,2}\.\d{1,2}(?:\.\d{2,4})?\b|\b\d{4}-\d\d-\d\d\b", re.I)
MIME = {".png": "image/png", ".webp": "image/webp"}

ANALYZE = (
    "The user sent a file to his projects notes. From the words he wrote with it, the file name and the file's text, "
    "decide:\n"
    "- project: the project it belongs to. If he names one, use his name (an existing project's name exactly as "
    "listed when it is that one). Else, if the file is clearly about one listed project, that one. Else null. "
    "Existing projects: {projects}\n"
    "- guess: when project is null, a short name for a NEW project if the file suggests one (its title), else null\n"
    "- section: \"content_plan\" for a plan or schedule of posts / videos / episodes, else \"info\"\n"
    "- title: 3 to 8 words saying what the file is\n"
    "- tasks: ONLY for a content plan: each item that has a date and is NOT marked done/made/posted (✅, done, "
    "made, tayyor, qilindi), as {{\"title\": \"<the item, short, in the file's language>\", \"due\": \"YYYY-MM-DD\"}}. "
    "Today is {today}: a date without a year is the next such date from today. Items without a date: leave out. "
    "Not a plan: []\n"
    'Return ONLY JSON {{"project": ..., "guess": ..., "section": ..., "title": ..., "tasks": [...]}}.')


def wants(tg, name, caption=""):
    """This file goes to a project: sent in the Projects topic, or its caption (or the 'save this' before it) is
    about a project."""
    from linda.channels.telegram.telegram import written_in
    if pathlib.Path(name).suffix.lower() not in EXT:
        return False
    from linda.skills.applications import intent
    if intent.is_job_ad(caption):                         # an ad says "project" too: it goes to the ad step
        return False
    return written_in(tg) == "projects" or bool(PROJECT_WORDS.search(caption or ""))


def typed_plan(text, here=None):
    """A typed message that is a plan or notes for a project, to be kept whole: several lines, written in Projects
    (or naming a project), with plan words or at least 3 dated lines. Progress updates ('• Prep reels 4 - Done') are
    not: they go on to the reader."""
    lines = [x for x in (text or "").splitlines() if x.strip()]
    if len(lines) < 4 or text.lstrip().startswith("/"):
        return False
    if here != "projects" and not PROJECT_WORDS.search("\n".join(lines[:2])):
        return False
    if PLAN_WORDS.search(text):
        return True
    done = sum(1 for x in lines if DONE.search(x))
    return sum(1 for x in lines if DATED.search(x)) >= 3 and done * 2 <= len(lines)   # mostly "done": progress


# ---------------------------------------------------------------- reading
def read_text(name, data, ocr=None) -> str:
    """The text in the file ('' when none can be read). ocr(image bytes, mime) -> text, for images."""
    ext = pathlib.Path(name).suffix.lower()
    try:
        if ext in TEXT_EXT:
            for enc in ("utf-8-sig", "cp1251"):
                try:
                    return data.decode(enc).strip()[:MAX_TEXT]
                except UnicodeDecodeError:
                    continue
            return data.decode("utf-8", "replace").strip()[:MAX_TEXT]
        if ext == ".pdf":
            from pypdf import PdfReader
            pages = [(p.extract_text() or "").strip() for p in PdfReader(io.BytesIO(data)).pages]
            return "\n\n".join(p for p in pages if p)[:MAX_TEXT]
        if ext == ".docx":
            import docx
            d = docx.Document(io.BytesIO(data))
            out = [p.text for p in d.paragraphs if p.text.strip()]
            for t in d.tables:
                out += [" | ".join(c.text.strip() for c in row.cells) for row in t.rows]
            return "\n".join(out).strip()[:MAX_TEXT]
        if ext in IMAGE_EXT:
            return ((ocr or _ocr)(data, MIME.get(ext, "image/jpeg")) or "").strip()[:MAX_TEXT]
    except Exception as e:
        print(f"[project file] reading {name}: {repr(e)[:120]}")
    return ""


def _ocr(image, mime):
    from linda.business import receipts
    return receipts._gemini(image, "Write out all the text in this image exactly as it is, in its own language and "
                                   "layout (lists stay lists). Only the text, nothing else. No text: an empty answer.",
                            mime=mime)


def projects(agent) -> list:
    folder = pathlib.Path(agent.data_dir) / "projects"
    return [p.stem for p in sorted(folder.glob("*.md"))
            if p.stem.lower() not in ("readme", "general")] if folder.is_dir() else []


def analyze(agent, name, caption, text, llm=None) -> dict:
    """-> {"project", "guess", "section", "title", "tasks"}; without an AI: project unknown, info, no tasks."""
    from linda.business.finance import json_obj, llm_json
    if llm is None:
        from linda.channels.telegram.common import llm_text
        llm = lambda s, u: llm_text(agent, s, u, temp=0, task="reader",                        # noqa: E731
                                    accept=lambda t: json_obj(t) is not None, json=True)
    today = datetime.date.today()
    from linda.skills.digest import _about, _lessons
    about_text = _about(agent).strip()                     # read once
    obj = llm_json(llm, ANALYZE.format(projects=", ".join(projects(agent)) or "(none yet)", today=today)
                   + ("\n\n" + _lessons(agent, f"{caption}\n{text[:2000]}").strip() if text or caption else "")
                   + (("\n\n" + about_text) if about_text else ""),
                   f"HE WROTE: {caption or '(nothing)'}\nFILE NAME: {name}\nFILE TEXT:\n{text[:12000] or '(none)'}") or {}
    tasks = []
    for t in obj.get("tasks") or []:
        if not isinstance(t, dict) or not str(t.get("title") or "").strip():
            continue
        due = str(t.get("due") or "")[:10]
        if not re.fullmatch(r"\d{4}-\d\d-\d\d", due) or due < str(today):
            continue                                       # undated, or in the past: not a task
        tasks.append({"title": str(t["title"]).strip()[:150], "due": due})
    clean = lambda v: str(v).strip()[:60] if v and str(v).strip().lower() not in ("null", "none") else None  # noqa: E731
    return {"project": clean(obj.get("project")), "guess": clean(obj.get("guess")),
            "section": "content_plan" if obj.get("section") == "content_plan" else "info",
            "title": str(obj.get("title") or "").strip()[:80] or pathlib.Path(name).stem, "tasks": tasks[:60]}


# ---------------------------------------------------------------- saving
def save(agent, project, name, data, text, section, title) -> dict:
    """The file under data/projects/<stem>/files/ (data None: typed, no file) and its text in data/projects/<stem>.md.
    -> what undo() needs."""
    from linda.skills import digest
    md = digest.project_file(agent, project)
    created = not md.exists()
    if created:
        digest.project_add(agent, project)
    before = md.read_text(encoding="utf-8")
    stamp, dest = datetime.date.today(), None
    if data is not None:
        files = md.parent / md.stem / "files"
        files.mkdir(parents=True, exist_ok=True)
        safe = re.sub(r"[^\w.-]+", "_", name)[:120]
        dest, n = files / f"{stamp}__{safe}", 2
        while dest.exists():
            dest, n = files / f"{stamp}__{n}__{safe}", n + 1
        dest.write_bytes(data)
    head = "## Content plan" if section == "content_plan" else "## Info"
    source = f"From {name} (file: {md.stem}/files/{dest.name})" if dest else "Typed in Telegram"
    entry = (f"### {title} ({stamp:%d.%m.%Y})\n\n{source}\n\n"
             + (text.strip() or "(no text could be read from this file)") + "\n")
    body = before.rstrip() + "\n"
    if f"\n{head}\n" not in "\n" + body:
        body += f"\n{head}\n"
    start = body.index(head)
    nxt = body.find("\n## ", start + 1)
    end = len(body) if nxt == -1 else nxt + 1
    body = body[:end].rstrip() + "\n\n" + entry + ("\n" + body[end:] if nxt != -1 else "")
    md.write_text(body, encoding="utf-8")
    return {"md": str(md), "before": before, "file": str(dest) if dest else "", "created": created, "stem": md.stem}


def undo(saved) -> str:
    md = pathlib.Path(saved["md"])
    if saved.get("file"):
        pathlib.Path(saved["file"]).unlink(missing_ok=True)
    if saved["created"]:
        md.unlink(missing_ok=True)
        shutil.rmtree(md.parent / md.stem, ignore_errors=True)
        return f"Removed the new project {saved['stem']}" + (" and the file." if saved.get("file") else ".")
    md.write_text(saved["before"], encoding="utf-8")
    return f"Removed it from {saved['stem']}."


# ---------------------------------------------------------------- Telegram
def handle(agent, tg, name, file_id, caption=""):
    """A project file from Telegram: read, decided, saved (or 'which project?'). True: handled."""
    pend = getattr(agent, "_pointer", None)                # "save this to Uzbek Europe" sent just before the file
    if pend and time.time() - pend[1] < 300:
        agent._pointer = None
        caption = f"{pend[0]}\n{caption}".strip()
    data = tg.download(file_id)
    return _process(agent, tg, name, data, read_text(name, data), caption)


def handle_text(agent, tg, text):
    """A plan typed in the Projects topic: kept whole in the project, like a file (no file stored)."""
    return _process(agent, tg, TYPED, None, text.strip()[:MAX_TEXT], "")


def _process(agent, tg, name, data, text, caption):
    import hashlib
    key = "pf:seen:" + hashlib.sha1(data if data is not None else text.encode()).hexdigest()[:16]
    seen = agent.store.get(key) or ""
    if seen and time.time() - float(seen.split("|")[0]) < SEEN_S:
        stem = seen.split("|", 1)[1]
        tg.send(f"Already saved{f' to {stem}' if stem else ', waiting for which project'}: the same "
                f"{'file' if data is not None else 'text'} came again, so I kept one copy.")
        print(f"[project file] {name}: the same again, not saved twice")
        return True
    agent.store.set(key, f"{time.time()}|")
    a = analyze(agent, name, caption, text)
    print(f"[project file] {name} ({len(text)} chars) -> {a['project'] or '?'} / {a['section']}, "
          f"{len(a['tasks'])} tasks")
    rid = format(int(time.time() * 1000) % 0xFFFFFFFF, "x")
    inbox = pathlib.Path(agent.data_dir) / "projects" / ".inbox"
    inbox.mkdir(parents=True, exist_ok=True)
    for old in inbox.iterdir():                            # what was never answered
        if time.time() - old.stat().st_mtime > 86400:
            old.unlink(missing_ok=True)
    (inbox / rid).write_bytes(data if data is not None else b"")   # typed: an empty marker
    meta = {"name": name, "text": text, "a": a, "at": time.time(), "projects": projects(agent)[:8],
            "typed": data is None}
    agent.store.set(f"pf:{rid}", json.dumps(meta))
    if a["project"]:
        return finish(agent, tg, rid, a["project"])
    agent.store.set("pf:await", rid)
    from linda.channels.telegram.telegram import esc
    rows = [[(p, f"pf:p:{rid}:{i}")] for i, p in enumerate(meta["projects"])]
    if a["guess"]:
        rows.append([(f"➕ New: {a['guess'][:40]}", f"pf:n:{rid}")])
    what = "Your plan" if data is None else f"📎 <b>{esc(name)}</b>"
    tg.send_buttons(f"{what}: {esc(a['title'])}\n\n{ASK_PROJECT} Tap one, or reply to this message "
                    "with the project's name (a new name starts a new project).", rows, here=True)
    return True


def finish(agent, tg, rid, project, chat_id=None, message_id=None):
    """Saves the waiting file into the project and sends (or edits into) the card."""
    from linda.channels.telegram.telegram import esc
    raw = agent.store.get(f"pf:{rid}")
    path = pathlib.Path(agent.data_dir) / "projects" / ".inbox" / rid
    meta = json.loads(raw) if raw and raw != "null" else None
    if not meta or not path.exists():
        return _say(tg, chat_id, message_id, "This was already handled.")
    if "saved" not in meta and time.time() - meta["at"] > PENDING_S and message_id:
        path.unlink(missing_ok=True)
        agent.store.set(f"pf:{rid}", "null")
        return _say(tg, chat_id, message_id, "That file waited too long. Send it again, please.")
    a = meta["a"]
    import hashlib
    raw_bytes = None if meta.get("typed") else path.read_bytes()
    key = "pf:seen:" + hashlib.sha1(raw_bytes if raw_bytes is not None else meta["text"].encode()).hexdigest()[:16]
    saved = save(agent, project, meta["name"], raw_bytes, meta["text"], a["section"], a["title"])
    agent.store.set(key, f"{time.time()}|{saved['stem']}")
    path.unlink(missing_ok=True)
    meta.update(saved=saved, at=time.time())
    agent.store.set(f"pf:{rid}", json.dumps(meta))
    if agent.store.get("pf:await") == rid:
        agent.store.set("pf:await", "")
    where = "Content plan" if a["section"] == "content_plan" else "Info"
    html = (("📝 Your plan" if meta.get("typed") else f"📎 <b>{esc(meta['name'])}</b>") + f" → <b>{esc(saved['stem'])}</b>"
            + (" (new project)" if saved["created"] else "") + f", under {where}: {esc(a['title'])}\n"
            f"{len(meta['text'])} characters of text saved"
            + ("" if meta["text"] else " (none could be read: only the file is kept)") + ".")
    rows = []
    if a["tasks"]:
        first = ", ".join(f"{esc(t['title'][:40])} ({t['due'][8:10]}.{t['due'][5:7]})" for t in a["tasks"][:3])
        html += f"\n\n{len(a['tasks'])} dated items aren't done yet: {first}{'…' if len(a['tasks']) > 3 else ''}\n" \
                f"Make them tasks?"
        rows.append([(f"✅ Make {len(a['tasks'])} tasks", f"pf:t:{rid}"), ("No tasks", f"pf:x:{rid}")])
    rows.append([("↩️ Undo", f"pf:u:{rid}")])
    if message_id:
        tg.edit_message(chat_id, message_id, html, rows)
    else:
        tg.send_buttons(html, rows, here=True)
    return "Saved"


def _say(tg, chat_id, message_id, text):
    if message_id:
        tg.edit_message(chat_id, message_id, text)
    else:
        tg.send(text)
    return text[:60]


def button(agent, tg, data, chat_id, message_id):
    try:
        _, act, rest = data.split(":", 2)
    except ValueError:
        return ""
    rid, _, idx = rest.partition(":")
    raw = agent.store.get(f"pf:{rid}")
    meta = json.loads(raw) if raw and raw != "null" else None
    if not meta:
        tg.edit_message(chat_id, message_id, "This file was already handled.")
        return "Done before"
    if act == "p" and idx.isdigit() and int(idx) < len(meta["projects"]):
        chosen = meta["projects"][int(idx)]
        if meta["a"].get("guess") and chosen != meta["a"]["guess"]:
            from linda.skills import lessons
            lessons.signal(agent, "fix", what="project chosen over Linda's guess", guess=meta["a"]["guess"],
                           chosen=chosen, title=meta["a"].get("title", ""))
        return finish(agent, tg, rid, chosen, chat_id, message_id)
    if act == "n" and meta["a"].get("guess"):
        return finish(agent, tg, rid, meta["a"]["guess"], chat_id, message_id)
    saved = meta.get("saved")
    if not saved:
        return ""
    if act == "u":
        if time.time() - meta["at"] > UNDO_S:
            tg.edit_message(chat_id, message_id, "Too late to undo this one: edit the project file instead.")
            return "Too late"
        from linda.skills import lessons
        lessons.signal(agent, "undo", message=meta["text"], undone=[f"{meta['name']} -> {saved['stem']}"])
        _forget(agent, meta)                              # before the file goes: sent again, it is saved again
        msg = undo(saved)
        for t in meta.get("tasks_made") or []:
            agent.store.x("DELETE FROM tasks WHERE id=? AND status='open'", (t,))   # a done one stays
        if meta.get("tasks_made"):
            from linda.tools.tasks import sync_tasks_md
            sync_tasks_md(agent)
        agent.store.set(f"pf:{rid}", "null")
        tg.edit_message(chat_id, message_id, "↩️ " + msg + (" Its tasks too." if meta.get("tasks_made") else ""))
        return "Undone"
    if act == "x":
        meta["tasks_declined"] = True                     # the nightly self-check never asks about it again
        agent.store.set(f"pf:{rid}", json.dumps(meta))
        tg.edit_message(chat_id, message_id, "OK, no tasks.")
        return "No tasks"
    if act == "t":
        if meta.get("tasks_made") is not None:
            tg.edit_message(chat_id, message_id, "Those tasks were already made.")
            return "Done before"
        made = make_tasks(agent, meta["a"]["tasks"], saved["stem"])
        meta["tasks_made"] = made
        agent.store.set(f"pf:{rid}", json.dumps(meta))
        skipped = len(meta["a"]["tasks"]) - len(made)
        tg.edit_message(chat_id, message_id, f"✅ {len(made)} tasks added to {saved['stem']}"
                        + (f" ({skipped} were already on your list)" if skipped else "")
                        + ". Undo takes back the file and these tasks.", [[("↩️ Undo", f"pf:u:{rid}")]])
        return "Tasks added"
    return ""


def _forget(agent, meta):
    import hashlib
    raw = meta["text"].encode() if meta.get("typed") else None
    if raw is not None:
        agent.store.x("DELETE FROM kv WHERE k=?", ("pf:seen:" + hashlib.sha1(raw).hexdigest()[:16],))
    elif meta.get("saved", {}).get("file"):
        f = pathlib.Path(meta["saved"]["file"])
        if f.exists():
            agent.store.x("DELETE FROM kv WHERE k=?", ("pf:seen:" + hashlib.sha1(f.read_bytes()).hexdigest()[:16],))


def make_tasks(agent, tasks, project) -> list:
    """task ids added (an item already on the list is skipped by add_task_once)."""
    from linda.channels.telegram.news import muted
    from linda.tools.tasks import add_task_once
    made = []
    with muted(agent, ""):
        for t in tasks:
            if add_task_once(agent, t["title"], t["due"], project=project):
                made.append(agent.store.q("SELECT max(id) FROM tasks")[0][0])
    return made


def reply(agent, tg, text, replied):
    """'Uzbek Europe' as a reply to 'Which project is this file for?'. True: handled."""
    rid = agent.store.get("pf:await") or ""
    if not rid or ASK_PROJECT not in (replied or "") or not text.strip() or text.startswith("/"):
        return False
    return bool(finish(agent, tg, rid, text.strip().splitlines()[0][:60]))
