"""Linda's "what's new", kept by herself: every Sunday evening the week's changes to her code (the git log) become a
dated section at the top of notes/linda-whats-new.md, written in Muslimbek's voice to Linda ("I added...",
"You now..."), and one line in her progress log (projects/linda.md). A week without changes writes nothing.

    python -m linda.skills.whats_new      write this week's section now"""
import datetime
import pathlib
import re
import subprocess

ROOT = pathlib.Path(__file__).resolve().parents[2]
SYSTEM = (
    "You write the weekly 'what's new' of Linda, a personal assistant, in the voice of her owner Muslimbek talking to "
    "her as to a friend: 'I added...', 'I fixed...', 'You now...', 'When I ..., you ...'. From the commit messages "
    "below (one change each), write 3 to 8 bullet points: group related commits, keep only what changes what she "
    "does or how she should work, skip pure refactors and tests unless they matter to him. Each bullet starts with "
    "a short bold title: '- **Title.** text'. Then ONE line that starts with 'LOG: ' summing up the week in one "
    "sentence for her progress log. HE is speaking TO her: 'my mailbox', 'my sheet', 'I gave you', 'you now ...'; "
    "never 'your mailbox', never 'Linda' or 'she' in the third person. Plain words, no dashes as punctuation, no "
    "emoji, and only what the commits say (do not guess timings or details).")


def commits(since, until=None, root=ROOT):
    """[(date, subject)] of the commits in [since, until) (dates), oldest first."""
    args = ["git", "-C", str(root), "log", f"--since={since} 00:00", "--pretty=format:%ad\t%s", "--date=short",
            "--reverse"]
    if until:
        args.append(f"--until={until} 00:00")
    out = subprocess.run(args, capture_output=True, text=True, timeout=30).stdout
    return [tuple(line.split("\t", 1)) for line in out.splitlines() if "\t" in line]


def write_week(agent, today=None, log=None, llm=None):
    """Writes this week's section (the commits since the last one). -> the section text, or '' for no changes."""
    today = today or datetime.date.today()
    since = (agent.store.get("whats_new:last") or str(today - datetime.timedelta(days=7)))[:10]
    items = log if log is not None else commits(since, str(today + datetime.timedelta(days=1)))
    items = [(d, s) for d, s in items if not re.match(r"(?i)(?:snapshot\b|wip\b|ci:|tests?:)", s)]
    if not items:
        agent.store.set("whats_new:last", str(today + datetime.timedelta(days=1)))
        return ""
    if llm is None:
        from linda.channels.telegram.common import llm_text
        llm = lambda s, u: llm_text(agent, s, u, temp=0.3, task="scoring")
    raw = llm(SYSTEM, "\n".join(f"{d} {s}" for d, s in items)) or ""
    bullets = [l.rstrip() for l in raw.splitlines() if l.strip().startswith("- ")]
    summary = next((l.split("LOG:", 1)[1].strip() for l in raw.splitlines() if "LOG:" in l), "")
    if not bullets:                                       # the AI was busy: the commits themselves, plainly
        bullets = [f"- {s}" for _, s in items[-8:]]
        summary = summary or f"{len(items)} changes this week."
    first, last = items[0][0], items[-1][0]
    span = first if first == last else f"{first} to {last}"
    section = f"## Week of {span}\n\n" + "\n".join(bullets) + "\n"
    data = pathlib.Path(agent.cfg.get("data_dir", "data")).expanduser()
    _prepend(data / "notes" / "linda-whats-new.md", section)
    if summary:
        _log(data / "projects" / "linda.md", f"- {today} · {summary}")
    agent.store.set("whats_new:last", str(today + datetime.timedelta(days=1)))
    return section


def _prepend(path, section):
    """Puts the section above the newest dated one (under the intro); creates the file when missing."""
    text = path.read_text(encoding="utf-8") if path.exists() else "# Linda, what's new in you\n\n"
    m = re.search(r"(?m)^## ", text)
    text = (text[:m.start()] + section + "\n" + text[m.start():]) if m else (text.rstrip() + "\n\n" + section)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _log(path, line):
    """One line at the end of the progress log (before '## Ideas')."""
    if not path.exists():
        return
    text = path.read_text(encoding="utf-8")
    i = text.find("\n## Ideas")
    text = (text[:i].rstrip() + "\n" + line + "\n" + text[i:]) if i != -1 else (text.rstrip() + "\n" + line + "\n")
    path.write_text(text, encoding="utf-8")


def job(agent):
    """Scheduler 'whats_new' (Sundays)."""
    try:
        sec = write_week(agent)
        print(f"[whats_new] {'section written' if sec else 'no changes this week'}")
    except Exception as e:
        print("[whats_new]", repr(e)[:150])
        return False
    return True


if __name__ == "__main__":
    import sys
    from dotenv import load_dotenv
    sys.path.insert(0, str(ROOT))
    load_dotenv(ROOT / ".env")
    from linda.config import load
    from linda.store import Store
    from linda.providers import build_providers

    class _A:
        pass
    a = _A()
    a.cfg = load(quiet=True)
    a.store, a.providers = Store(a.cfg["db_path"]), build_providers(a.cfg)
    print(write_week(a) or "no changes")
