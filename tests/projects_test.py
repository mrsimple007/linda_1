"""Linda with JobSimple's real question list and checks, a local stand-in for Supabase and Videx, and invented clients.
Run: JOBSIMPLE_SRC=../JobSimple python tests/projects_test.py   (reads only its .py files, never its .env)"""
import http.server
import json
import os
import pathlib
import shutil
import sys
import tempfile
import threading
from urllib.parse import parse_qs, urlparse

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
SRC = pathlib.Path(os.getenv("JOBSIMPLE_SRC", ROOT.parent / "JobSimple"))
if not (SRC / "videx_spec.py").is_file():
    sys.exit("skipped: JobSimple is not next to Linda")

from cryptography.fernet import Fernet  # noqa: E402

from linda.business import clients, projects  # noqa: E402

DB, writes = [], []
LEADS = [{"name": "unknown", "goal": "Ausbildung", "language_level": "Unknown", "created_at": "2026-12-02T10:00:00+00:00",
          "chat_id": 5, "telegram_link": "https://t.me/test_aziz"},
         {"name": "unknown", "goal": "first try", "created_at": "2026-12-01T10:00:00+00:00", "chat_id": 5},
         {"name": "Testova Nodira", "documents": "None", "created_at": "2026-12-01T09:00:00+00:00", "chat_id": 6,
          "telegram_link": "tg://user?id=6"},
         {"name": "unknown", "goal": "unknown", "created_at": None, "chat_id": 7, "telegram_link": "https://t.me/test_noname"}]
CHATS = [{"chat_id": 5, "client_name": "Aziz <3"}, {"chat_id": 6, "client_name": "N"}]


class Web(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a): pass

    def reply(self, x):
        self.send_response(200), self.end_headers(), self.wfile.write(json.dumps(x).encode())

    def do_GET(self):
        self.reply(DB if "deutschjob_users" in self.path else CHATS if "eu_faq_chats" in self.path else LEADS if "leads" in self.path else {} if "metadata" in self.path else [])

    def body(self): return json.loads(self.rfile.read(int(self.headers["Content-Length"])))

    def do_POST(self):
        DB.append({"profile": None, "videx_enc": None, **self.body()}), writes.append("new"), self.reply([])

    def do_PATCH(self):
        pid = int(parse_qs(urlparse(self.path).query)["tg_id"][0][3:])
        next(r for r in DB if r["tg_id"] == pid).update(self.body()), writes.append("change"), self.reply([])


srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Web)
threading.Thread(target=srv.serve_forever, daemon=True).start()
url = f"http://127.0.0.1:{srv.server_port}"
tmp, key = pathlib.Path(tempfile.mkdtemp()), Fernet.generate_key().decode()
js, uz = tmp / "JobSimple", tmp / "2_uzb_EU"
js.mkdir(), uz.mkdir()
for x in ("config.py", "crypto.py"):
    shutil.copy(SRC / x, js)
(js / "videx_spec.py").write_text((SRC / "videx_spec.py").read_text().replace("https://videx.diplo.de/videx", url))
(js / "videx_fill.py").write_text("class FillError(Exception): pass\n"
                                  "def fill(url, steps):\n    return {'pdf': b'%PDF', 'save': b'{}', 'problems': []}\n")
env = f"SUPABASE_URL={url}\nSUPABASE_SERVICE_KEY=k\n"
(js / ".env").write_text(env + f"TELEGRAM_TOKEN=t\nENCRYPTION_KEY={key}\n")
(uz / ".env").write_text(env)
os.environ.update(JOBSIMPLE_DIR=str(js), UZB_EU_DIR=str(uz))

svc = clients.ClientsService(tmp / "c.db")
cid, _ = svc.add({"name": "Testova Dilnoza", "email": "client1@example.com", "phone": "+998901112233", "dob": "2000-02-01",
                  "passport": "XX0000000", "course": "Til kursi"})
clients._SVC["svc"] = svc
sent = []


class TG:
    chat_id = 77
    def send_styled(self, title, sections=(), footer="", icon="", intro=""): sent.append((title, repr(sections), intro))
    def send_html(self, *a, **k): sent.append(a)
    def send_file(self, path, caption=""): sent.append(("FILE", path))


class Agent:
    cfg = {"data_dir": str(tmp)}
    in_telegram = False
    def say(self, x): sent.append(x)


def write(text):
    sent.clear()
    assert clients.telegram_text(Agent(), TG(), text)
    return sent[-1]


def saved():
    return json.loads(Fernet(key).decrypt(DB[-1]["videx_enc"].encode()))["answers"]


def save(a): DB[-1]["videx_enc"] = Fernet(key).encrypt(json.dumps({"v": 1, "answers": a}).encode()).decode()


_, sections, intro = write("Dilnoza videx")
assert writes == ["new"] and DB[0]["owner_id"] == 77 and DB[0]["tg_id"] < 0
assert saved() == {"surname": "TESTOVA", "given": "DILNOZA", "dob": "01.02.2000", "pass_no": "XX0000000",
                   "phone": saved()["phone"], "email": "client1@example.com"}, saved()
assert "Place of birth" in sections and "missing" in intro and "convicted" not in repr(saved())
write("Dilnoza videx")
assert writes == ["new"]                                     # the same client, nothing to write a second time

a = {**saved(), "surname": "TESTOWA"}                        # corrected by a person in JobSimple
del a["email"]
save(a)
write("Dilnoza videx")
assert writes == ["new", "change"] and saved()["surname"] == "TESTOWA" and saved()["email"]

save({**saved(), "pass_no": "YY1111111"})                    # another person's passport: stop
assert "passport number" in write("Dilnoza videx")[2] and writes == ["new", "change"]
save({**saved(), "pass_no": "XX0000000"})

sys.path.insert(0, str(js))
os.environ.update(TELEGRAM_TOKEN="t", SUPABASE_URL=url, SUPABASE_SERVICE_KEY="k", ENCRYPTION_KEY=key, LOG_FILE="")
import videx_spec as S  # noqa: E402

full = saved()
while S.next_question("language", full):
    q = S.next_question("language", full)
    full[q.key] = {"yesno": "n", "count": "0"}.get(q.kind, "ledig" if q.key == "marital" else "X")
save(full)
_, sections, intro = write("Dilnoza videx")
assert [pathlib.Path(x[1]).suffix for x in sent if x[0] == "FILE"] == [".pdf", ".json"] and "sign" in intro
assert svc.card(cid)["done"] == 0                             # a person ticks it after the signature

DB[-1]["profile"] = {"full_name": "Dilnoza Testova", "experience": "Testfirma"}
con = svc._con()
con.execute("delete from client_links"), con.commit(), con.close()
row = dict(svc._con().execute("select * from clients").fetchone())
assert "Testfirma" in projects.cv_facts(svc, row, 77)         # found by name in either order
svc.add({"name": "Testova Nodira", "course": "Til kursi"})
DB.extend({"tg_id": -i, "owner_id": 77, "profile": None, "videx_enc": None} for i in range(1, 10))
assert "limit" in write("Nodira videx")[2] and len(DB) == 10

write("lidlar")
from linda.business.projects import call, lead_card  # noqa: E402

cards = [lead_card(r) for r in call("leads", op="leads", limit=10)["leads"]]
assert cards == [("Aziz <3 · 02.12.2026", ["Goal: Ausbildung", "@test_aziz"]),       # the account's name; the older lead is left out
                 ("Testova Nodira · 01.12.2026", ["Documents: None", '<a href="tg://user?id=6">Open the chat</a>']),
                 ("@test_noname", ['<a href="https://t.me/test_noname">Open the chat</a>'])], cards
shutil.rmtree(uz)
assert "folder on this Mac" in write("lidlar")[2]
print("ok")
