"""Linda learns lessons: what the owner corrected, and what went well, kept as short text rules she follows later.

  data/lessons/<name>.md   frontmatter (name, when, from, created, updated, uses, last_used) + the rule, an example,
                           and '## Before' (the previous rule, for one undo of an update)

Written by the nightly review (review()), used through block(): the few lessons whose 'when' and rule share words
with a message go into the prompts (brain, the reader, the project-file reader). Text only: Linda never writes code.
Never about money, payments, PINs, passwords, keys, deleting the owner's data, sending to other people or safety
(allowed(), checked on write AND on load). /lessons off: nothing learned or used.
Design: docs/superpowers/specs/2026-12-24-linda-lessons-design.md"""
import datetime
import pathlib
import re
import shutil

NAME = re.compile(r"^[a-z0-9-]{3,40}$")
MAX_RULE, MAX_USED, MAX_CHARS, ARCHIVE_DAYS = 400, 3, 1200, 60
HEAD = "Lessons you learned from the owner (follow them):"
FORBIDDEN = re.compile(
    r"finance (?:entr|row)|payment amount|\bpins?\b|password|\bparol|пароль|\btokens?\b|api[ _-]?key|secret key|"
    r"delete (?:all|every|his|the owner)|o'?chir\w* (?:hamma|barcha)|hammasini o'?chir|удал\w* вс|"
    r"send (?:it |them |a message )?to (?!the )(?!\w+ topic)\w+|safety|xavfsizlik|безопасност", re.I)
STOP = {"the", "a", "an", "to", "for", "on", "my", "of", "and", "or", "in", "is", "it", "its", "with", "that", "this",
        "what", "when", "his", "he", "him", "them", "they", "be", "are", "was", "never", "always", "every", "from",
        "into", "not", "as", "at", "by", "if", "do", "does", "how", "you", "your", "i", "me", "tomorrow", "today"}


def folder(agent):
    f = pathlib.Path(agent.data_dir) / "lessons"
    f.mkdir(parents=True, exist_ok=True)
    return f


def allowed(text) -> bool:
    """False for a lesson about money rows, payments, PINs, passwords, keys, deleting his data, sending to people,
    or safety. Ordinary words ('send a task to the Tasks topic', 'remove the duplicate idea') pass."""
    return not FORBIDDEN.search(text or "")


def is_off(agent) -> bool:
    return (agent.store.get("lessons:off") or "") == "1"


def set_off(agent, off) -> None:
    agent.store.set("lessons:off", "1" if off else "")


# ---------------------------------------------------------------- files
def _parse(path):
    raw = path.read_text(encoding="utf-8", errors="ignore")
    m = re.match(r"^---\n(.*?)\n---\n(.*)$", raw, re.S)
    if not m:
        return None
    meta = {}
    for line in m.group(1).splitlines():
        k, _, v = line.partition(":")
        meta[k.strip()] = v.strip()
    body, _, before = m.group(2).partition("\n## Before\n")
    rule, _, example = body.strip().partition("\n\nExample:")
    name = meta.get("name") or path.stem
    if not rule.strip() or not NAME.match(name):
        return None
    try:
        uses = int(meta.get("uses") or 0)
    except ValueError:
        uses = 0
    return {"name": name, "when": meta.get("when", ""), "rule": rule.strip(), "example": example.strip(),
            "from_": meta.get("from", ""), "created": meta.get("created", ""), "updated": meta.get("updated", ""),
            "uses": uses, "last_used": meta.get("last_used", ""), "before": before.strip()}


def _dump(agent, x):
    text = (f"---\nname: {x['name']}\nwhen: {' '.join(x['when'].split())}\nfrom: {x['from_']}\n"
            f"created: {x['created']}\nupdated: {x['updated']}\nuses: {x['uses']}\nlast_used: {x['last_used']}\n---\n"
            f"{x['rule'].strip()}\n" + (f"\nExample: {x['example'].strip()}\n" if x["example"].strip() else "")
            + (f"\n## Before\n{x['before'].strip()}\n" if x["before"].strip() else ""))
    (folder(agent) / f"{x['name']}.md").write_text(text, encoding="utf-8")


def load_all(agent) -> list:
    """Every readable lesson that passes the guard, by name. A file in bad shape is skipped, never raised."""
    out = []
    for p in sorted(folder(agent).glob("*.md")):
        try:
            x = _parse(p)
        except Exception as e:
            print(f"[lessons] {p.name}: {repr(e)[:80]}")
            continue
        if x and allowed(f"{x['when']} {x['rule']} {x['example']}"):
            out.append(x)
    return out


def _get(agent, name):
    p = folder(agent) / f"{name}.md"
    return _parse(p) if p.exists() else None


def write(agent, name, when, rule, example, from_) -> tuple:
    """-> ("created" | "updated", name). ValueError: a bad name, a rule over MAX_RULE, or a forbidden topic."""
    rule, when, example = str(rule or "").strip(), str(when or "").strip(), str(example or "").strip()
    if not NAME.match(name or ""):
        raise ValueError(f"bad name: {name!r}")
    if not rule or len(rule) > MAX_RULE:
        raise ValueError("the rule is empty or too long")
    if not allowed(f"{when} {rule} {example}"):
        raise ValueError("touches money or safety")
    today = str(datetime.date.today())
    old = _get(agent, name)
    if old:
        old.update(when=when or old["when"], before=old["rule"], rule=rule, example=example or old["example"],
                   updated=today)
        _dump(agent, old)
        return "updated", name
    _dump(agent, {"name": name, "when": when, "rule": rule, "example": example, "from_": from_, "created": today,
                  "updated": today, "uses": 0, "last_used": "", "before": ""})
    return "created", name


def remove(agent, name) -> bool:
    p = folder(agent) / f"{name}.md"
    if not NAME.match(name or "") or not p.exists():
        return False
    p.unlink()
    return True


def restore_before(agent, name) -> bool:
    """Undo an update: the previous rule comes back."""
    x = _get(agent, name)
    if not x or not x["before"]:
        return False
    x["rule"], x["before"] = x["before"], ""
    _dump(agent, x)
    return True


def archive_unused(agent, today, days=ARCHIVE_DAYS) -> list:
    """Lessons not used (or changed) for `days`: moved to lessons/archive/. -> their names."""
    moved = []
    for x in load_all(agent):
        last = x["last_used"] or x["updated"] or x["created"]
        try:
            age = (today - datetime.date.fromisoformat(last[:10])).days
        except ValueError:
            continue
        if age > days:
            dest = folder(agent) / "archive"
            dest.mkdir(exist_ok=True)
            shutil.move(str(folder(agent) / f"{x['name']}.md"), str(dest / f"{x['name']}.md"))
            moved.append(x["name"])
    return moved


# ---------------------------------------------------------------- using them
def _words(s):
    """Lower-case words (Uzbek apostrophes kept: noto'g'ri), short and common ones dropped. tools.tasks._norm would
    glue words across a line break ('export\\nqildim')."""
    return {w for w in re.findall(r"\w+(?:['ʻ’]\w+)*", str(s or "").lower()) if len(w) > 2 and w not in STOP}


def relevant(agent, text, k=MAX_USED) -> list:
    """The lessons whose trigger words ('when') or rule share words with the message, best first."""
    if is_off(agent) or not (text or "").strip():
        return []
    msg, scored = _words(text), []
    for x in load_all(agent):
        when, rule = _words(x["when"]), _words(x["rule"])
        hit_when, hit_all = len(msg & when), len(msg & (when | rule))
        if hit_when >= 1 or hit_all >= 2:
            scored.append((hit_when * 2 + hit_all, x))
    scored.sort(key=lambda s: -s[0])
    out, size = [], 0
    for _, x in scored[:k]:
        size += len(x["rule"]) + len(x["name"]) + 6
        if size > MAX_CHARS:
            break
        out.append(x)
    return out


def block(agent, text) -> str:
    """The prompt text for this message ('' when none or off). Each lesson used is counted once."""
    found = relevant(agent, text)
    if not found:
        return ""
    today = str(datetime.date.today())
    for x in found:
        x.update(uses=x["uses"] + 1, last_used=today)
        _dump(agent, x)
    return HEAD + "\n" + "\n".join(f"- ({x['name']}) {x['rule']}" for x in found)


# ---------------------------------------------------------------- signals (during the day, no AI)
MAX_SIGNALS, SIGNAL_TEXT, WRONG_WINDOW_S = 50, 600, 600
CORRECTION = re.compile(r"^\s*(?:no\b[,.!:]|no\s+(?:that|it|this|not)|wrong\b|not that\b|that'?s not\b|that'?s wrong|"
                        r"it'?s wrong|noto['ʻ’]?g['ʻ’]?ri|yo['ʻ’]?q[,.!:]|неправильно|не то\b|нет[,.!:]|неверно)", re.I)
YES_NO = re.compile(r"\byes\b.*\bno\b|\bno\b.*\byes\b|\?\s*$|\bha\b.*\byo['ʻ’]?q\b|\bда\b.*\bнет\b", re.I | re.S)


def is_correction(text, prev_reply) -> bool:
    """The owner says Linda got it wrong ('no, that's wrong', 'noto'g'ri', 'неправильно'). A 'no' that answers
    Linda's own yes/no question is an answer, not a correction."""
    t = (text or "").strip()
    if not t or YES_NO.search((prev_reply or "").strip()[-300:]):
        return False
    return bool(CORRECTION.match(t))


def signal(agent, kind, **data) -> None:
    """Notes one correction for tonight's review (kv lessons:signals:<date>, the last MAX_SIGNALS). Never raises:
    a note must never stop the message it came from."""
    try:
        _signal(agent, kind, data)
    except Exception as e:
        print("[lessons] signal:", repr(e)[:120])


def _signal(agent, kind, data):
    import json
    import time
    if is_off(agent):
        return
    key = f"lessons:signals:{datetime.date.today()}"
    try:
        items = json.loads(agent.store.get(key) or "[]")
    except ValueError:
        items = []
    cut = lambda v: v[:SIGNAL_TEXT] if isinstance(v, str) else ([cut(x) for x in v] if isinstance(v, list) else v)  # noqa: E731
    items.append({"kind": kind, "at": time.time(), **{k: cut(v) for k, v in data.items()}})
    agent.store.set(key, json.dumps(items[-MAX_SIGNALS:], ensure_ascii=False))


def signals(agent, day) -> list:
    import json
    try:
        return json.loads(agent.store.get(f"lessons:signals:{day}") or "[]")
    except ValueError:
        return []


def on_message(agent, text) -> None:
    """Router hook: a correction of Linda's last Telegram answer (within WRONG_WINDOW_S) is noted. Never raises."""
    try:
        if is_off(agent):
            return
        from linda.memory import history
        last = history.turns(agent.cfg, datetime.date.today(), "telegram")
        if not last:
            return
        prev = last[-1]
        age = (datetime.datetime.now() - datetime.datetime.fromisoformat(prev["ts"])).total_seconds()
        if age <= WRONG_WINDOW_S and is_correction(text, prev["reply"]):
            signal(agent, "wrong", message=prev["user_text"], reply=prev["reply"], correction=text)
    except Exception as e:
        print("[lessons] signal:", repr(e)[:120])
