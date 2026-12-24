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
import datetime
import pathlib
import re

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
    n = len(cases)
    added = 0
    today = datetime.date.today()
    for i in range(days, -1, -1):
        for t in history.turns(agent.cfg, today - datetime.timedelta(days=i)):
            if t["channel"] not in ("telegram", None) or len(cases) - n + added >= limit:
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

