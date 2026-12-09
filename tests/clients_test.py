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
cid, _ = svc.add({"name": "Client One", "email": "client1@protonmail.com",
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
print("all clients tests passed")
