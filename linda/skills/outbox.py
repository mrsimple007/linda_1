"""Nothing after midnight: a message Linda starts at night (the lessons report, the self-check card) waits here and
goes out in the morning, silently, right after the 09:00 reminders (or at the first scheduler pass after 09:00).

  deliver(agent, tg, html, rows, now=None, card_key="")  daytime: sent now (-> message id); night: queued (-> None)
  flush(agent, tg, now=None, loud_first=True)            morning: everything queued, in order (-> how many sent)

card_key: for a card whose buttons edit it later (the self-check), its text and buttons are stored under
card_key + message id once it is really sent."""
import datetime
import json
import re
import threading

QUIET_FROM, QUIET_TO = 22, 9          # 22:00 - 09:00: nothing Linda starts herself is sent
_LOCK = threading.Lock()


def quiet(now) -> bool:
    return now.hour >= QUIET_FROM or now.hour < QUIET_TO


def pending(agent) -> list:
    try:
        return json.loads(agent.store.get("outbox:morning") or "[]")
    except ValueError:
        return []


def _save(agent, items):
    agent.store.set("outbox:morning", json.dumps(items, ensure_ascii=False))


def _head(html):
    """The first line, without tags: what the log says about a message."""
    return re.sub(r"<[^>]+>", "", (html or "").strip().splitlines()[0] if (html or "").strip() else "")[:60]


def _store_card(agent, card_key, mid, html, rows):
    if card_key and mid:
        agent.store.set(f"{card_key}{mid}", json.dumps({"text": html, "rows": rows}, ensure_ascii=False))


def deliver(agent, tg, html, rows, now=None, card_key=""):
    now = now or datetime.datetime.now()
    if quiet(now):
        with _LOCK:
            items = pending(agent)
            items.append({"html": html, "rows": rows, "card_key": card_key, "at": now.isoformat(timespec="minutes")})
            _save(agent, items[-30:])
        print(f"[outbox] kept for the morning ({len(items)} waiting): {_head(html)!r}")
        return None
    mid = tg.send_buttons(html, rows, here=True)
    _store_card(agent, card_key, mid, html, rows)
    return mid


def flush(agent, tg, now=None, loud_first=True) -> int:
    """Sends what the night kept, silently (the first one with a sound when loud_first). A message that cannot be
    sent stays for the next try."""
    now = now or datetime.datetime.now()
    if quiet(now):
        return 0
    with _LOCK:
        items, left, sent = pending(agent), [], 0
        for i, it in enumerate(items):
            try:
                mid = tg.send_buttons(it["html"], it["rows"], here=True, silent=not (loud_first and sent == 0))
            except Exception as e:
                print("[outbox] send failed:", repr(e)[:100])
                mid = None
            if not mid:
                left.append(it)
                continue
            _store_card(agent, it.get("card_key", ""), mid, it["html"], it["rows"])
            sent += 1
        _save(agent, left)
    if items:
        print(f"[outbox] morning: sent {sent} of {len(items)} (silent after the first)"
              + (f", {len(left)} kept for the next try" if left else ""))
    return sent
