"""'<client> tls', '<client> proton', '<client> expatrio': start that step from the client's saved data.

Mail      '<client> mail name@gmail.com password' saves an address that was opened by hand.
Termin    '<client> termin' opens TLS and fills in the saved login. Finding and booking the date stays with a person.
TLS       opens the TLScontact site in Chrome on this Mac and fills in the e-mail and a new password on its sign-up
          form. A person checks it, solves the captcha, presses the button and opens the link in the e-mail.
Proton    gives the client an address of the agency's own (client_mail.py), saves it and ticks the step. Until that is
          set up, only a card with the data: Proton's terms close accounts registered by automated methods.
Expatrio  only a card with the data: its terms do not allow using an account for another person.
Nothing here presses a button on a site, and the TLS and Expatrio steps are ticked only when the owner says so.
"""
import re
import secrets
import sqlite3
import string
import threading
import time
from urllib.parse import urlparse

from linda.business import client_mail

TLS_URL = "https://visas-de.tlscontact.com/en-us/country/uz/vac/uzTAS2de"
TLS_HOST = "tlscontact.com"
TLS_STEP, TLS_SERVICE = 4, "TLS"
MAIL_STEP, MAIL_SERVICE = 3, "Mail"
KEEP_OPEN = 60 * 60                       # seconds the window waits for the person

SERVICES = [("tls", r"tls\w*"), ("proton", r"proton\w*|протон\w*|(?:new|yangi|новая) (?:mail|pochta|почта)"),
            ("expatrio", r"expa\w{2,3}io\w*|ekspatrio\w*|экспатрио\w*")]
OWN = re.compile(r"\b(own|o['ʻ‘’]?zi(?:ning)?|свой|своя)\b", re.I)          # 'Dilnoza tls own': the client's own e-mail
# words that may stand beside the name and the service; any other word means the message is about something else
FILLER = re.compile(r"\b(client|klient|mijoz|клиент\w*|for|uchun|для|open|och|ochib|ber|qil|открой|сделай|create|make|"
                    r"account|akkaunt|akaunt|аккаунт|hisob\w*|mail|pochta|почта|please|iltimos)\b", re.I)
SCHEMA = """create table if not exists client_forms (
  client_id integer not null, service text not null, login text default '', password text default '', ts real,
  primary key (client_id, service));
delete from client_forms where ts < (select created_ts from clients where id=client_id);"""
NEEDS = {"proton": ("name",), "tls": ("email", "name", "dob", "passport", "phone"),
         "expatrio": ("email", "name", "dob", "passport", "passport_valid", "address", "phone")}
LABELS = {"email": "e-mail", "name": "name", "dob": "date of birth", "passport": "passport number",
          "passport_valid": "passport validity", "address": "address", "phone": "phone"}


# words of ordinary messages ('my cv', 'phd letter', 'new termin'): never a client's name, however short the match
NOT_NAMES = re.compile(r"\b(my|me|mine|this|that|the|all|new|show|send|open|get|give|find|job|jobs|phd|norway|letter|doctor|dentist|today|"
                       r"tomorrow|mening|menga|mana|bu|yangi|och|ochib|ko'?rsat|yubor|bugun|ertaga|мой|моё|мне|это|новый|покажи|отправь)\b", re.I)


def is_name(name):
    """Could these words be a client's name? Linda's search takes the start of a word, so 'my' would find 'Myrza'."""
    words = name.split()
    return bool(words) and not NOT_NAMES.search(name) and all(len(re.sub(r"[^\w]|\d|_", "", w)) >= 3 for w in words)


def command(text):
    """'Dilnoza tls' -> ('tls', 'Dilnoza'); None when the message is anything else."""
    t = re.sub(r"[.,!:]+", " ", text).strip()
    if "\n" in t or "?" in t or "/" in t:
        return None
    found = [(k, rx) for k, rx in SERVICES if re.search(rf"\b(?:{rx})\b", t, re.I)]
    if len(found) != 1:
        return None
    rest = re.sub(rf"\b(?:{found[0][1]})\b", " ", t, flags=re.I)
    name = " ".join(FILLER.sub(" ", OWN.sub(" ", rest)).split())
    return (found[0][0], name) if len(name.split()) <= 4 and (not name or is_name(name)) else None


def password():
    abc = string.ascii_letters + string.digits
    while True:
        p = "".join(secrets.choice(abc) for _ in range(15)) + secrets.choice("!#%+-=")
        if re.search(r"[a-z]", p) and re.search(r"[A-Z]", p) and re.search(r"\d", p):
            return p


def _con(svc):
    con = svc._con()
    con.executescript(SCHEMA)
    con.row_factory = sqlite3.Row
    return con


def pending(svc, cid, service, login):
    """The password for this account: the same one until the account is confirmed, so a second try matches the first."""
    con = _con(svc)
    try:
        r = con.execute("select login, password from client_forms where client_id=? and service=?", (cid, service)).fetchone()
        if r and r["login"] == login:
            return r["password"]
        pw = password()
        con.execute("insert or replace into client_forms values (?,?,?,?,?)", (cid, service, login, pw, time.time()))
        con.commit()
        return pw
    finally:
        con.close()


def confirm(svc, cid, steps):
    """The TLS step was marked done: move the login that was filled in to the client's accounts."""
    if TLS_STEP not in steps:
        return
    con = _con(svc)
    try:
        r = con.execute("select login, password from client_forms where client_id=? and service=?",
                        (cid, TLS_SERVICE)).fetchone()
    finally:
        con.close()
    if not r:
        return
    svc.update(cid, {"accounts": [{"service": TLS_SERVICE, "login": r["login"], "password": r["password"]}]})
    con = _con(svc)
    try:
        con.execute("delete from client_forms where client_id=? and service=?", (cid, TLS_SERVICE))
        con.commit()
    finally:
        con.close()


def make_mail(svc, cid, name):
    """Give the client an address, save it and tick the step. -> the address"""
    if not client_mail.settings():
        con = _con(svc)
        try:
            address = client_mail.plus_address(name, [r["login"] for r in con.execute("select login from client_accounts")])
        finally:
            con.close()
        svc.update(cid, {"accounts": [{"service": MAIL_SERVICE, "login": address, "password": ""}], "steps_done": [MAIL_STEP]})
        return address
    used = client_mail.taken()
    con = _con(svc)
    try:
        r = con.execute("select login from client_forms where client_id=? and service=?", (cid, MAIL_SERVICE)).fetchone()
    finally:
        con.close()
    # a try that was cut off (or undone in Linda) left the address here: go on with it instead of making a second one
    address = r["login"] if r else client_mail.free_address(name, used)
    pw = pending(svc, cid, MAIL_SERVICE, address)
    if address.split("@")[0] not in used:
        client_mail.create(address, name, pw)
    svc.update(cid, {"accounts": [{"service": MAIL_SERVICE, "login": address, "password": pw}], "steps_done": [MAIL_STEP]})
    return address


BY_HAND = re.compile(r"^\s*(.{2,60}?)\s+(?:e-?mail|mail|pochta\w*|proton\w*|почта)\s*:?\s+([\w.+-]+@[\w-]+(?:\.[\w-]+)+)"
                     r"(?:\s*[/,:]?\s*(\S+))?\s*$", re.I)


def saved_by_hand(text):
    """'Dilnoza mail new@gmail.com Secret1' -> ('Dilnoza', address, password)"""
    m = BY_HAND.match(text)
    return (m.group(1), m.group(2), m.group(3)) if m and m.group(3) and "\n" not in text.strip() \
        and is_name(FILLER.sub(" ", m.group(1))) else None


def save_mail(svc, tg, text):
    from linda.channels.telegram.telegram import esc
    name, address, pw = saved_by_hand(text)
    c, err = svc.find(FILLER.sub(" ", name))
    if err:
        return False
    svc.update(c["id"], {"accounts": [{"service": MAIL_SERVICE, "login": address, "password": pw}], "steps_done": [MAIL_STEP]})
    tg.send_styled(c["name"], [("E-mail", [esc(address)])], icon="📬", intro="Saved with the client's accounts"
                   + (" with its password" if pw else "") + ", and step 3 is ticked. Wrong? Say 'undo client'.")
    return True


# ---------------- the browser ----------------
def fill_signup(page, login, pw):
    """Fill the sign-up form if this page shows one. Login forms (one password field) are left alone. True if filled."""
    if not re.search(rf"(^|\.){re.escape(TLS_HOST)}$", urlparse(page.url).hostname or ""):
        return False
    mails = [x for x in page.locator("input[type=email], input[name*=email i], input[id*=email i]").all() if x.is_visible()]
    pws = [x for x in page.locator("input[type=password]").all() if x.is_visible()]
    if not mails or not pws or (len(pws) < 2 and not re.search(r"regist|sign-?up", page.url, re.I)):
        return False
    if any(x.input_value() for x in mails + pws):
        return False                       # already filled, or the person is typing
    for x in mails:
        x.fill(login)
    for x in pws:
        x.fill(pw)
    return True


def fill_login(page, login, pw):
    """Fill the sign-in form (one password field) of TLS. Never presses the button. True if filled."""
    if not re.search(rf"(^|\.){re.escape(TLS_HOST)}$", urlparse(page.url).hostname or "") or re.search(r"regist|sign-?up", page.url, re.I):
        return False
    names = [x for x in page.locator("input[type=email], input[name*=email i], input[name*=user i]").all() if x.is_visible()]
    pws = [x for x in page.locator("input[type=password]").all() if x.is_visible()]
    if len(names) != 1 or len(pws) != 1 or names[0].input_value() or pws[0].input_value():
        return False
    names[0].fill(login)
    pws[0].fill(pw)
    return True


def _browse(login, pw, state, fill=None):
    try:
        from playwright.sync_api import sync_playwright
        with sync_playwright() as p:
            browser = p.chromium.launch(channel="chrome", headless=False)
            ctx = browser.new_context(no_viewport=True)          # empty: no other client is signed in here
            ctx.new_page().goto(TLS_URL, wait_until="domcontentloaded", timeout=60000)
            state["ok"] = True
            state["ready"].set()
            end = time.time() + KEEP_OPEN
            while ctx.pages and time.time() < end:
                for page in ctx.pages:
                    try:
                        (fill or fill_signup)(page, login, pw)
                    except Exception:
                        pass               # the page is loading or was closed
                ctx.pages and ctx.pages[0].wait_for_timeout(1000)
            browser.close()
    except Exception as e:
        print("[clients] TLS window:", type(e).__name__)          # no address or login in the log
    finally:
        state["ready"].set()


def open_tls(login, pw, fill=None):
    """Open the window in the background. True once the site is on the screen."""
    state = {"ok": False, "ready": threading.Event()}
    threading.Thread(target=_browse, args=(login, pw, state, fill), daemon=True).start()
    state["ready"].wait(75)
    return state["ok"]


# ---------------- Telegram ----------------
def _is_mail(service):
    return service == MAIL_SERVICE or "proton" in service.lower()


def _data(c, accounts, service, own=False):
    row = {**c, "email": c["email"] if own else next((a["login"] for a in accounts if _is_mail(a["service"])), "") or c["email"]}
    have = [f"{LABELS[k]}: {row[k]}" for k in NEEDS[service] if row.get(k)]
    return row, have, [LABELS[k] for k in NEEDS[service] if not row.get(k)]


TERMIN = re.compile(r"^([^\n?\d]{2,60}?)\s+(?:tls\s+)?(?:termin|термин|appointment)\s*$", re.I)


def open_termin(svc, tg, name):
    from linda.channels.telegram.telegram import esc
    c, err = svc.find(name)
    if err:
        return False
    con = svc._con()
    try:
        a = next((dict(r) for r in con.execute("select * from client_accounts where client_id=?", (c["id"],))
                  if re.match(r"tls", r["service"], re.I) and r["login"] and r["password"]), None)
    finally:
        con.close()
    if not a:
        intro = f"I have no TLS login for this client yet. Write first: {c['name']} tls"
    elif open_tls(a["login"], a["password"], fill_login):
        intro = ("TLS is open in Chrome on your Mac. Press Log in: I fill in the login. Choose the date and book it yourself, "
                 f"then write: {c['name']} tls termin done")
    else:
        intro = f"I couldn't open Chrome on the Mac, so please open the site yourself: {TLS_URL}"
    tg.send_styled(c["name"], icon="📅", intro=esc(intro))
    return True


def telegram_text(svc, tg, text):
    """True when the message was one of these commands and was answered here."""
    from linda.channels.telegram.telegram import esc
    termin = TERMIN.match(text.strip())
    if termin and is_name(FILLER.sub(" ", termin.group(1))):
        return open_termin(svc, tg, FILLER.sub(" ", termin.group(1)))
    cmd = command(text)
    if not cmd:
        return False
    service, name = cmd
    title = {"tls": "TLS", "proton": "Proton", "expatrio": "Expatrio"}[service]
    c, err = svc.find(name)
    if err:
        if name and err.startswith("No client"):
            return False                   # not a client's name: an ordinary message
        tg.send_styled(title, icon="👥", intro=esc(f"{err} Write, for example: Dilnoza {service}"))
        return True
    con = svc._con()
    try:
        accounts = [dict(r) for r in con.execute("select * from client_accounts where client_id=?", (c["id"],))]
    finally:
        con.close()
    mine = [a for a in accounts if (_is_mail(a["service"]) if service == "proton"
                                    else re.match(dict(SERVICES)[service], a["service"], re.I))]
    if mine:
        tg.send_styled(c["name"], icon="👤", intro=esc(f"{title} account is already saved: {mine[0]['login']}"))
        return True
    if service == "proton" and (client_mail.settings() or client_mail.base()):
        try:
            address = make_mail(svc, c["id"], c["name"])
        except client_mail.MailError as e:
            tg.send_styled(c["name"], icon="✋", intro=esc(str(e)))
            return True
        print("[route] client form -> mailbox")
        tg.send_styled(c["name"], [("E-mail", [esc(address)])], icon="📬",
                       intro="The address is ready, saved with the client's accounts, and step 3 is ticked."
                       + ("" if client_mail.settings() else f" Its mail arrives in {esc(client_mail.base())}."))
        return True
    row, have, miss = _data(c, accounts, service, bool(OWN.search(text)))
    sections = [("Data", [esc(x) for x in have])]
    if miss:
        sections.append(("Missing", [esc(x) for x in miss]))
    if service == "tls":
        if not row["email"]:
            tg.send_styled(c["name"], sections, icon="✋", intro="TLS needs an e-mail. Send it to me first.")
            return True
        ok = open_tls(row["email"], pending(svc, c["id"], TLS_SERVICE, row["email"]))
        intro = ("TLS is open in Chrome on your Mac. Press Register: I fill in the e-mail and a new password."
                 if ok else f"I couldn't open Chrome on the Mac, so please open the site yourself: {TLS_URL}")
        sections.append(("You do", ["check the form, solve the captcha, press the button", "open the link in the e-mail",
                                    f"then write: {esc(c['name'])} tls akkaunt done",
                                    f"if TLS refuses the e-mail, close the window and write: {esc(c['name'])} tls own"]
                         if ok else [f"when it is ready, write: {esc(c['name'])} tls akkaunt done"]))
    elif service == "proton":
        intro = "Proton closes accounts made by a program, so this one is opened by hand: https://account.proton.me/signup"
        sections.append(("Then", [f"write: {esc(c['name'])} mail, the new address and its password"]))
    else:
        intro = ("Expatrio lets only the client open and use the account, so I prepared the data. "
                 "The client opens it on https://www.expatrio.com")
        sections.append(("Then", [f"write: {esc(c['name'])} expatrio done"]))
    print(f"[route] client form -> {service}")
    tg.send_styled(c["name"], sections, icon="📝", intro=intro)
    return True
