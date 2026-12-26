"""A new client must not get the notes, passwords or JobSimple link of a removed one with the same number.
Run: python tests/client_number_test.py"""
import pathlib
import sys
import tempfile
import time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from linda.business import client_docs, client_forms, clients, projects  # noqa: E402

svc = clients.ClientsService(pathlib.Path(tempfile.mkdtemp()) / "c.db")
cid, _ = svc.add({"name": "Testova Dilnoza"})
client_docs.notes(svc, cid, "cv", "school"), projects._link(svc, cid, -5)
con = svc._con()
con.executescript(client_forms.SCHEMA)
con.execute("insert into client_forms values (?,?,?,?,?)", (cid, "TLS", "a", "b", time.time())), con.commit()
assert client_docs.notes(svc, cid, "cv") == "school" and projects._link(svc, cid) == -5
con.executescript("delete from clients; delete from client_steps;")
assert client_docs.notes(svc, cid, "cv") == "school"                  # removed only: 'undo' can still bring all back
time.sleep(2.1)
new, _ = svc.add({"name": "Testov Aziz"})
assert new == cid and client_docs.notes(svc, new, "cv") == "" and projects._link(svc, new) is None
con.executescript(client_forms.SCHEMA)
assert con.execute("select count(*) from client_forms").fetchone()[0] == 0
con.close()
print("ok")
