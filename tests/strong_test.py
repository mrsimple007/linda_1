"""Letters rotate across the strong free models (linda/skills/phd.py _strong): a rate-limited key hands over to the
next at once, 'lite' models are never 'strong', a model-wide failure rests that model's other keys, and when every
model rests the job says so and tries again by itself once. Offline, fake providers. Run: python tests/strong_test.py"""
import pathlib
import sys
import time

ROOT = next(p for p in pathlib.Path(__file__).resolve().parents if (p / "main.py").exists())
sys.path.insert(0, str(ROOT))
from linda.skills import phd  # noqa: E402
from linda.providers import Provider  # noqa: E402


class E429(Exception):
    status_code = 429


class E503(Exception):
    status_code = 503


class Fake:
    def __init__(self, name, fail=None, model="flash"):
        self.name, self.enabled, self.cool_until, self.fail, self.model = name, True, 0.0, fail, model
        self.base_url, self.calls = "https://g", 0

    def ready(self):
        return time.time() >= self.cool_until

    def cool(self, e):
        self.cool_until = time.time() + (900 if getattr(e, "status_code", 0) == 429 else 30)

    def chat(self, msgs, tools, **kw):
        self.calls += 1
        if self.fail:
            raise self.fail()
        return type("R", (), {"content": f"letter by {self.name}"})()


class Ag:
    pass


def agent(provs, pattern="gemini-*"):
    a = Ag()
    a.providers, a.cfg = provs, {"phd": {"letter_provider": pattern}}
    return a


# ---- 1. gemini-1 rate-limited: gemini-2 writes it at once (no waiting on gemini-1)
g1, g2, g3 = Fake("gemini-1", E429), Fake("gemini-2"), Fake("gemini-3")
lite = Fake("gemini-lite-1", model="lite")
t0 = time.time()
txt, who = phd._strong(agent([Fake("groq"), g1, g2, g3, lite]), "s", "u", patience=60)
assert (txt, who) == ("letter by gemini-2", "gemini-2") and g1.calls == 1 and g3.calls == 0, (txt, who)
assert time.time() - t0 < 2
# ---- 2. 'gemini-*' never counts the lite models as strong; OpenRouter is added after the patterns
names = [p.name for p in phd.strong_models(agent([Fake("groq"), lite, g1, g2, Fake("openrouter-1")]))]
assert names == ["gemini-1", "gemini-2", "openrouter-1"], names
assert [p.name for p in phd.strong_models(agent([lite, g1], "gemini-lite-*"))] == ["gemini-lite-1"]
# ---- 3. a 503 on one key rests that model's other keys; another model (OpenRouter) writes it
a, b, orr = Fake("gemini-1", E503), Fake("gemini-2"), Fake("openrouter-1", model="llama")
orr.base_url = "https://openrouter"
txt, who = phd._strong(agent([a, b, orr]), "s", "u", patience=60)
assert who == "openrouter-1" and b.calls == 0 and b.cool_until > time.time(), who
# ---- 4. every strong key rests past the patience: no waiting, the weaker fallback, at once
x, y = Fake("gemini-1"), Fake("gemini-2")
x.cool_until = y.cool_until = time.time() + 900
phd._llm = lambda agent, system, user, temp=0.1: "weak letter"
t0 = time.time()
assert phd._strong(agent([x, y]), "s", "u", patience=60) == ("weak letter", "fallback")
assert time.time() - t0 < 2
# ---- 5. Gemini's 429 messages: 'retryDelay' read, a daily quota rests 15 minutes
p = Provider.__new__(Provider)
p.name, p.cool_until = "gemini-1", 0.0
e = E429("429 RESOURCE_EXHAUSTED ... 'retryDelay': '41s'")
p.cool(e)
assert 40 <= p.cool_until - time.time() <= 42, p.cool_until - time.time()
p.cool(E429("Quota exceeded for metric: GenerateRequestsPerDayPerProjectPerModel-FreeTier"))
assert p.cool_until - time.time() >= 899
# ---- 6. every model busy: he hears it, and it tries once more by itself; a second failure says so plainly
sent, runs = [], []


class TG:
    def send_styled(self, title, sections=(), footer="", icon="", intro=""):
        sent.append(intro)


phd.RETRY_S = 0.2


def job():
    runs.append(1)
    raise phd.Busy("the AI did not return a full letter")


phd._background(TG(), "Motivation letter", job)
time.sleep(1.2)
assert len(runs) == 2, runs
assert any("try again by myself" in s for s in sent) and any("still busy after a second try" in s for s in sent), sent
assert not any("RuntimeError" in s or "Busy" in s for s in sent)
# ---- 7. an OPENROUTER... key in .env becomes OpenRouter models by itself (none pasted into config.yaml)
from linda import providers as PV  # noqa: E402
cfg = {"providers": [{"name": "gemini-1", "key_env": "GEMINI_API_KEY", "base_url": "g", "model": "m"},
                     {"name": "openrouter-1", "key_env": "OPENROUTER_API_KEY", "base_url": PV.OPENROUTER_URL,
                      "model": "x:free"}]}
env = {"OPENROUTER_7": "k", "OPENROUTER_API_KEY": "k", "OPENROUTER_EMPTY": " ", "GROQ_API_KEY": "k"}
got = PV.openrouter_from_env(cfg, env)
assert [g["key_env"] for g in got] == ["OPENROUTER_7"] * len(PV.OPENROUTER_MODELS), got   # the configured key: once
assert [g["name"] for g in got] == ["openrouter-2", "openrouter-3", "openrouter-4"], got   # names never clash
assert [g["model"] for g in got] == PV.OPENROUTER_MODELS and all(g["base_url"] == PV.OPENROUTER_URL for g in got)
assert [g["model"] for g in PV.openrouter_from_env({"openrouter_models": ["a:free"]}, env)] == ["a:free", "a:free"]
print("all strong model tests passed")
