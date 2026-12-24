"""Linda's "About me" page (linda/skills/about.py), offline with a fake AI: its sources, the scrubber, the owner's
own "(mine)" lines, the size cap, undo, the prompts it reaches, /about and the Sunday job. Run: python tests/about_test.py"""
import datetime
import json
import pathlib
import sys
import tempfile

ROOT = next(p for p in pathlib.Path(__file__).resolve().parents if (p / "main.py").exists())
sys.path.insert(0, str(ROOT))
from linda import agent as agent_mod  # noqa: E402
from linda.agent import Agent  # noqa: E402
from linda.config import defaults_only  # noqa: E402
from linda.store import Store  # noqa: E402
from linda.memory import history, memory_files  # noqa: E402

agent_mod.online = lambda: True


class FakeSpeaker:
    def say(self, text, lang="en"):
        pass


tmp = pathlib.Path(tempfile.mkdtemp())
cfg = defaults_only()
cfg.update(data_dir=str(tmp / "data"), db_path=str(tmp / "t.db"), downloads_dir=str(tmp))
D = tmp / "data"
(D / "projects").mkdir(parents=True)
(D / "profile.md").write_text("# Profile\n- Software engineer in Tashkent\n- Learns piano and guitar\n")
(D / "goals.md").write_text("# Goals\n- [ ] Pass the driving test\n- [x] Old done goal\n")
(D / "ideas.md").write_text("# Ideas\n### SimpleLearn AI\n")
(D / "projects" / "uzbek-europe.md").write_text("# Uzbek Europe: progress log\n- 2026-12-20 · reel 3\n- 2026-12-23 · reel 4\n")
memory_files.init(cfg)
ag = Agent(cfg, Store(cfg["db_path"]), FakeSpeaker(), None, None, tg=None)
TODAY = datetime.date.today()
history.log_turn(cfg, "Vojdenie 40 min qildim", "uz", ["log_progress"], "Saved", channel="telegram")
history.log_turn(cfg, "lamp on", "en", ["smart_home"], "done", channel="voice")
from linda.skills import about as A  # noqa: E402

# ---- 1. sources and the build
src = A.sources(ag, TODAY)
for want in ("Software engineer in Tashkent", "Pass the driving test", "SimpleLearn AI", "uzbek-europe", "reel 4",
             "Vojdenie 40 min qildim"):
    assert want in src, want
assert "Old done goal" not in src and "lamp on" not in src                     # done goals, voice turns: out
PAGE = ("## Who I am\nSoftware engineer in Tashkent, learning piano. Call me at +998 90 123 45 67 or a@b.uz\n"
        "## People\n- his brother\n## Projects now\n- uzbek-europe: reel 4 done, salary 12500000 sum\n"
        "## How I write\n- Uzbek and English mixed: vojdenie, qildim\n## This month\n- driving test")
calls = []
r = A.build(ag, llm=lambda s, u: calls.append((s, u)) or PAGE, today=TODAY)
page = A.path(ag).read_text()
assert r["changed"] and page.startswith("## Who I am")
assert "+998" not in page and "a@b.uz" not in page and "12500000" not in page          # scrubbed
assert "never" in calls[-1][0].lower() and "phone" in calls[-1][0].lower()             # the rules travel with the call
# the owner's own lines survive a rebuild word for word
A.path(ag).write_text(page + "\n- Call me Muslimbek, never 'sir' (mine)\n")
A.build(ag, llm=lambda s, u: "## Who I am\nAn engineer.", today=TODAY)
assert "- Call me Muslimbek, never 'sir' (mine)" in A.path(ag).read_text()
assert A.prev_path(ag).read_text().startswith("## Who I am\nSoftware engineer")
# garbage or nothing: the page stays
before = A.path(ag).read_text()
assert A.build(ag, llm=lambda s, u: "", today=TODAY)["changed"] is False
assert A.build(ag, llm=lambda s, u: "ok", today=TODAY)["changed"] is False
assert A.path(ag).read_text() == before
# the cap
A.build(ag, llm=lambda s, u: "## Who I am\n" + "\n".join(f"- line {i} " + "x" * 60 for i in range(60)), today=TODAY)
capped = A.path(ag).read_text()
assert len(capped) <= A.MAX_CHARS and "(mine)" in capped                              # his line survives the cut
assert all(l.endswith(("x", "(mine)")) or l.startswith("##") or not l for l in capped.splitlines())   # whole lines
assert A.scrub("Driving test on 2027-01-10, call 90 123 45 67") == "Driving test on 2027-01-10, call"
assert A.scrub("reel 4 done, 3 videos") == "reel 4 done, 3 videos"
# undo: the previous page comes back
assert A.undo(ag) and "Call me Muslimbek" in A.path(ag).read_text()

# ---- 2. the page reaches every AI that reads his messages
from linda.brain import Brain  # noqa: E402
from linda.skills import digest, project_files  # noqa: E402
seen = []


class Msg_:
    def __init__(self, c):
        self.content, self.tool_calls = c, None


class Prov:
    name, enabled = "fake", True

    def ready(self):
        return True

    def chat(self, msgs, tools, **kw):
        seen.append(msgs[0]["content"])
        return Msg_("ok")

    def cool(self, e):
        pass


br = Brain(cfg, ag, FakeSpeaker(), None)
br.providers, br.extra_rules = [Prov()], ""
ag.brain = br
br._agent_loop("hi there")                                                       # a plain message, no "think" mode
assert "What you know about the owner" in seen[-1] and "Call me Muslimbek" in seen[-1]
assert A.block(ag).startswith("What you know about the owner")
got = []
digest.plan(ag, "• a\n\nqildim", lambda s, u: got.append(u) or '{"items": []}')
assert "Call me Muslimbek" in got[-1]
sysp = []
project_files.analyze(ag, "plan.md", "", "text", llm=lambda s, u: sysp.append(s) or "{}")
assert "Call me Muslimbek" in sysp[-1]
A.set_off(ag, True)
br._agent_loop("hi again")
assert "What you know about the owner" not in seen[-1] and A.block(ag) == ""
A.set_off(ag, False)
A.path(ag).unlink()
br._agent_loop("hi, no page")
assert "What you know about the owner" not in seen[-1]                            # no page yet: nothing, no crash
A.undo(ag) or A.path(ag).write_text("## Who I am\nAn engineer.\n- Call me Muslimbek, never 'sir' (mine)\n")
# ---- 3. /about in Telegram and the Sunday job
class TG:
    def __init__(self):
        self.out, self.edits = [], []

    def send(self, text):
        self.out.append((text, []))

    def send_buttons(self, html, rows, chat_id=None, here=False):
        self.out.append((html, rows))
        return 1

    def edit_message(self, chat_id, mid, html, buttons=None):
        self.edits.append((html, buttons))


tg = TG()
A.command(ag, tg, "")
assert "Call me Muslimbek" in tg.out[-1][0] and "(mine)" in tg.out[-1][0]
NEW = "## Who I am\nEngineer and piano learner.\n## This month\n- driving test"
A.build = (lambda real: (lambda agent, llm=None, today=None: real(agent, lambda s, u: NEW, today)))(A.build)
A.command(ag, tg, "update")
html, rows = tg.out[-1]
assert html.startswith("🪪 About you, updated") and rows == [[("↩️ Undo", "ab:u")]], (html, rows)
A.button(ag, tg, "ab:u", 1, 2)
assert "back" in tg.edits[-1][0] and "Engineer and piano learner" not in A.path(ag).read_text()
A.command(ag, tg, "update")
A.command(ag, tg, "update")                                                     # nothing new: says so, no Undo
assert tg.out[-1][0].startswith("Nothing new") and tg.out[-1][1] == []
A.command(ag, tg, "off")
assert A.is_off(ag) and "off" in tg.out[-1][0].lower()
n = len(tg.out)
ag.tg = tg
assert A.job(ag) is True and len(tg.out) == n                                    # off: the job does nothing
A.command(ag, tg, "on")
A.path(ag).unlink()
empty = TG()
A.command(ag, empty, "")
assert "/about update" in empty.out[-1][0]
from linda import config as C, scheduler as S  # noqa: E402
assert S.JOB_ACTIONS["about"] == "about"
assert {"id": "about", "at": "21:30", "action": "about", "days": ["sun"], "grace_h": 12} in C._fix_schedule([])
from linda.channels.telegram import common as CM, routing  # noqa: E402
assert "about" in CM._DESC and routing.on_telegram_button(ag, tg, "ab:u", 1, 2) is not None
print("all about tests passed")
