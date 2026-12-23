"""Receipt photos (linda/business/receipts.py), offline: a fake vision model and a fake finance chat.
Run: python tests/receipts_test.py"""
import datetime as dt
import json
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from linda.business import receipts as R  # noqa: E402

ok = lambda img, p: '{"is_receipt": true, "amount": "50 500", "currency": "UZS", "shop": "KORZINKA", ' \
                    '"what": "bread milk", "date": "2026-12-20"}'
r = R.read(b"jpg", ask=ok)
assert r["is_receipt"] and r["amount"] == 50500 and r["shop"] == "KORZINKA"
assert R.entry(r) == "-50500 KORZINKA bread milk 20.12.2026"
today = dt.date.today().isoformat()
assert R.entry({**r, "date": today}) == "-50500 KORZINKA bread milk"                # today: no date needed
assert R.entry({**r, "currency": "USD", "amount": 12, "date": None}) == "-12 USD KORZINKA bread milk"
assert R.read(b"jpg", ask=lambda i, p: '{"is_receipt": false}')["is_receipt"] is False
assert R.read(b"jpg", ask=lambda i, p: '{"is_receipt": true, "amount": 0}')["is_receipt"] is False   # no total
assert R.read(b"jpg", ask=lambda i, p: "") is None                                  # every model busy


class Store(dict):
    def get(self, k):
        return dict.get(self, k)

    def set(self, k, v):
        self[k] = v


class FC:
    def __init__(self):
        self.got = []

    def handle(self, t):
        self.got.append(t)
        return "my_finance row 108: -50 500 KORZINKA bread milk"


class TG:
    def __init__(self):
        self.cards, self.edits = [], []

    def send_buttons(self, html, buttons, chat_id=None):
        self.cards.append((html, buttons))

    def edit_message(self, chat, mid, text):
        self.edits.append(text)


class Agent:
    store, finance_chat = Store(), FC()


a, tg = Agent(), TG()
R.offer(a, tg, r)
html, buttons = tg.cards[0]
assert "50 500 UZS</b> · KORZINKA (bread milk)" in html
save = buttons[0][0][1]
assert R.button(a, tg, save, 1, 1) == "Saved" and a.finance_chat.got == ["-50500 KORZINKA bread milk 20.12.2026"]
assert R.button(a, tg, save, 1, 1) == "Done before" and len(a.finance_chat.got) == 1     # never twice
R.offer(a, tg, r)
assert R.button(a, tg, tg.cards[-1][1][0][1][1], 1, 1) == "Cancelled" and len(a.finance_chat.got) == 1
print("all receipts tests passed")
