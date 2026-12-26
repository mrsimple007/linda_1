"""'<client> cv / tarjima / videx', mail by hand and termin, with invented clients and without Claude or a browser.
Run: python tests/client_docs_test.py"""
import os
import pathlib
import sys
import tempfile

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from docx import Document  # noqa: E402

from linda.business import client_docs as d, client_forms as f, clients, projects  # noqa: E402

assert d.command("Dilnoza cv\nschool 2015") == ("cv", "Dilnoza", "school 2015")
assert d.command("client Dilnoza Testova uchun motivatsion xat") == ("cv", "Dilnoza Testova", "")
assert d.command("Dilnoza videx work") == ("videx", "Dilnoza work", "")
for t in ("cv", "salom", "Dilnoza cv?", "write 2 cv", "Dilnoza cv videx"):
    assert d.command(t) is None, t

tmp = pathlib.Path(tempfile.mkdtemp())
svc = clients.ClientsService(tmp / "c.db")
cid, _ = svc.add({"name": "Testova Dilnoza", "email": "client1@example.com", "phone": "+998901112233", "dob": "2000-02-01",
                  "passport": "XX0000000", "course": "Bachelor"})
clients._SVC["svc"] = svc
sent, asked = [], []


class TG:
    chat_id = 1
    def send_styled(self, title, sections=(), footer="", icon="", intro=""): sent.append((title, repr(sections), intro))
    def send_html(self, *a, **k): sent.append(a)
    def send_file(self, path, caption=""): sent.append(("FILE", path))
    def download(self, file_id): return b"%PDF-1.4 invented"


class Agent:
    cfg = {"data_dir": str(tmp)}
    in_telegram = False
    def say(self, x): sent.append(x)


def write(text):
    sent.clear()
    return clients.telegram_text(Agent(), TG(), text)


def text_of(path):
    doc = Document(path)
    return "\n".join([doc.sections[0].header.paragraphs[0].text] + [p.text for p in doc.paragraphs]
                     + [c.text for t in doc.tables for r in t.rows for c in r.cells])


files = lambda: [x[1] for x in sent if x[0] == "FILE"]
projects.cv_facts = lambda *a: ""
CV = {"education": [{"period": "2015 - 2019", "text": "Testschule", "details": ""}], "work": [], "languages": ["Deutsch B1"],
      "skills": [], "letter": ["Ich lerne seit 2023 Deutsch. [bitte ergänzen: Pläne]"], "missing": ["What are your plans?"]}
d.ask = lambda system, content, schema: asked.append(content) or CV

assert write("Dilnoza cv") and not asked and "own words" in sent[0][2]         # nothing to write from
assert write("Dilnoza cv\nTestova Dilnoza, school 2015-2019, B1, call +998901112233, passport XX0000000")
assert len(files()) == 2 and all("ENTWURF" in text_of(x) for x in files())
assert "Testova Dilnoza" in text_of(files()[0]) and "client1@example.com" in text_of(files()[0])
for secret in ("Dilnoza", "998901112233", "XX0000000", "client1@"):
    assert secret not in asked[0], secret                                       # not needed for writing
assert "What are your plans?" in sent[-1][1] and "'2023'" in sent[-1][1]        # the year that is not in the notes
assert write("Dilnoza cv") and "school 2015-2019" in asked[-1]                  # the notes are kept
projects.cv_facts = lambda *a: '{"experience": "Testfirma 2020"}'
assert write("Dilnoza cv") and "Testfirma 2020" in asked[-1]
assert svc.card(cid)["done"] == 0                                                # a draft ticks nothing

d.ask = lambda *a: {"title": "Zeugnis", "source_language": "Usbekisch", "paragraphs": ["Note: 5"], "unreadable": ["Stempel"]}
sent.clear()
assert d.telegram_file(Agent(), svc, TG(), "a.pdf", "id", "Dilnoza tarjima")
assert "KEINE BEGLAUBIGTE" in text_of(files()[0]) and "Stempel" in sent[-1][1]
assert not d.telegram_file(Agent(), svc, TG(), "a.pdf", "id", "receipt")

assert write("Dilnoza videx\nbirth place: Samarqand\nfather: Тестов")            # Bachelor: JobSimple has no form for it
body = text_of(files()[0])
assert "Samarqand" in body and "01.02.2000" in body and "[fehlt]" in body
assert "Vater" in sent[-1][1] and "Vorstrafen" in sent[-1][1]

opened = []
f.open_tls = lambda login, pw, fill=None: opened.append((login, pw, fill)) or True
assert write("Dilnoza termin") and "no TLS login" in sent[0][2] and not opened
assert write("Dilnoza mail agency.new@example.com Secret-1")
assert "Secret-1" not in repr(sent) and svc.card(cid)["done"] == 1
svc.update(cid, {"accounts": [{"service": "TLS", "login": "agency.new@example.com", "password": "Pw-2"}]})
assert write("Dilnoza termin") and opened == [("agency.new@example.com", "Pw-2", f.fill_login)]
assert "Pw-2" not in repr(sent) and svc.card(cid)["done"] == 1
print("ok")
