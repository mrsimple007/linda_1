"""Client cards never show account passwords (they go to Telegram and into LLM prompts). Run: python tests/clients_test.py"""
import pathlib
import sys
import tempfile

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from linda.business.clients import HIDDEN, ClientsService, hide_passwords  # noqa: E402

# free text from the sheet: 'parol: x', the word after an e-mail, and passwords saved in client_accounts
assert hide_passwords("Proton: test.user@protonmail.com / Secret2026+-") == "Proton: test.user@protonmail.com / ••••"
assert hide_passwords("test.user@protonmail.com Secret2026") == "test.user@protonmail.com ••••"
assert hide_passwords("TLS parol: abc123") == "TLS parol: ••••"
assert hide_passwords("login x, pw Zz9!", known=["Zz9!"]) == "login x, pw ••••"
assert hide_passwords("test.user@gmail.com +998 90 123 45 67") == "test.user@gmail.com +998 90 123 45 67"  # phone stays
assert hide_passwords("test.user@gmail.com 01.02.2000") == "test.user@gmail.com 01.02.2000"                # birth date stays
assert hide_passwords("phone: +998901234567") == "phone: +998901234567"

svc = ClientsService(pathlib.Path(tempfile.mkdtemp()) / "c.db")
cid, _ = svc.add({"name": "Testova Dilnoza", "email": "client1@protonmail.com",
                  "accounts": [{"service": "Proton mail", "login": "client1@protonmail.com", "password": "Pw-Example-1"}]})
card = svc.card(cid)
text = repr(card)
assert "Pw-Example-1" not in text, text
assert card["accounts"] == [f"Proton mail: client1@protonmail.com / {HIDDEN}"], card["accounts"]
con = svc._con()
try:      # the password itself is still stored (the clients sheet and DB keep it)
    assert con.execute("select password from client_accounts where client_id=?", (cid,)).fetchone()[0] == "Pw-Example-1"
finally:
    con.close()
# steps from Telegram (10 Dec): 'expatrio done' is the account only; '8 step undone' un-ticks; no "(None)" note
from linda.business import clients  # noqa: E402
assert clients._steps_in("expatrio done, til kursi to'lov done, til kursi xujjatlari done") == [6, 7]
assert clients._steps_in("expatrio hujjatlari done") == [8] and clients._steps_in("expatrio xujjat tayyor") == [8]
assert clients._steps_in("expatrio hisob ochildi") == [7]
assert clients._step_numbers("Khalimjon client, 8 step undone") == [8]
assert clients._step_numbers("undo steps 7, 8 for Jasur") == [7, 8] and clients._step_numbers("6-qadam bekor") == [6]
assert clients._step_numbers("Jasur 20.12 da keladi") == []
assert clients._note(None) == "" and clients._note(5) == "" and clients._note("sheet offline") == " (sheet offline)"

cid2, _ = svc.add({"name": "Testov Khalimjon", "email": "client2@example.com"})
clients._SVC["svc"] = svc
sent = []
class TG:
    def send_styled(self, *a, **k): sent.append(k.get("intro", ""))
    def send_html(self, *a, **k): sent.append(a[0] if a else "")
class Agent:
    cfg = {}; in_telegram = False
    def say(self, x): sent.append(x)
def steps_done():
    con = svc._con()
    try:
        return sorted(r[0] for r in con.execute("select step_no from client_steps where client_id=? and done=1", (cid2,)))
    finally:
        con.close()
assert clients.telegram_text(Agent(), TG(), "Khalimjon client - expatrio done, til kursi to'lov done, til kursi xujjatlari done")
assert steps_done() == [6, 7], steps_done()
svc.set_steps(cid2, [8], True)
assert clients.telegram_text(Agent(), TG(), "Khalimjon client, 8 step undone")
assert steps_done() == [6, 7], steps_done()
assert not any("(None)" in x for x in sent), sent

# 'remove this' on a line copied from /clients (26 Dec) deletes that client, it does not untick the step; undo brings all back
class Sheet:
    """Rows of a tiny sheet: name, info, step 1, step 3."""
    def __init__(self): self.rows, self.fail = {1: ["Klient ismi", "Info", "1", "3"], 2: ["", "", "Konsultatsiya", "Proton mail"]}, False
    def get(self, sid, rng, **k):
        a, _, b = rng.split("!")[1].partition(":")
        col, first = ord(a[0]) - 65, int(a[1:])
        last = int("".join(ch for ch in b if ch.isdigit()) or max(self.rows))
        return [self.rows.get(i, [])[col:col + 1] if b == a[0] else list(self.rows.get(i, [])) for i in range(first, last + 1)]
    def update(self, sid, data):
        for d in data:
            cell = d["range"].split("!")[1].split(":")[0]
            row = self.rows[int(cell[1:])] = self.rows.get(int(cell[1:])) or [""] * 4
            for i, v in enumerate(d["values"][0]): row[ord(cell[0]) - 65 + i] = v
    def clear(self, sid, ranges):
        if self.fail: raise RuntimeError("offline")
        self.rows[int(ranges[0].split("!")[1].split(":")[0][1:])] = []
def dump():
    con = svc._con()
    try:
        return [[tuple(r) for r in con.execute(q)] for q in (
            "select * from clients order by id", "select * from client_steps order by client_id, step_no",
            "select client_id, service, login, password from client_accounts order by client_id, service")]
    finally:
        con.close()
def names(): return [r["name"] for r in svc.listing()]
def say(t):             # undo through the service: the Telegram wrapper needs a full agent (speaker)
    return svc.undo_last() if t == "undo client" else clients.telegram_text(Agent(), TG(), t)
svc = ClientsService(pathlib.Path(tempfile.mkdtemp()) / "r.db")
svc.api = Sheet()
clients._SVC["svc"] = svc
svc.add({"name": "Offer Description"})
svc.add({"name": "Testova Dilnoza", "accounts": [{"service": "TLS", "login": "d", "password": "pw"}], "steps_done": [1]})
svc.api.rows[4][1] = "typed by hand"
before, sheet = dump(), {k: list(v) for k, v in svc.api.rows.items()}
OFFER = "• Offer Description · 0/2\n   next: 1. Konsultatsiya"
DIL = "• Testova Dilnoza · 1/2\n   next: 3. Proton mail"
assert say(OFFER + " - remove this") and names() == ["Testova Dilnoza"] and svc.api.rows[3] == []
assert svc.import_sheet() == 0                            # not imported again from the sheet
assert say("undo client") and dump() == before and svc.api.rows == sheet, (dump(), svc.api.rows)
assert say(DIL + "\nremove this") and names() == ["Offer Description"]
assert say("undo client") and dump() == before and svc.api.rows == sheet
assert say(OFFER + " - remove this\n" + DIL) and names() == ["Testova Dilnoza"]      # only the marked line
assert say("undo client") and say(OFFER + "\n" + DIL + "\nremove these") and names() == []
assert say("undo client") and say("undo client") and dump() == before
assert say("remove client Offer Description") and say("undo client")
assert say("remove Offer Description from clients") and say("undo client") and dump() == before
for t in (OFFER + " - remove this\n" + DIL + " - call tomorrow", "• Linda · 0/2\n   next: 1. Konsultatsiya - remove this",
          "remove Dilnoza's phone", "remove this"):       # something else, or not a client: nothing is deleted here
    say(t)
    assert dump() == before, t
svc.api.fail = True                                       # the sheet can't be changed: nothing is removed
assert say(OFFER + " - remove this") and dump() == before and "Not removed" in sent[-1], sent[-1]
svc.api.fail = False
clients.client_remove(Agent(), {"name": "Offer Description"}, "Offer Description konsultatsiya")
assert dump() == before and sent[-1].startswith("error")  # the model may not remove on its own idea
clients.client_remove(Agent(), {"name": "Offer Description"}, "please delete Offer Description")
assert names() == ["Testova Dilnoza"], sent[-1]

print("all clients tests passed")
