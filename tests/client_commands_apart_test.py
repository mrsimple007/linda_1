"""The client commands must not catch messages meant for Linda's other skills. Every phrase in her other tests, and the
ones below, is tried with clients whose names look like ordinary words. Run: python tests/client_commands_apart_test.py"""
import ast
import pathlib
import sys
import tempfile

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from linda.business import client_docs, client_forms, clients, projects  # noqa: E402

svc = clients.ClientsService(pathlib.Path(tempfile.mkdtemp()) / "c.db")
for name in ("Myrzaeva Maya", "Norbekov Jobir", "Letova Newra", "Openov Chessbek", "Testova Dilnoza", "Testova Nodira"):
    svc.add({"name": name})
client_forms.open_tls = lambda *a, **k: True
projects.call = lambda *a, **k: (_ for _ in ()).throw(projects.ProjectError("not in this test"))
OTHER = ["undo client", "client undo", "undo", "+50000 salary", "-83000 taxi", "my balance", "/summary", "Nf3", "hint",
         "/letter motivation letter for NTNU", "my cv", "show my cv", "new cv", "send me the cv", "phd letter", "my motivation letter",
         "translate this", "tarjima qil", "translate good morning to german", "doctor appointment", "new appointment", "termin",
         "my mail is new@example.com", "write a mail to prof@example.com", "Norway job", "leads to a win", "chess", "play chess",
         "lid ochildi", "show my tasks", "remind me tomorrow", "what is my proton password?"]


def taken(t):
    said = []

    class TG:
        chat_id = 1
        def send_styled(self, *a, **k): said.append(k.get("intro", ""))
        def send_file(self, *a, **k): said.append("file")

    class Agent:
        cfg = {"data_dir": tempfile.gettempdir()}
    return bool(projects.LEADS.match(t) or client_docs.telegram_text(Agent(), svc, TG(), t)
                or (client_forms.saved_by_hand(t) and client_forms.save_mail(svc, TG(), t))
                or client_docs.telegram_file(Agent(), svc, TG(), "a.pdf", "id", t) or client_forms.telegram_text(svc, TG(), t))


phrases = set(OTHER)
for f in HERE.glob("*.py"):
    if not f.name.startswith(("client", "projects_test")):
        phrases |= {n.value for n in ast.walk(ast.parse(f.read_text())) if isinstance(n, ast.Constant) and isinstance(n.value, str)}
caught = sorted(t for t in phrases if t.strip() and taken(t))
assert not caught, caught[:20]
assert taken("Dilnoza tls") and taken("Dilnoza cv")                 # the commands themselves still work
print(f"ok: {len(phrases)} phrases of other skills left alone")
