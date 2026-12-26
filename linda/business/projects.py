"""Linda's connection to MrSimple's other bots on this Mac: JobSimple (Videx, CVs) and 2_uzb_EU (new leads).

'<client> videx'  finds or creates the client in JobSimple, copies the data Linda has into the empty answers, and says
                  what is missing. When nothing is missing, JobSimple's own filler makes the Videx PDF.
'<client> cv'     uses the CV that JobSimple has already read, when there is one.
'lidlar'          the newest leads that the Uzbek Europe bot saved.

No change is needed in either project: their own code and .env are used in their own folder (projects_worker.py)."""
import base64
import datetime
import html
import json
import os
import pathlib
import re
import subprocess
import sys
import time

WORKER = pathlib.Path(__file__).with_name("projects_worker.py")
HOME = pathlib.Path(__file__).resolve().parents[3]                # NEWER_PROJECTS
FOLDERS = {"jobsimple": ("JOBSIMPLE_DIR", "JobSimple"), "leads": ("UZB_EU_DIR", "2_uzb_EU")}
TIMEOUT = 240
SCHEMA = """create table if not exists client_links (client_id integer primary key, jobsimple_pid integer not null, ts real);
delete from client_links where ts < (select created_ts from clients where id=client_id);"""
# JobSimple's form supports these two visa types; other courses get Linda's own answer sheet
OTHER_VISA = re.compile(r"ausbildung|bachelor|master|magistr|bakalavr|studi(?:um|enkolleg)|universit|au.?pair|fsj|bfd", re.I)
LEADS = re.compile(r"^\s*(?:new leads|leads|(?:yangi )?lid(?:lar)?|новые лиды|лиды)\s*[.!]?\s*$", re.I)
SURNAME = re.compile(r"(ov|ev|ova|eva|yev|yeva)$", re.I)


class ProjectError(Exception):
    """A message that can be shown to the owner."""


def call(project, **q):
    var, name = FOLDERS[project]
    folder = pathlib.Path(os.getenv(var) or HOME / name).expanduser()
    if not (folder / ".env").is_file():
        raise ProjectError(f"I can't find the {name} folder on this Mac.")
    env = {k: os.environ[k] for k in ("PATH", "HOME", "LANG", "TMPDIR") if k in os.environ}      # not Linda's own keys
    try:
        r = subprocess.run([sys.executable, str(WORKER)], input=json.dumps(q).encode(), capture_output=True,
                           cwd=folder, env=env, timeout=TIMEOUT)
        a = json.loads(r.stdout)
    except subprocess.TimeoutExpired:
        raise ProjectError(f"{name} took too long. Try again.")
    except ValueError:
        raise ProjectError(f"{name} did not answer.")
    if a.get("error"):
        raise ProjectError(a["error"])
    return a


def _link(svc, cid, pid=None):
    con = svc._con()
    try:
        con.executescript(SCHEMA)
        if pid:
            con.execute("insert or replace into client_links values (?,?,?)", (cid, pid, time.time()))
            con.commit()
        row = con.execute("select jobsimple_pid from client_links where client_id=?", (cid,)).fetchone()
        return row[0] if row else None
    finally:
        con.close()


def fields(client):
    """Linda's data under JobSimple's question keys. Only what is certain: the address and the nationality are asked there."""
    def day(iso):
        m = re.fullmatch(r"(\d{4})-(\d\d)-(\d\d)", iso or "")
        return f"{m[3]}.{m[2]}.{m[1]}" if m else ""
    out = {"dob": day(client["dob"]), "pass_no": client["passport"], "pass_until": day(client["passport_valid"]),
           "phone": client["phone"], "email": client["email"]}
    last = [w for w in client["name"].split() if SURNAME.search(w)]
    if len(last) == 1 and len(client["name"].split()) == 2:
        out["surname"], out["given"] = last[0], next(w for w in client["name"].split() if w != last[0])
    return {k: v for k, v in out.items() if v}


def _ask(svc, client, owner, op, **q):
    a = call("jobsimple", op=op, owner=os.getenv("JOBSIMPLE_OWNER") or owner, name=client["name"],
             pid=_link(svc, client["id"]), fields=fields(client), **q)
    if a.get("pid"):
        _link(svc, client["id"], a["pid"])
    return a


def visa_of(client, words=""):
    """'language', 'skilled', or None when JobSimple has no form for this course."""
    if re.search(r"\b(work|job|ish|skilled)\b", words, re.I):
        return "skilled"
    if re.search(r"\b(language|til|sprach\w*)\b", words, re.I):
        return "language"
    return None if OTHER_VISA.search(client["course"] or "") else "language"


def videx(svc, client, owner, visa, folder):
    """-> (files, JobSimple's answer)"""
    a = _ask(svc, client, owner, "videx", visa=visa)
    files = []
    folder.mkdir(parents=True, exist_ok=True)
    name = re.sub(r"[^\w .-]+", "", client["name"]).strip()
    for key, ext in (("pdf", "pdf"), ("save", "json")):
        if a.get(key):
            files.append(folder / f"{name} - Videx.{ext}")
            files[-1].write_bytes(base64.b64decode(a[key]))
    return files, a


def cv_facts(svc, client, owner):
    """The CV JobSimple has read, as text for the drafts; '' when it has none."""
    try:
        p = _ask(svc, client, owner, "profile")["profile"]
    except ProjectError:
        return ""
    p = {k: v for k, v in p.items() if v and k not in ("full_name", "phone", "email")}
    return json.dumps(p, ensure_ascii=False) if p else ""


def _known(value):
    """The bot writes 'unknown' when the person did not say it."""
    v = " ".join(str(value or "").split())
    return "" if re.fullmatch(r"(unknown|not stated|n/?a|null|-)?\.?", v, re.I) else v


def _day(stamp):
    try:
        return f"{datetime.datetime.fromisoformat(str(stamp).replace('Z', '+00:00')).astimezone():%d.%m.%Y}"
    except ValueError:
        return ""


def lead_card(r):
    """-> (heading, lines): the name and the day above, then only what is known"""
    from linda.channels.telegram.telegram import esc
    link = _known(r.get("telegram_link"))
    user = re.search(r"t\.me/(\w+)$", link)
    handle = f"@{user.group(1)}" if user else ""
    name = _known(r.get("name")) or _known(r.get("account"))
    lines = [f"{label}: {esc(_known(r.get(k)))}" for k, label in (("goal", "Goal"), ("language_level", "Language"),
                                                                ("documents", "Documents")) if _known(r.get(k))]
    if link:
        lines.append(handle if handle and name else f'<a href="{html.escape(link)}">Open the chat</a>')
    return " · ".join(x for x in (name or handle or "No name", _day(r.get("created_at"))) if x), lines


def telegram_leads(tg, text):
    if not LEADS.match(text):
        return False
    try:
        rows = call("leads", op="leads", limit=10)["leads"]
    except ProjectError as e:
        tg.send_styled("Leads", icon="✋", intro=str(e))
        return True
    tg.send_styled("Leads", [lead_card(r) for r in rows], icon="📥",
                   intro="The newest first. To add one as a client, write: new client, then the name and details."
                   if rows else "No leads yet.")
    return True
