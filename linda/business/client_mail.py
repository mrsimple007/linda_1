"""An e-mail address for each client. Two ways, chosen by .env:

CLIENT_MAIL_BASE=agency@gmail.com                      free: agency+testova.dilnoza@gmail.com, all mail in that one inbox
CLIENT_MAIL_DOMAIN + MIGADU_USER + MIGADU_KEY          paid: a mailbox on the agency's own domain, made through Migadu's API
With both, the own domain is used. The Migadu key can change every mailbox of the account.
"""
import os
import re

import requests

API = "https://api.migadu.com/v1"
CYR = dict(zip("абвгдеёжзийклмнопрстуфхцчшъыьэюяўқғҳ",
               "a b v g d e yo j z i y k l m n o p r s t u f x ts ch sh  i  e yu ya o q g h".split(" ")))


class MailError(Exception):
    """A message that can be shown to the owner."""


def settings():
    s = tuple(os.getenv(k, "").strip() for k in ("CLIENT_MAIL_DOMAIN", "MIGADU_USER", "MIGADU_KEY"))
    return s if all(s) else None


def base():
    """The shared inbox, or '' when it is not set (or is not an address)."""
    b = os.getenv("CLIENT_MAIL_BASE", "").strip()
    return b if re.fullmatch(r"[\w.-]+@[\w-]+(\.[\w-]+)+", b) else ""


def local_part(name):
    """'Testova Dilnoza' -> 'testova.dilnoza'"""
    t = "".join(CYR.get(ch, ch) for ch in name.lower())
    return ".".join(re.findall(r"[a-z0-9]+", re.sub(r"['ʻ‘’`ʼ]", "", t)))[:40].strip(".")


def _call(method, path, **kw):
    domain, user, key = settings()
    try:
        r = requests.request(method, f"{API}/domains/{domain}/{path}", auth=(user, key), timeout=30, **kw)
    except requests.RequestException as e:
        raise MailError(f"The mail service did not answer ({type(e).__name__}). Write the command again.")
    if r.status_code in (401, 403):
        raise MailError("The mail service refused the key. Check MIGADU_USER and MIGADU_KEY in .env.")
    if not r.ok:
        raise MailError(f"The mail service refused the request ({r.status_code}). Nothing was saved.")
    return r.json()


def taken():
    data = _call("GET", "mailboxes")
    return {str(m.get("local_part", "")).lower() for m in (data.get("mailboxes", []) if isinstance(data, dict) else data)}


def _free(name, used):
    first = local_part(name)
    if not first:
        raise MailError("I can't make an address from this name.")
    n, part = 1, first
    while part in used:
        n += 1
        part = f"{first}{n}"
    return part


def free_address(name, used):
    return f"{_free(name, used)}@{settings()[0]}"


def plus_address(name, logins):
    """The client's address in the shared inbox; logins: every address already given to a client."""
    box, host = base().split("@")
    used = {m.group(1) for x in logins if (m := re.fullmatch(rf"{re.escape(box)}\+(.+)@{re.escape(host)}", x, re.I))}
    return f"{box}+{_free(name, used)}@{host}"


def create(address, name, password):
    _call("POST", "mailboxes", json={"local_part": address.split("@")[0], "name": name, "password": password})
