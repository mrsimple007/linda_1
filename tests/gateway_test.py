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
print("all gateway tests passed")
