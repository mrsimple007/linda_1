"""Chess coach: PGN import, Stockfish analysis, report, puzzles with spaced repetition (needs stockfish; no network).
Run: python tests/chess_coach_test.py"""
import datetime as dt
import json
import pathlib
import shutil
import sys
import tempfile

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from linda.skills import chess_coach as cc  # noqa: E402
from linda.store import Store  # noqa: E402

if not shutil.which("stockfish"):
    sys.exit("stockfish not installed: skipped")

SCHOLAR = """[Event "Rated blitz game"]
[Site "https://lichess.org/AbCd1234"]
[UTCDate "2026.12.01"]
[UTCTime "10:00:00"]
[White "opponent1"]
[Black "MeOnLichess"]
[Result "1-0"]
[BlackElo "1500"]
[TimeControl "180+2"]
[ECO "C23"]
[Opening "Bishop's Opening"]

1. e4 { [%clk 0:03:00] } 1... e5 { [%clk 0:03:00] } 2. Bc4 { [%clk 0:02:58] } 2... Nc6 { [%clk 0:02:57] }
3. Qh5 { [%clk 0:02:55] } 3... Nf6 { [%clk 0:02:50] } 4. Qxf7# { [%clk 0:02:50] } 1-0

[Event "Casual"]
[White "someone"]
[Black "else"]
[Result "1-0"]

1. e4 e5 1-0

[Event "Rated bullet game"]
[Site "https://lichess.org/BuLLet01"]
[UTCDate "2026.12.01"]
[UTCTime "09:00:00"]
[White "MeOnLichess"]
[Black "fast"]
[Result "1-0"]
[TimeControl "60+0"]

1. e4 e5 2. Qh5 Nc6 3. Bc4 Nf6 4. Qxf7# 1-0
"""


class FakeTG:
    def __init__(self):
        self.out = []

    def send_styled(self, title, sections=(), footer="", icon="", intro=""):
        self.out.append(("card", title, intro, sections, footer))

    def send_html(self, body, plain=None):
        self.out.append(("html", body))

    def send_photo(self, url, caption=""):
        self.out.append(("photo", url, caption))
        return True


class Agent:
    def __init__(self, tmp):
        self.cfg = {"chess": {"names": ["MeOnLichess"], "coach_depth": 10, "coach_time": 0.2}}
        self.store = Store(str(tmp / "t.db"))
        self.data_dir = tmp / "data"
        self.said = []

    def say(self, text, lang=None):
        self.said.append(text)


tmp = pathlib.Path(tempfile.mkdtemp())
ag, tg = Agent(tmp), FakeTG()

# ---- import: my game in, someone else's game skipped, re-import is a no-op
# ---- speed: Lichess' rule (base + 40 x increment)
assert [cc.speed_of(x) for x in ("60+0", "120+1", "180+0", "180+2", "300+3", "600+0", "900+10", "-", "")] == \
    ["bullet", "bullet", "blitz", "blitz", "blitz", "rapid", "rapid", "correspondence", ""]

# ---- import: my blitz game in, someone else's game skipped, my bullet game skipped, re-import is a no-op
assert cc.import_pgn(ag, SCHOLAR, source="lichess") == {"added": 1, "unknown_side": 1, "already_had": 0, "other_speed": 1}
assert cc.import_pgn(ag, SCHOLAR) == {"added": 0, "unknown_side": 1, "already_had": 1, "other_speed": 1}
g = ag.store.q("SELECT id, user_color, outcome, opening, speed FROM coach_games")
assert g == [("AbCd1234", "black", "loss", "Bishop's Opening", "blitz")], g

# ---- analysis: 3...Nf6?? walks into Qxf7#
assert cc.analyse_pending(ag) == 1
ms = ag.store.q("SELECT move_no, played, best, kind, theme, puzzle, due, clock FROM coach_mistakes")
print("  mistakes:", ms)
blunder = [m for m in ms if m[1] == "Nf6"]
assert blunder and blunder[0][3] == "blunder" and blunder[0][4] == "allowed_mate" and blunder[0][5] == 1, ms
assert blunder[0][6] == str(dt.date.today()) and blunder[0][7] == 170       # due today; clock 2:50 read
assert ag.store.q("SELECT spent FROM coach_mistakes WHERE played='Nf6'")[0][0] == 9   # 2:57 + 2 s increment - 2:50
assert [cc.tempo_of(x) for x in (None, 0.5, 3, 19.9, 20)] == [None, "fast", "normal", "normal", "slow"]
best = blunder[0][2]
assert best in ("g6", "Qe7", "Qf6", "Nh6"), best                            # moves that stop mate

# ---- report numbers (no LLM in this test -> rule plan)
s = cc.stats(ag)
assert s["games_analysed"] == 1 and s["record"]["loss"] == 1 and s["per_game"]["blunder"] >= 1
assert s["mistakes_and_blunders_by_theme"].get("allowed_mate") == 1
assert s["by_speed"]["blitz"]["games"] == 1 and s["by_color"]["black"]["score_pct"] == 0
assert s["by_phase"]["opening"]["errors"] >= 1 and s["accuracy"] is not None
cards = cc.report_cards(ag)
assert [c[0] for c in cards] == ["Chess report · you", "Your typical mistakes", "Coach's notes"], cards
heads = [h for c in cards for h, _ in c[1]]
assert {"📊 Overview", "🧩 By phase", "⏱ Clock", "🎯 Weaknesses", "🗓 Next 7 days"} <= set(heads), heads
example = cards[1][1][0][1][0]
assert "opponent1" in example and "Nf6" in example and "lichess.org/AbCd1234#5" in example, example
print("  report:", heads)
print("  example:", example)

# ---- an old bullet game in the table (imported before speeds were filtered) is left out of everything
ag.store.x("INSERT INTO coach_games (id, source, white, black, user_color, outcome, time_control, played_at, pgn, "
           "analysed) VALUES ('OldBul01', 'lichess', 'MeOnLichess', 'x', 'white', 'win', '60+0', '2026-12-05 10:00:00',"
           " '', 2)")
cc.ensure(ag.store)                                                 # backfills speed
assert ag.store.q("SELECT speed FROM coach_games WHERE id='OldBul01'")[0][0] == "bullet"
assert cc.stats(ag)["games_analysed"] == 1
ag.store.x("UPDATE coach_games SET analysed=1 WHERE id='OldBul01'")
assert cc.analyse_pending(ag) == 0                                  # old-version bullet games are not re-analysed

# ---- puzzle: sent as a board picture, wrong answer, then right
assert cc.send_puzzle(ag, tg)
kind, url, caption = tg.out[-1]
assert kind == "photo" and "Black to move" in caption, tg.out[-1]
assert url.endswith(".png") or ("fen.gif" in url and "color=black" in url), url   # local PNG, or the URL when offline
assert cc.telegram_text(ag, tg, "what's the weather?") is False        # normal messages pass through
assert cc.telegram_text(ag, tg, "ok thanks") is False                   # chit-chat is not taken as a move
assert cc.telegram_text(ag, tg, "hint") and "💡" in tg.out[-1][1]
assert cc.telegram_text(ag, tg, "Kxe8") and "isn't a legal move" in tg.out[-1][1]
assert cc.telegram_text(ag, tg, "a6 or h6") and "One move, please" in tg.out[-1][1]   # two moves: pick one
assert cc.telegram_text(ag, tg, "Cf5") and "isn't a legal move" in tg.out[-1][1], tg.out[-1]  # never a task
assert cc.piece_letters("Cf5") == "Bf5" and cc.piece_letters("Сxe4") == "Bxe4" and cc.piece_letters("Кf6") == "Nf6"
assert cc.piece_letters("Call mom") == "Call mom"
assert cc.telegram_text(ag, tg, "a6") and "One more try" in tg.out[-1][1]      # a6 still allows mate
assert cc.telegram_text(ag, tg, best) and "Correct" in tg.out[-1][1], tg.out[-1]
row = ag.store.q("SELECT attempts, solved, interval, due FROM coach_mistakes WHERE played='Nf6'")[0]
assert row[:3] == (1, 1, 2) and row[3] == str(dt.date.today() + dt.timedelta(days=2)), row
assert cc.pending(ag) is None
assert cc.send_puzzle(ag, tg) is False and "All done" in tg.out[-1][2]      # nothing due until the day after tomorrow

# ---- a solved puzzle never comes back, even when its date comes
ag.store.x("UPDATE coach_mistakes SET due=? WHERE played='Nf6'", (str(dt.date.today()),))
assert cc.send_puzzle(ag, tg) is False and "All done" in tg.out[-1][2]

# ---- give up -> due tomorrow
ag.store.x("UPDATE coach_mistakes SET solved=0, due=? WHERE played='Nf6'", (str(dt.date.today()),))
cc.send_puzzle(ag, tg)
assert cc.telegram_text(ag, tg, "answer") and "The move was" in tg.out[-1][1]
assert ag.store.q("SELECT interval, due FROM coach_mistakes WHERE played='Nf6'")[0] == \
    (1, str(dt.date.today() + dt.timedelta(days=1)))

# ---- "/chess user NAME" again later: only games newer than the newest saved one are fetched
ag.store.set("chess:lichess_user", "MeOnLichess")
calls = []
cc.fetch_lichess = lambda agent, user, since_ms=None, until_ms=None, max_games=None: (
    calls.append((since_ms, until_ms, max_games)) or SCHOLAR.replace("AbCd1234", "NewG0001").replace("12.01", "12.03"))
out = cc.sync(ag)
assert calls[-1][0] == cc._ms("2026-12-01 10:00:00") + 1000 and calls[-1][1] is None, calls
assert out["added"] == 1 and out["new_ids"] == ["NewG0001"] and cc.stats(ag)["games_analysed"] == 2, out
assert "NewG0001" in cc.game_lines(ag, "NewG0001")
cc.sync(ag, older=True)                                             # /chess more: games before the oldest one
assert calls[-1][1] == cc._ms("2026-12-01 10:00:00") - 1000 and calls[-1][0] is None, calls

# ---- questions in plain words
assert cc.parse_query(ag, "show my losses in the Bishop's Opening") == {"outcome": "loss", "opening": "Bishop's Opening"}
assert cc.parse_query(ag, "my worst opening mistakes as black") == \
    {"color": "black", "phase": "opening", "what": "mistakes", "sort": "worst"}
assert cc.parse_query(ag, "games vs opponent1 this week") == {"opponent": "opponent1", "days": 7}
assert cc.looks_like_question(ag, "show my losses in the bishop's opening")
assert not cc.looks_like_question(ag, "show my losses this month")          # could be money: not chess
assert not cc.looks_like_question(ag, "Nf3")
r = cc.search(ag, {"outcome": "loss", "opening": "Bishop's Opening"})
assert r["what"] == "games" and set(r["rows"]) == {"AbCd1234", "NewG0001"} and r["total"]["games"] == 2, r
r = cc.search(ag, {"what": "mistakes", "phase": "opening", "sort": "worst"})
assert r["rows"] and r["rows"][0]["played"] == "Nf6", r
assert cc.search(ag, {"outcome": "win"})["rows"] == []
assert cc.telegram_text(ag, tg, "show my losses in the bishop's opening") and tg.out[-1][1] == "Your games"
assert "2 games" in tg.out[-1][3][0][0], tg.out[-1]
assert cc.telegram_text(ag, tg, "show my losses this month") is False
cc.telegram_command(ag, tg, "chess", "find worst opening mistakes")
assert tg.out[-1][1] == "Your mistakes" and "Nf6" in tg.out[-1][3][0][1][0], tg.out[-1]
ag.said.clear()
cc.tool(ag, {"action": "search", "query": "my losses in the bishop's opening"})
said = json.loads(ag.said[-1])
assert said["total"]["games"] == 2 and said["games"][0]["link"].startswith("https://lichess.org/"), said

# ---- weekly progress (games of Dec 1 and Dec 3 fall in the week ending Dec 3)
w = cc.weekly_card(ag, today=dt.date(2026, 12, 3))
assert w and w[1][0][1][0] == "Games: 2 (last week 0)", w
assert cc.weekly_card(ag, today=dt.date(2025, 1, 1)) is None or cc._week(ag, dt.date(2024, 12, 26),
                                                                         dt.date(2025, 1, 2))["games"] == 0

# ---- new puzzles: at most coach_new_per_day a day, repeats always
ag.cfg["chess"]["coach_new_per_day"] = 1
ag.store.x("UPDATE coach_mistakes SET attempts=0, solved=0, interval=0, due=? WHERE puzzle=1", (str(dt.date.today()),))
ag.store.set(f"chess:new:{dt.date.today()}", "")
rep_, allowed, waiting = cc.puzzle_queue(ag)
assert rep_ == [] and len(allowed) == 1 and waiting == 2, (rep_, allowed, waiting)
assert cc.send_puzzle(ag, tg) and "New puzzle · 0 more today" in tg.out[-1][2], tg.out[-1]
assert cc.send_puzzle(ag, tg) and tg.out[-1][2].count("New puzzle")          # the same one again: still allowed
cc.telegram_text(ag, tg, "answer")                                           # -> a repeat, due tomorrow
assert cc.send_puzzle(ag, tg) is False and "1 new ones are waiting" in tg.out[-1][2], tg.out[-1]
assert ag.store.q("SELECT count(*), sum(right) FROM coach_attempts")[0][0] >= 3
ag.cfg["chess"]["coach_new_per_day"] = 5

# ---- re-analysis keeps each mistake's id and its puzzle progress
pid = ag.store.q("SELECT id FROM coach_mistakes WHERE game_id='AbCd1234' AND played='Nf6'")[0][0]
ag.store.x("UPDATE coach_mistakes SET attempts=3, solved=2, interval=4, due='2099-01-01' WHERE id=?", (pid,))
ag.store.x("INSERT INTO coach_mistakes (game_id, ply, played, kind) VALUES ('AbCd1234', 99, 'gone', 'mistake')")
eng = cc.open_engine(ag.cfg)
try:
    cc.analyse_game(ag, "AbCd1234", eng)
finally:
    eng.quit()
row = ag.store.q("SELECT id, attempts, solved, interval, due FROM coach_mistakes WHERE game_id='AbCd1234' "
                 "AND played='Nf6'")
assert row == [(pid, 3, 2, 4, "2099-01-01")], row
assert not ag.store.q("SELECT 1 FROM coach_mistakes WHERE played='gone'")            # no longer a mistake: removed

# ---- small things
assert cc._fit(["x" * 100] * 50, budget=1000)[-1] == "…and 41 more"
assert cc.parse_query(ag, "my mistakes in the bishop's opening") == {"opening": "Bishop's Opening", "what": "mistakes"}
assert cc.parse_query(ag, "my worst mistakes in the bishop opening")["opening"] == "Bishop's Opening"
assert not cc.HINT.match("help") and cc.HINT.match("hint")
cards = cc.report_cards(ag)
ag.store.set("chess:notes", json.dumps({"key": "x", "notes": {"strengths": ["cached"], "llm": True}}))
s_ = cc.stats(ag)
key = f"{s_['games_analysed']}:{s_['period'][1]}:{s_['accuracy']}"
ag.store.set("chess:notes", json.dumps({"key": key, "notes": {"strengths": ["cached one"], "llm": True}}))
assert cc.coach_notes(ag, s_, [])["strengths"] == ["cached one"]                     # same games: no new LLM call

# ---- folder import (data_dir/chess/*.pgn) only reads a file again when it changes
(ag.data_dir / "chess").mkdir(parents=True)
(ag.data_dir / "chess" / "games.pgn").write_text(SCHOLAR.replace("AbCd1234", "ZzZz9999").replace("10:00", "11:00")
                                                 .replace("BuLLet01", "BuLLet02"))
assert cc.scan_folder(ag) == 1 and cc.scan_folder(ag) == 0

# ---- brain tool: report hands the model numbers
ag.said.clear()
cc.tool(ag, {"action": "report"})
said = json.loads(ag.said[-1])
assert "chess_stats" in said and said["examples"], said.keys()

print("all chess coach tests passed")
