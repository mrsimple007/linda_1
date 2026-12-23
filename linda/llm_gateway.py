"""Every plain AI call goes through ask(): the right free model for the task, sizes that fit its limits, a short
cache for repeated calls, and counts per model for /status.

  ask(agent, system, user, temp=0.2, task="general")

Routes (config.yaml llm.routes overrides them): the long-message reader and the job scoring send long prompts, so
they start with Gemini (high free limits); chat answers start with Groq (fast). A model whose name starts with one of
SMALL is skipped for a prompt bigger than its per-minute budget (Groq free: 8K tokens a minute), so the call goes
straight to a model that can take it instead of failing and resting.

A timeout or a 5xx is the MODEL being slow or overloaded, not the key: every other key with the same model is
skipped for this call and rests SIBLING_REST_S (five Gemini keys on one model used to cost 5 x 30 s). A 429 is per
key: the next key is still tried."""
import hashlib
import time

ROUTES = {"reader": ["gemini-[0-9]*", "groq", "groq-20b", "mistral", "gemini-lite-*", "groq-qwen"],
          "scoring": ["gemini-[0-9]*", "groq", "groq-20b", "mistral", "gemini-lite-*", "groq-qwen"],
          "general": []}                                   # [] = the configured order (config.yaml providers)
SMALL = {"groq": 6000}                                     # name prefix -> max prompt tokens per call
CACHE_S, CACHE_MAX = 900, 200
SIBLING_REST_S = 60
_cache, STATS = {}, {}


def _tokens(*texts):
    return sum(len(t or "") for t in texts) // 3                 # rough: ~3 characters a token for mixed languages


def _order(agent, task):
    provs = [p for p in (getattr(agent, "providers", None) or []) if getattr(p, "enabled", True)]
    routes = {**ROUTES, **(((getattr(agent, "cfg", None) or {}).get("llm") or {}).get("routes") or {})}
    want = routes.get(task) or []
    if not want:
        return provs
    import fnmatch                                         # "gemini-[0-9]*" = every main Gemini key
    named = []
    for n in want:
        named += [p for p in provs if fnmatch.fnmatch(p.name, n) and p not in named]
    return named + [p for p in provs if p not in named]


def ask(agent, system, user, temp=0.2, task="general", timeout=30, accept=None):
    """One AI call -> text ('' when every model failed). accept(text) -> bool: an answer it refuses (broken JSON)
    is not cached and the next model is asked."""
    key = hashlib.sha1(f"{task}|{temp}|{system}|{user}".encode()).hexdigest() if temp == 0 else None
    hit = _cache.get(key) if key else None
    if hit and time.time() - hit[0] < CACHE_S:
        return hit[1]
    msgs = [{"role": "system", "content": system}, {"role": "user", "content": user}]
    size, slow = _tokens(system, user), set()
    for p in _order(agent, task):
        if any(p.name.startswith(k) and size > lim for k, lim in SMALL.items()):
            continue                                       # too big for its per-minute budget: next model
        if _model(p) in slow:
            continue                                       # the same model just timed out on another key
        try:
            if not p.ready():
                continue
            r = p.chat(msgs, None, temp=temp, timeout=timeout)
            txt = (getattr(r, "content", "") or "").strip()
            if txt and accept is not None and not accept(txt):
                _count(p.name, False)                      # it answered, but nothing usable: no rest, next model
                print(f"[llm {p.name}] unusable answer: {txt[:80]!r}")
                continue
            if txt:
                _count(p.name, True)
                if key:
                    if len(_cache) > CACHE_MAX:
                        _cache.clear()
                    _cache[key] = (time.time(), txt)
                return txt
        except Exception as e:
            _count(p.name, False)
            try:
                p.cool(e)
            except Exception:
                pass
            print(f"[llm {getattr(p, 'name', '?')}] failed: {repr(e)[:120]}")
            if _model_wide(e):
                slow.add(_model(p))
                _rest_siblings(agent, p)
    return ""


def _model(p):
    return (str(getattr(p, "base_url", "")), getattr(p, "model", None) or p.name)


def _model_wide(e):
    """A timeout or a server error (5xx): the model itself is slow or overloaded, whichever key asks."""
    code = getattr(e, "status_code", 0) or 0
    return code >= 500 or "Timeout" in repr(e) or "timed out" in str(e).lower()


def _rest_siblings(agent, p):
    """The other keys of this model rest a little, so the next call does not wait on them either."""
    until = time.time() + SIBLING_REST_S
    for q in getattr(agent, "providers", None) or []:
        if q is not p and _model(q) == _model(p) and getattr(q, "cool_until", 0) < until:
            q.cool_until = until


def _count(name, ok):
    s = STATS.setdefault(name, [0, 0])
    s[0 if ok else 1] += 1


def stats_line():
    """'gemini-2 12 ok · groq 3 ok, 2 failed' since the bot started, or ''."""
    return " · ".join(f"{n} {a} ok" + (f", {b} failed" if b else "") for n, (a, b) in sorted(STATS.items()))
