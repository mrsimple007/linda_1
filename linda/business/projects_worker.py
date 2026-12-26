"""Runs inside another project's folder, as a separate process (started by projects.py). One JSON on stdin, one on stdout.

A process of its own, because both projects have modules named config and db and their own .env. It uses JobSimple's own
questions, checks and form filler, so there is one Videx implementation. Logs hold no client data."""
import base64
import json
import os
import re
import sys

import httpx
from dotenv import dotenv_values

USERS, LEADS, CHATS = "deutschjob_users", "eu_faq_leads", "eu_faq_chats"
MAX_FORM_ERRORS = 15


def rest(method, table, params, body=None):
    url, key = os.environ["SUPABASE_URL"].rstrip("/"), os.environ["SUPABASE_SERVICE_KEY"]
    r = httpx.request(method, f"{url}/rest/v1/{table}", params=params, json=body, timeout=30,
                      headers={"apikey": key, "Authorization": f"Bearer {key}", "Prefer": "return=representation"})
    r.raise_for_status()
    return r.json()


def words(name):
    return sorted(re.findall(r"\w+", re.sub(r"['ʻ‘’`ʼ]", "", name.lower())))


def answers(row):
    import crypto
    return json.loads(crypto.decrypt(row["videx_enc"])).get("answers") or {} if row.get("videx_enc") else {}


def find(q):
    """-> (row or None, answers). The linked profile, else the only one with this name. A different passport is refused."""
    owner = int(q["owner"])
    rows = rest("GET", USERS, {"select": "tg_id,owner_id,profile,videx_enc", "or": f"(tg_id.eq.{owner},owner_id.eq.{owner})"})
    q["count"] = len(rows)
    found = [r for r in rows if r["tg_id"] == q.get("pid")]
    if not found:
        for r in rows:
            a = answers(r)
            names = (f"{a.get('given', '')} {a.get('surname', '')}", (r.get("profile") or {}).get("full_name") or "")
            if any(words(n) == words(q["name"]) for n in names if n.strip()):
                found.append(r)
    if len(found) > 1:
        raise ValueError("JobSimple has two profiles with this name. Delete one of them in /profiles first.")
    if not found:
        return None, {}
    a = answers(found[0])
    mine, theirs = q["fields"].get("pass_no", ""), a.get("pass_no", "")
    if mine and theirs and re.sub(r"\W", "", mine).upper() != re.sub(r"\W", "", theirs).upper():
        raise ValueError("The passport number in JobSimple is different from mine, so I stopped. Check which one is right.")
    return found[0], a


def videx(q):
    import random

    import crypto
    import videx_spec as S
    row, a = find(q)
    if not row:
        from config import MAX_PROFILES
        if q["count"] >= MAX_PROFILES:
            raise ValueError(f"JobSimple already has {MAX_PROFILES} clients, which is its limit. Delete one in /profiles first.")
    visa = q["visa"]
    data = S.form_data(S.form_of(visa))
    added = []
    for question in S.questions(visa):                              # only empty answers are filled, never changed
        value = q["fields"].get(question.key)
        if value and question.key not in a and question.key not in S.NEVER_AI:
            ok, clean = S.check(question, value, data["rules"])
            if ok:
                a[question.key] = clean
                added.append(question.label)
    blob = {"videx_enc": crypto.encrypt(json.dumps({"v": 1, "answers": a}, ensure_ascii=False))} if added else {}
    if row:
        pid = row["tg_id"]
        if added:
            rest("PATCH", USERS, {"tg_id": f"eq.{pid}"}, blob)
    else:                                                           # one request, so a failure leaves no empty client
        pid = -random.randint(10 ** 11, 10 ** 12 - 1)               # the same kind of id as db.create_profile
        rest("POST", USERS, {}, {"tg_id": pid, "owner_id": int(q["owner"]), **blob})
    missing = [x for x in S.applicable(visa, a) if x.key not in a]
    out = {"pid": pid, "created": not row, "added": added, "missing": [x.label for x in missing],
           "must": sum(not x.opt for x in missing)}
    if missing:
        return out
    return {**out, **fill(S, visa, a)}


def fill(S, visa, a):
    from playwright.sync_api import BrowserType

    import videx_fill
    launch = BrowserType.launch
    BrowserType.launch = lambda self, **k: launch(self, **{"channel": "chrome", **k})    # the Mac's own Chrome
    labels = {x.field: x.label for x in S.questions(visa)}
    try:
        r = videx_fill.fill(S.FORMS[S.form_of(visa)]["url"], S.actions(visa, a))
    except videx_fill.FillError as e:
        return {"failed": str(e)[:400], "check": [f"{labels.get(f, f)}: {w}" for f, w in e.problems[:MAX_FORM_ERRORS]]}
    return {"pdf": base64.b64encode(r["pdf"]).decode(), "save": base64.b64encode(r["save"]).decode(),
            "check": [f"{labels.get(f, f)}: {w}" for f, w in r["problems"]]}


def profile(q):
    """The client's CV as JobSimple read it, for the drafts."""
    row, _ = find(q)
    return {"pid": row["tg_id"] if row else None, "profile": (row or {}).get("profile") or {}}


def leads(q):
    """The newest leads, one per chat. The name on a lead is what the person wrote, mostly nothing, so the name of
    their Telegram account comes from the bot's table of chats."""
    rows = rest("GET", LEADS, {"select": "*"})
    rows.sort(key=lambda r: str(r.get("created_at") or r.get("id") or ""), reverse=True)
    newest = {}
    for r in rows:
        newest.setdefault(r.get("chat_id") or id(r), r)
    rows = list(newest.values())[:int(q["limit"])]
    ids = ",".join(str(r["chat_id"]) for r in rows if r.get("chat_id"))
    chats = rest("GET", CHATS, {"select": "chat_id,client_name", "chat_id": f"in.({ids})"}) if ids else []
    names = {c["chat_id"]: c.get("client_name") for c in chats}
    keep = ("name", "goal", "language_level", "documents", "telegram_link", "created_at")
    return {"leads": [{**{k: r.get(k) for k in keep}, "account": names.get(r.get("chat_id"))} for r in rows]}


def main():
    folder = os.getcwd()
    sys.path.insert(0, folder)
    os.environ.update({k: v for k, v in dotenv_values(os.path.join(folder, ".env")).items() if v is not None})
    os.environ["LOG_FILE"] = ""                                    # JobSimple's log file belongs to its bot
    out = sys.stdout
    sys.stdout = sys.stderr                                         # nothing but the answer goes to stdout
    q = json.load(sys.stdin)
    try:
        answer = {"videx": videx, "profile": profile, "leads": leads}[q["op"]](q)
    except ValueError as e:
        answer = {"error": str(e)}
    except Exception as e:                                          # only the type: a message may hold client data
        answer = {"error": f"It did not answer ({type(e).__name__})."}
    out.write(json.dumps(answer, ensure_ascii=False))


if __name__ == "__main__":
    main()
