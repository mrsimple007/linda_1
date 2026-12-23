"""Receipt photos -> an expense, after one tap.

A photo sent to Linda (that is not a document like a passport) is read by Gemini: is it a receipt, the total, the
shop, a few words of what was bought, the date. A receipt gets a card "🧾 50 500 UZS · Korzinka (groceries)" with
✅ Save / ❌ Cancel. Save goes through the finance chat exactly like the typed "-50500 Korzinka groceries" (same row
matching, same confirmations). Several Gemini models and both keys are tried: one busy model never stops it."""
import base64
import json
import os
import re
import time

MODELS = ("gemini-3.8-flash", "gemini-3.6-flash", "gemini-3.5-flash", "gemini-3.5-flash-lite", "gemini-3.1-flash-lite")
KEYS = ("GEMINI_API_KEY",) + tuple(f"GEMINI_API_KEY_{i}" for i in range(2, 10))   # every key in .env
PROMPT = ('Is this photo a shopping receipt or a payment slip? Return ONLY JSON {"is_receipt": true or false, '
          '"amount": the TOTAL paid as an integer, "currency": "UZS" or "USD" or "EUR", "shop": "the shop or payee", '
          '"what": "2 to 4 words of what was bought, in the language of the receipt", "date": "YYYY-MM-DD or null"}. '
          "A photo that is not a receipt: is_receipt false.")


def read(image, caption="", ask=None):
    """Photo bytes -> {"is_receipt", "amount", "currency", "shop", "what", "date"} or None when no model answered."""
    ask = ask or _gemini
    raw = ask(image, PROMPT + (f' He wrote with it: "{caption}".' if caption else ""))
    m = re.search(r"\{.*\}", raw or "", re.S)
    try:
        obj = json.loads(m.group(0)) if m else None
    except ValueError:
        return None
    if not obj:
        return None
    try:
        obj["amount"] = int(round(float(str(obj.get("amount") or 0).replace(" ", "").replace(",", ""))))
    except ValueError:
        obj["amount"] = 0
    obj["is_receipt"] = obj.get("is_receipt") is True and obj["amount"] > 0
    return obj


def _gemini(image, prompt, mime="image/jpeg"):
    from google import genai
    from google.genai import types
    for key in KEYS:
        if not os.getenv(key):
            continue
        client = genai.Client(api_key=os.getenv(key))
        for model in MODELS:
            try:
                r = client.models.generate_content(model=model, contents=[
                    types.Part.from_bytes(data=image, mime_type=mime), prompt])
                if r.text:
                    return r.text
            except Exception as e:
                print(f"[receipt] {model}: {repr(e)[:80]}")
    return ""


def entry(r):
    """The typed form of the expense: '-50500 Korzinka groceries' (+ the date when it is not today)."""
    words = " ".join(x for x in (r.get("shop", ""), r.get("what", "")) if x).strip() or "receipt"
    cur = "" if (r.get("currency") or "UZS").upper() == "UZS" else f" {r['currency'].upper()}"
    text = f"-{r['amount']}{cur} {words}"
    d = r.get("date")
    if d and re.fullmatch(r"\d{4}-\d\d-\d\d", str(d)) and d != time.strftime("%Y-%m-%d"):
        text += f" {d[8:10]}.{d[5:7]}.{d[:4]}"
    return text


def offer(agent, tg, r):
    """The card with Save / Cancel (private chat), the receipt kept until a button is pressed."""
    from linda.business.bot_payments import fmt
    rid = format(int(time.time() * 1000) % 0xFFFFFFFF, "x")
    agent.store.set(f"receipt:{rid}", json.dumps(r))
    esc = lambda s: str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    cur = (r.get("currency") or "UZS").upper()
    html = (f"🧾 <b>{fmt(r['amount'])} {cur}</b> · {esc(r.get('shop') or '?')}"
            + (f" ({esc(r['what'])})" if r.get("what") else "") + (f"\n📅 {esc(r['date'])}" if r.get("date") else "")
            + "\n\nSave it as an expense in my_finance?")
    tg.send_buttons(html, [[("✅ Save", f"rc:save:{rid}"), ("❌ Cancel", f"rc:no:{rid}")]])


def button(agent, tg, data, chat_id, message_id):
    try:
        _, act, rid = data.split(":", 2)
    except ValueError:
        return ""
    raw = agent.store.get(f"receipt:{rid}")
    if not raw or raw == "null":
        tg.edit_message(chat_id, message_id, "This receipt was already handled.")
        return "Done before"
    r = json.loads(raw)
    agent.store.set(f"receipt:{rid}", "null")
    if act != "save":
        tg.edit_message(chat_id, message_id, "❌ Not saved.")
        return "Cancelled"
    fc = getattr(agent, "finance_chat", None)
    if fc is None:
        tg.edit_message(chat_id, message_id, "Finance is not set up: nothing saved.")
        return "No finance"
    text = entry(r)
    reply = fc.handle(text) or "Saved."
    esc = lambda s: str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    tg.edit_message(chat_id, message_id, f"🧾 <code>{esc(text)}</code>\n{esc(reply)}")
    return "Saved"
