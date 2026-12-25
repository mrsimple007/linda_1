"""The same long message twice is acted on once. When the Mac is offline Linda looks silent, so a pasted ad gets sent
again, and each copy wrote a letter, a package and (once) an email. A long message (MIN_CHARS+) that matches one from
the last WINDOW_H hours is answered with one line instead; 'again' on its first line does it anyway.

  check(agent, text, now=None) -> (text to handle, or None when it is a repeat, and the earlier time 'HH:MM')"""
import difflib
import json
import re
import threading
import time

MIN_CHARS, WINDOW_H, KEEP, SAME = 400, 6, 10, 0.97
AGAIN = re.compile(r"^\s*again\s*[.!:]?\s*\n", re.I)
_LOCK = threading.Lock()


def _norm(text):
    return re.sub(r"\s+", " ", text).strip().lower()[:6000]


def check(agent, text, now=None):
    """-> (text, None) to handle it, or (None, 'HH:MM') when the same message came at HH:MM."""
    if AGAIN.match(text):
        return AGAIN.sub("", text, count=1), None
    store = getattr(agent, "store", None)
    if store is None or len(text) < MIN_CHARS:
        return text, None
    now = now or time.time()
    norm = _norm(text)
    with _LOCK:
        try:
            seen = [s for s in json.loads(store.get("seen:long") or "[]") if now - s["at"] < WINDOW_H * 3600]
        except (ValueError, TypeError, KeyError):
            seen = []
        for s in seen:
            m = difflib.SequenceMatcher(None, s["t"], norm, autojunk=False)
            if s["t"] == norm or (m.quick_ratio() >= SAME and m.ratio() >= SAME):
                return None, time.strftime("%H:%M", time.localtime(s["at"]))
        store.set("seen:long", json.dumps((seen + [{"at": now, "t": norm}])[-KEEP:], ensure_ascii=False))
    return text, None
