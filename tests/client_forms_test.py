"""'<client> tls / proton / expatrio' with an invented client and a local page. Run: python tests/client_forms_test.py"""
import http.server
import os
import pathlib
import sys
import tempfile
import threading

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from linda.business import client_forms as f, client_mail, clients  # noqa: E402

for k in ("CLIENT_MAIL_BASE", "CLIENT_MAIL_DOMAIN", "MIGADU_USER", "MIGADU_KEY"):
    os.environ.pop(k, None)

assert f.command("Dilnoza tls") == ("tls", "Dilnoza")
assert f.command("client tls Dilnoza Testova") == ("tls", "Dilnoza Testova")
assert f.command("Dilnoza uchun expartio och") == ("expatrio", "Dilnoza")
assert f.command("proton") == ("proton", "")
for t in ("Dilnoza proton tls", "Dilnoza tls?", "Dilnoza 4 tls", "tls\nDilnoza", "salom"):
    assert f.command(t) is None, t
assert len({f.password() for _ in range(50)}) == 50

svc = clients.ClientsService(pathlib.Path(tempfile.mkdtemp()) / "c.db")
cid, _ = svc.add({"name": "Testova Dilnoza", "email": "client1@example.com", "dob": "2000-02-01", "passport": "XX0000000"})
svc.add({"name": "Testov Aziz"})
clients._SVC["svc"] = svc
sent, opened = [], []
f.open_tls = lambda login, pw: opened.append((login, pw)) or True


class TG:
    def send_styled(self, title, sections=(), footer="", icon="", intro=""): sent.append((title, repr(sections), intro))
    def send_html(self, *a, **k): sent.append(a)


class Agent:
    cfg = {}
    in_telegram = False
    def say(self, x): sent.append(x)


def write(text):
    sent.clear()
    return clients.telegram_text(Agent(), TG(), text)


def steps():
    return svc.card(cid)["done"]


assert write("Dilnoza tls") and write("Dilnoza tls")
assert len(opened) == 2 and opened[0] == opened[1]               # a second try keeps the same password
assert opened[0][0] == "client1@example.com" and opened[0][1] not in repr(sent)      # never in Telegram
assert steps() == 0 and svc.card(cid)["accounts"] == []         # nothing is ticked or saved until a person says so
assert write("Dilnoza tls akkaunt done") and steps() == 1
assert svc.card(cid)["accounts"] == [f"TLS: client1@example.com / {clients.HIDDEN}"]
con = svc._con()
assert con.execute("select password from client_accounts").fetchone()[0] == opened[0][1]
assert con.execute("select count(*) from client_forms").fetchone()[0] == 0
con.close()
assert write("Dilnoza tls") and "already saved" in sent[0][2] and len(opened) == 2
svc.undo_last()
assert steps() == 0
assert write("Dilnoza expatrio") and "address" in sent[0][1] and "only the client" in sent[0][2] and len(opened) == 2
assert write("Dilnoza proton") and "opened by hand" in sent[0][2] and len(opened) == 2
assert write("Aziz tls") and "needs an e-mail" in sent[0][2] and len(opened) == 2
assert write("client tls") and "Which client" in sent[0][2]
assert not write("Boburjon tls")                                 # nobody in the base: goes on to the usual routing
assert write("Dilnoza tls termin done") and steps() == 1         # the older messages still work
print("commands: ok")

# ---- the free way: a plus address in one shared inbox, no request to anyone
os.environ["CLIENT_MAIL_BASE"] = "agency@example.com"
client_mail.requests.request = None
nodira, _ = svc.add({"name": "Testova Nodira", "email": "own@example.com"})
assert write("Nodira proton") and "agency+testova.nodira@example.com" in sent[0][1] and svc.card(nodira)["done"] == 1
assert write("Nodira proton") and "already saved" in sent[0][2]
assert client_mail.plus_address("Testova Nodira", ["agency+testova.nodira@example.com"]) == "agency+testova.nodira2@example.com"
assert write("Nodira tls") and opened[-1][0] == "agency+testova.nodira@example.com"
assert write("Nodira tls own") and opened[-1][0] == "own@example.com"
assert write("Nodira tls akkaunt done") and "TLS: own@example.com" in repr(svc.card(nodira)["accounts"])
os.environ["CLIENT_MAIL_BASE"] = "agency"                         # not an address: as if it were not set
assert client_mail.base() == ""
os.environ["CLIENT_MAIL_BASE"] = "agency@example.com"            # with a domain set up, the domain wins
print("shared inbox: ok")

# ---- the mailbox on the own domain, against an invented mail service
os.environ.update(CLIENT_MAIL_DOMAIN="example.org", MIGADU_USER="owner@example.org", MIGADU_KEY="test-key")
boxes, fail = {"testov.aziz": ""}, [None]


class Answer:
    def __init__(self, code, data): self.status_code, self.ok, self.data = code, code < 400, data
    def json(self): return self.data


def service_call(method, url, auth=None, timeout=0, json=None):
    assert url == "https://api.migadu.com/v1/domains/example.org/mailboxes" and auth == ("owner@example.org", "test-key")
    if method == "GET":
        return Answer(401, {}) if fail[0] == "key" else Answer(200, {"mailboxes": [{"local_part": b} for b in boxes]})
    if json["local_part"] in boxes:
        return Answer(400, {})
    boxes[json["local_part"]] = json["password"]
    if fail[0] == "cut":
        raise client_mail.requests.ConnectionError()              # created, but the answer never arrived
    return Answer(200, json)


client_mail.requests.request = service_call
assert client_mail.local_part("G'aniyev Oʻtkir") == "ganiyev.otkir" and client_mail.local_part("Шодиева Ҳулкар") == "shodieva.hulkar"
aziz = svc.find("Aziz")[0]["id"]
fail[0] = "key"
assert write("Aziz proton") and "refused the key" in sent[0][2] and svc.card(aziz)["done"] == 0
fail[0] = "cut"
assert write("Aziz proton") and "did not answer" in sent[0][2] and svc.card(aziz)["done"] == 0
fail[0] = None
assert write("Aziz yangi pochta") and "testov.aziz2@example.org" in sent[0][1]
assert sorted(boxes) == ["testov.aziz", "testov.aziz2"] and svc.card(aziz)["done"] == 1        # no second mailbox
con = svc._con()
assert con.execute("select password from client_accounts where client_id=?", (aziz,)).fetchone()[0] == boxes["testov.aziz2"]
con.close()
assert boxes["testov.aziz2"] not in repr(sent)
assert write("Aziz proton") and "already saved" in sent[0][2] and len(boxes) == 2
assert write("Aziz tls") and opened[-1][0] == "testov.aziz2@example.org"                       # TLS uses the new address
print("mailbox: ok")

# ---- the form itself, on a local page
try:
    from playwright.sync_api import sync_playwright
except ImportError:
    print("form: skipped (playwright is not installed)")
    sys.exit()
posts = []
FORM = b"""<form method=post><input type=email name=email><input type=password name=p1>%s
<input type=checkbox id=terms><button>Create</button></form>"""


class Page(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a): pass

    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.end_headers()
        self.wfile.write(FORM % (b"<input type=password name=p2>" if "register" in self.path else b""))

    def do_POST(self):
        posts.append(self.path)
        self.do_GET()


srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Page)
threading.Thread(target=srv.serve_forever, daemon=True).start()
base = f"http://localhost:{srv.server_port}"
with sync_playwright() as p:
    b = p.chromium.launch(channel="chrome")
    page = b.new_page()
    page.goto(base + "/register")
    assert not f.fill_signup(page, "a@example.com", "Pw-Example-1")            # another site: never filled
    f.TLS_HOST = "localhost"
    assert f.fill_signup(page, "a@example.com", "Pw-Example-1")
    assert [x.input_value() for x in page.locator("input:not([type=checkbox])").all()] == ["a@example.com", "Pw-Example-1", "Pw-Example-1"]
    assert not page.locator("#terms").is_checked()                             # accepting the terms is for a person
    assert not f.fill_signup(page, "b@example.com", "x")                       # filled once, then left alone
    page.goto(base + "/login")
    assert not f.fill_signup(page, "a@example.com", "Pw-Example-1")            # a login form is not a sign-up form
    b.close()
assert posts == []
print("form: ok")
