"""The AI gateway (linda/llm_gateway.py): task routes, size limits, cache, counts. Run: python tests/gateway_test.py"""
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from linda import llm_gateway as G  # noqa: E402


class R:
    def __init__(self, c):
        self.content = c


class P:
    def __init__(self, name, fail=False):
        self.name, self.fail, self.enabled, self.calls, self.rested = name, fail, True, 0, False

    def ready(self):
        return not self.rested

    def chat(self, msgs, tools, temp=0.2, timeout=None):
        self.calls += 1
        if self.fail:
            raise RuntimeError("429 rate limit")
        return R(f"from {self.name}")

    def cool(self, e):
        self.rested = True


class A:
    def __init__(self, *provs, routes=None):
        self.providers, self.cfg = list(provs), {"llm": {"routes": routes or {}}}


groq, gem = P("groq"), P("gemini-2")
a = A(groq, gem)
assert G.ask(a, "s", "hello") == "from groq"                                     # general: the configured order
assert G.ask(a, "s", "hello", task="reader") == "from gemini-2"                  # the reader: Gemini first
big = "x" * 30000                                                                # ~10K tokens: over Groq's budget
groq.calls = 0
assert G.ask(A(groq, gem), "s", big) == "from gemini-2" and groq.calls == 0     # skipped, not failed and rested
bad = P("groq", fail=True)
assert G.ask(A(bad, P("mistral")), "s", "hi") == "from mistral" and bad.rested   # a failure moves on, the model rests
assert G.ask(A(P("groq", fail=True)), "s", "hi") == ""                           # nothing left: ''
c = P("gemini-2")
G._cache.clear()
assert G.ask(A(c), "s", "same", temp=0) == G.ask(A(c), "s", "same", temp=0) and c.calls == 1   # cached
G.ask(A(c), "s", "same", temp=0.4)
assert c.calls == 2                                                              # temp > 0: never cached
assert G.ask(A(groq, gem, routes={"general": ["gemini-2"]}), "s", "hi2") == "from gemini-2"   # config wins
assert "gemini-2" in G.stats_line() and "failed" in G.stats_line()
# an answer the caller can't use (broken JSON): the next model is asked, nothing is cached, the model doesn't rest
from linda.business.finance import json_obj  # noqa: E402


class Says(P):
    def __init__(self, name, text):
        super().__init__(name)
        self.text = text

    def chat(self, msgs, tools, temp=0.2, timeout=None):
        self.calls += 1
        return R(self.text)


G._cache.clear()
broken, good = Says("gemini-1", '{"items": [{"tool": "x" "args": {}}]}'), Says("groq", '{"items": []}')
ok = lambda t: json_obj(t) is not None                                          # noqa: E731
assert G.ask(A(broken, good), "s", "plan", temp=0, task="reader", accept=ok) == '{"items": []}'
assert not broken.rested and good.calls == 1
G._cache.clear()
assert G.ask(A(broken), "s", "plan2", temp=0, accept=ok) == ""                   # only broken answers: ''
assert G.ask(A(broken), "s", "plan2", temp=0, accept=ok) == "" and broken.calls == 3   # and it was never cached
assert G.ask(A(broken), "s", "plan3", temp=0) == broken.text                     # no accept: unchanged behaviour
assert json_obj('```json\n{"items": [1, 2,],}\n```') == {"items": [1, 2]}       # fences and trailing commas
assert json_obj('{"a": "x" "b": 1}') is None and json_obj("") is None and json_obj("[1]") is None
# a timeout / 5xx is the MODEL: its other keys are skipped this call and rest; a 429 is per key: the next key is tried
class Timeout(Exception):
    pass


class Keyed(P):
    def __init__(self, name, model, err=None):
        super().__init__(name)
        self.model, self.base_url, self.err, self.cool_until = model, "https://g/", err, 0

    def ready(self):
        return G.time.time() >= self.cool_until

    def chat(self, msgs, tools, temp=0.2, timeout=None):
        self.calls += 1
        if self.err:
            raise self.err
        return R(f"from {self.name}")

    def cool(self, e):
        self.cool_until = G.time.time() + 120


G._cache.clear()
k1, k2, k3 = (Keyed(f"gemini-{i}", "flash", Timeout("Request timed out.")) for i in (1, 2, 3))
lite = Keyed("gemini-lite-1", "flash-lite")
a = A(k1, k2, k3, lite)
assert G.ask(a, "s", "slow model") == "from gemini-lite-1"
assert (k1.calls, k2.calls, k3.calls) == (1, 0, 0)                              # one 30 s wait, not three
assert not k2.ready() and not k3.ready() and lite.ready()                        # the next call skips them too
err503 = Exception("overloaded")
err503.status_code = 503
assert G._model_wide(err503) and G._model_wide(Timeout("Request timed out.")) and not G._model_wide(RuntimeError("429"))
q1, q2 = Keyed("gemini-1", "flash", RuntimeError("429 rate limit")), Keyed("gemini-2", "flash")
assert G.ask(A(q1, q2), "s", "quota") == "from gemini-2"                         # per key: the next key answers
# forced providers (one thread only), the route override, JSON mode
import threading  # noqa: E402


class JP(P):
    def __init__(self, name, reject_json=False):
        super().__init__(name)
        self.reject_json, self.formats = reject_json, []

    def chat(self, msgs, tools, temp=0.2, timeout=None, response_format=None):
        self.calls += 1
        self.formats.append(response_format)
        if response_format and self.reject_json:
            e = RuntimeError("Error code: 400 - response_format is not supported")
            e.status_code = 400
            raise e
        return R(f"from {self.name}")


G._cache.clear()
g1, q1 = JP("gemini-1"), JP("groq")
a = A(g1, q1)
other = []
with G.force(["groq"]):
    assert G.ask(a, "s", "forced", task="reader") == "from groq"
    t = threading.Thread(target=lambda: other.append(G.ask(a, "s", "elsewhere", task="reader")))
    t.start()
    t.join()
assert other == ["from gemini-1"]                                                 # another thread: the normal order
assert G.ask(a, "s", "after", task="reader") == "from gemini-1"                   # and after the block too


class KV:
    def __init__(self):
        self.d = {}

    def get(self, k):
        return self.d.get(k)

    def set(self, k, v):
        self.d[k] = v


a.store = KV()
G.set_route(a, "reader", ["groq", "gemini-1"])
assert [p.name for p in G._order(a, "reader")][:2] == ["groq", "gemini-1"]
assert [p.name for p in G._order(a, "general")][0] == "gemini-1"                  # only that task
G.set_route(a, "reader", [])
assert [p.name for p in G._order(a, "reader")][0] == "gemini-1"
G._cache.clear()
assert G.ask(A(g1), "s", "j", task="reader", json=True) == "from gemini-1" and g1.formats[-1] == {"type": "json_object"}
assert G.ask(A(g1), "s", "j2") == "from gemini-1" and g1.formats[-1] is None
nj = JP("mistral", reject_json=True)
assert G.ask(A(nj), "s", "j3", json=True) == "from mistral" and nj.formats == [{"type": "json_object"}, None]
assert not nj.rested                                                              # a format it lacks is not a failure
off = A(JP("gemini-1"))
off.cfg["llm"]["json_mode"] = False
G.ask(off, "s", "j4", json=True)
assert off.providers[0].formats == [None]                                          # switched off in config
print("all gateway tests passed")
