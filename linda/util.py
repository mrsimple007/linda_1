import datetime, re, socket, time

_cache = (0.0, False)

def online():
    """Cheap internet check, cached for 30 s."""
    global _cache
    if time.time() - _cache[0] < 30:
        return _cache[1]
    try:
        socket.create_connection(("1.1.1.1", 443), timeout=1).close()
        ok = True
    except OSError:
        ok = False
    _cache = (time.time(), ok)
    return ok


def parse_date(value):
    """ISO (2027-01-10) or day-first 10/01/2027, 10.01.2027, 10-01-2027 (Uzbekistan/Russia convention).
    Accepts date objects too. Returns a date or None."""
    if not value:
        return None
    if isinstance(value, datetime.datetime):
        return value.date()
    if isinstance(value, datetime.date):
        return value
    s = str(value).strip()
    m = re.fullmatch(r"(\d{4})-(\d{1,2})-(\d{1,2})", s)
    if m:
        y, mo, d = map(int, m.groups())
    else:
        m = re.fullmatch(r"(\d{1,2})[./-](\d{1,2})[./-](\d{4})", s)
        if not m:
            return None
        d, mo, y = map(int, m.groups())
        if mo > 12 >= d:                    # 01/25/2027 can only be month first
            d, mo = mo, d
    try:
        return datetime.date(y, mo, d)
    except ValueError:
        return None

# ---------------------------------------------------------------- secrets never in a message or the log
import re as _re

_SECRET = _re.compile(r"bot\d{6,}:[A-Za-z0-9_-]{20,}|(?:(?<=[?&\s])|^)(?:key|token|access_token|api_key|password)=[^&\s]+|"
                      r"Bearer\s+[A-Za-z0-9._-]+|sk-[A-Za-z0-9_-]{16,}|AIza[0-9A-Za-z_-]{20,}|gsk_[A-Za-z0-9]{20,}", _re.I)


def redact(text) -> str:
    """The text with bot tokens, API keys, bearer tokens and key=... query values replaced by <redacted>."""
    return _SECRET.sub("<redacted>", str(text))


class RedactingStream:
    """stdout / stderr wrapper: what the bot prints to its log never contains a token or a key."""
    def __init__(self, stream):
        self._s = stream

    def write(self, text):
        return self._s.write(redact(text))

    def flush(self):
        return self._s.flush()

    def __getattr__(self, name):
        return getattr(self._s, name)
