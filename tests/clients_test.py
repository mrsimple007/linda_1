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

print("all clients tests passed")
