"""Where positions come from: Jobbnorge (PhDs and jobs), NAV's job feed (Norway), the Bundesagentur für Arbeit
(Germany). Each returns plain dicts: id, kind (PhD / Job), title, employer, department, deadline, link (+ text)."""
import datetime
import html as htmllib
import re

import requests

from linda.skills.applications.dates import ad_deadline, parse_deadline

SEARCH = "https://publicapi.jobbnorge.no/v3/jobs"           # every open job matching a term, in one response
AD = "https://id.jobbnorge.no/api/joblisting"               # the ad text the job page loads by JavaScript
TERMS = ("phd", "stipendiat", "doctoral", "research fellow", "fellowship", "candidate")
JOB_URL = "https://www.jobbnorge.no/en/available-jobs/job/{}"
SHORT = {"norwegian university of science and technology": "NTNU", "ntnu": "NTNU", "university of oslo": "Uni Oslo",
         "uit the arctic university of norway": "UiT", "uit": "UiT", "university of stavanger": "Uni Stavanger",
         "university of bergen": "Uni Bergen", "norwegian university of life sciences": "Uni of Life Sciences",
         "university of agder": "University of Agder", "university of south-eastern norway": "USN",
         "oslomet": "OsloMet", "nord university": "Nord University", "university of inland norway": "INN"}
_UA = {"User-Agent": "Mozilla/5.0 (Linda personal assistant)"}


# ------------------------------------------------------------------ Jobbnorge
def open_positions(today=None):
    today = today or datetime.date.today()
    seen = {}
    for term in TERMS:
        r = requests.get(SEARCH, params={"OrderBy": "Published", "Period": "All", "language": 2, "term": term,
                                         "page": 1}, headers=_UA, timeout=30)
        r.raise_for_status()
        for j in r.json().get("jobs", []):
            seen[j["id"]] = j
    out = []
    for j in seen.values():
        title, typ = j.get("title", ""), ((j.get("jobType") or {}).get("name") or "").lower()
        if "postdoc" in title.lower() or "postdok" in typ:
            continue
        if not ("stipendiat" in typ or re.search(r"\bph\.?\s?d\b|doctoral|stipendiat", title, re.I)):
            continue
        dl = parse_deadline(j.get("deadline"))
        if not dl or dl <= today:                         # open = deadline after today
            continue
        out.append({"id": str(j["id"]), "title": title.strip(), "employer": (j.get("employer") or "").strip(),
                    "department": (j.get("department") or "").strip(), "deadline": dl,
                    "link": JOB_URL.format(j["id"])})
    return sorted(out, key=lambda x: x["deadline"])


# ------------------------------------------------------------------ jobs, not only PhDs
ML_TITLE = re.compile(r"machine[- ]?learning|maskinlæring|data ?scien|dataforsk|\bML\b|\bAI\b|\bKI\b|artificial "
                      r"intelligence|kunstig intelligens|künstliche intelligenz|\bLLMs?\b|language model|språkmodell|"
                      r"sprachmodell|deep learning|computer vision|bildverarbeitung|\bNLP\b|natural language|MLOps|"
                      r"data engineer|research engineer|forskningsingeniør|applied scientist|recommend", re.I)
PHD_TITLE = re.compile(r"\bph\.?\s?d\b|stipendiat|doktorgrad|doctoral|doktorand|promotion|wissenschaftliche[rn]? "
                       r"mitarbeiter|research associate", re.I)
NOT_FOR_HIM = re.compile(r"postdo|werkstudent|praktik|praktikant|internship|\bintern\b|ausbildung|abschlussarbeit|"
                         r"masterarbeit|bachelorarbeit|master thesis|bachelor thesis|studentische|trainee|"
                         r"professor|lektor|lecturer|head of|director|teamleiter|teamleder|leiter |lead\b|principal", re.I)
JOB_TERMS = ("machine learning", "maskinlæring", "data scientist", "artificial intelligence", "kunstig intelligens",
             "AI engineer", "LLM", "deep learning", "computer vision")


def kind_of(title):
    return "PhD" if PHD_TITLE.search(title or "") else "Job"


def jobbnorge_jobs(today=None):
    """ML / AI / data jobs on Jobbnorge (universities, hospitals, institutes, public sector)."""
    today = today or datetime.date.today()
    seen = {}
    for term in JOB_TERMS:
        r = requests.get(SEARCH, params={"OrderBy": "Published", "Period": "All", "language": 2, "term": term,
                                         "page": 1}, headers=_UA, timeout=30)
        r.raise_for_status()
        for j in r.json().get("jobs", []):
            seen[j["id"]] = j
    out = []
    for j in seen.values():
        title = (j.get("title") or "").strip()
        if not ML_TITLE.search(title) or NOT_FOR_HIM.search(title) or PHD_TITLE.search(title):
            continue                                      # PhDs come from open_positions
        dl = parse_deadline(j.get("deadline"))
        if not dl or dl <= today:
            continue
        out.append({"id": str(j["id"]), "kind": "Job", "title": title, "employer": (j.get("employer") or "").strip(),
                    "department": (j.get("department") or "").strip(), "deadline": dl, "link": JOB_URL.format(j["id"])})
    return out


# ------------------------------------------------------------------ Germany: Bundesagentur für Arbeit
# The Federal Employment Agency's public job search (https://jobsuche.api.bund.dev): jobs and research posts all
# over Germany. Searches return titles; the full ad is one more call. German ads rarely give a deadline.
BA = "https://rest.arbeitsagentur.de/jobboerse/jobsuche-service"
BA_KEY = {"X-API-Key": "jobboerse-jobsuche"}           # the public key the API documents
BA_TERMS = ("Doktorand Machine Learning", "Doktorand Künstliche Intelligenz", "PhD Machine Learning",
            "Wissenschaftlicher Mitarbeiter Machine Learning", "Wissenschaftlicher Mitarbeiter KI",
            "Machine Learning Engineer", "Data Scientist", "AI Engineer", "LLM", "NLP", "Computer Vision", "MLOps",
            "Deep Learning")
BA_DAYS = 30


def ba_positions(today=None, days=BA_DAYS):
    today = today or datetime.date.today()
    seen = {}
    for term in BA_TERMS:
        try:
            r = requests.get(BA + "/pc/v6/jobs", params={"was": term, "size": 100, "page": 1,
                                                         "veroeffentlichtseit": days, "angebotsart": 1},
                             headers=BA_KEY, timeout=30)
            r.raise_for_status()
        except Exception as e:
            print("[phd] BA", term, repr(e)[:100])
            continue
        for j in r.json().get("ergebnisliste") or []:
            seen[j.get("referenznummer")] = j
    out = []
    for ref, j in seen.items():
        title = (j.get("stellenangebotsTitel") or "").strip()
        if not ref or not (ML_TITLE.search(title) or PHD_TITLE.search(title)) or NOT_FOR_HIM.search(title):
            continue
        place = ((j.get("stellenlokationen") or [{}])[0].get("adresse") or {}).get("ort", "")
        out.append({"id": "ba:" + ref, "kind": kind_of(title), "title": title, "employer": (j.get("firma") or "").strip(),
                    "department": place, "deadline": None, "place": place,
                    "link": f"https://www.arbeitsagentur.de/jobsuche/jobdetail/{ref}",   # readable again for letters
                    "apply": j.get("externeURL") or ""})
    print(f"[phd] BA: {len(seen)} ads, {len(out)} ML/AI or doctoral, no student jobs")
    return out


def ba_text(ref):
    """The full ad text of one Bundesagentur ad (refnr) -> (text, deadline or None)."""
    import base64
    r = requests.get(f"{BA}/pc/v4/jobdetails/{base64.b64encode(ref.encode()).decode()}", headers=BA_KEY, timeout=30)
    r.raise_for_status()
    d = r.json()
    text = "\n\n".join(x for x in (d.get("stellenangebotsTitel"), d.get("firma"), d.get("stellenangebotsBeschreibung"))
                        if x)
    return text, ad_deadline(text)


def ad_text(j):
    """(full ad text, reference number) for any found position: Jobbnorge, NAV or Bundesagentur."""
    if j.get("text"):
        return j["text"], ""
    if j["id"].startswith("ba:"):
        text, dl = ba_text(j["id"][3:])
        j["deadline"] = j.get("deadline") or dl
        return text, ""
    return ad(j["id"])


# ------------------------------------------------------------------ NAV (arbeidsplassen.nav.no)
# NAV's public job feed (https://navikt.github.io/pam-stilling-feed/): every job ad in Norway except Finn.no ones,
# research institutes and companies too. Free, with a public token that rotates (fetched each time). The feed only
# moves forward: the first scan starts NAV_DAYS back, later scans continue where the last one stopped.
NAV = "https://pam-stilling-feed.nav.no"
NAV_DAYS = 45
NAV_TITLE = re.compile(r"\bph\.?\s?d\b|stipendiat|doktorgrad|doctoral", re.I)


def _nav_headers():
    tok = re.search(r"eyJ[\w.-]+", requests.get(NAV + "/api/publicToken", timeout=20).text)
    if not tok:
        raise RuntimeError("NAV did not give a token")
    return {"Authorization": f"Bearer {tok[0]}", "Accept": "application/json"}


def nav_ad(uuid, headers=None):
    """One NAV ad -> {id, title, employer, deadline, link, apply, text, source}."""
    e = requests.get(f"{NAV}/api/v1/feedentry/{uuid}", headers=headers or _nav_headers(), timeout=30).json()
    a = e.get("ad_content") or {}
    due = parse_deadline(a.get("applicationDue")) or (
        datetime.date.fromisoformat(a["expires"][:10]) if a.get("expires") else None)
    return {"id": "nav:" + uuid, "title": (a.get("title") or "").strip(),
            "employer": ((a.get("employer") or {}).get("name") or "").strip(), "department": "", "deadline": due,
            "link": f"https://arbeidsplassen.nav.no/stillinger/stilling/{uuid}",
            "apply": a.get("applicationUrl") or a.get("sourceurl") or "",
            "text": _clean(a.get("description") or ""), "source": (a.get("source") or "").lower()}


def nav_positions(store=None, today=None, max_pages=400):
    """Open PhD ads on NAV that are not Jobbnorge copies (those come from the Jobbnorge scan)."""
    import email.utils
    today = today or datetime.date.today()
    h = _nav_headers()
    nxt = store.get("phd:nav_next") if store is not None else None
    if nxt:
        r = requests.get(NAV + nxt, headers=h, timeout=60)
    else:
        since = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=NAV_DAYS)
        r = requests.get(NAV + "/api/v1/feed", headers={**h, "If-Modified-Since": email.utils.format_datetime(since)},
                         timeout=60)
    hits, pages, page = {}, 0, None
    while True:
        d = r.json()
        pages += 1
        page = d.get("id") or page
        for it in d.get("items") or []:
            fe = it.get("_feed_entry") or {}
            title = it.get("title") or ""
            if fe.get("status") == "ACTIVE" and (NAV_TITLE.search(title) or ML_TITLE.search(title)) \
                    and not NOT_FOR_HIM.search(title):
                hits[fe["uuid"]] = title
            elif fe.get("uuid") in hits and fe.get("status") != "ACTIVE":
                hits.pop(fe["uuid"])                      # stopped later in the feed
        if not d.get("next_url") or pages >= max_pages:
            break
        r = requests.get(NAV + d["next_url"], headers=h, timeout=60)
    if store is not None and page:
        store.set("phd:nav_next", f"/api/v1/feed/{page}")   # the next scan starts from this page
    out = []
    for uuid in hits:
        try:
            j = nav_ad(uuid, h)
        except Exception as e:
            print("[phd] nav ad", uuid, repr(e)[:100])
            continue
        if "jobbnorge" in (j["apply"] + j["source"]).lower() or not j["deadline"] or j["deadline"] <= today:
            continue
        j["kind"] = kind_of(j["title"])
        out.append(j)
    print(f"[phd] NAV: {pages} pages, {len(hits)} PhD or ML/AI ads, {len(out)} open and not on Jobbnorge")
    return sorted(out, key=lambda x: x["deadline"])


def _clean(h):
    h = re.sub(r"(?i)<br\s*/?>|</p>|</li>|</h\d>", "\n", h or "")
    h = re.sub(r"(?i)<li[^>]*>", "- ", h)
    return re.sub(r"[ \t]+", " ", htmllib.unescape(re.sub(r"<[^>]+>", "", h))).strip()


def ad(job_id):
    """-> (full ad text, application reference number). English when the ad has it, else Norwegian."""
    for lang in (2, 1):
        r = requests.get(AD, params={"jobId": job_id, "languageId": lang}, headers=_UA, timeout=30)
        if r.status_code != 404:
            break
    r.raise_for_status()
    text = "\n\n".join(f"{c.get('heading') or ''}\n{_clean(c.get('text'))}".strip()
                       for c in r.json().get("components", []))
    ref = ""
    try:
        ref = requests.get(AD + "/job-info", params={"jobId": job_id, "languageId": lang}, headers=_UA,
                           timeout=30).json().get("internalReference") or ""
    except Exception:
        pass
    return re.sub(r"\n{3,}", "\n\n", text), ref


def short_uni(employer):
    e = re.sub(r"\s*\(.*?\)", "", employer).strip().lower()
    for part in [e, e.split(",")[0]] + [x.strip() for x in re.split(r"\s+[-–]\s+", e)]:   # "NTNU - Norwegian ..."
        if part in SHORT:
            return SHORT[part]
    return employer
