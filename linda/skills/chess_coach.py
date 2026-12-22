"""Chess coach from YOUR games: import (Lichess or .pgn files), Stockfish analysis, a detailed report, puzzles.

Where games come from
  - Lichess username (/chess user NAME): the first time your last `coach_games` blitz/rapid games; every later sync
    (typing it again, /chess sync, the daily job) adds only games newer than your newest saved one; /chess more adds
    older ones. No login needed (Lichess wants a descriptive User-Agent, sent below); if Lichess still refuses,
    LICHESS_TOKEN in .env helps (lichess.org/account/oauth/token, no scopes: public games only).
  - a pasted game link (lichess.org/AbCd1234): analysed whatever its speed (you asked for that game).
  - .pgn files: sent to the bot in Telegram, or dropped into <data_dir>/chess/ (read at every sync).
  Only the speeds in chess.coach_speeds are kept (default blitz, rapid). Speed = Lichess' rule: base + 40 x increment.

What the code decides (numbers) and what the LLM does (words)
  Stockfish rates every position; a move is an inaccuracy / mistake / blunder when your winning chances drop by
  0.1 / 0.2 / 0.3 (Lichess' scale, -1..1). Accuracy per move uses Lichess' formula. Per game the code also keeps the
  loss per phase, your clock at moves 20 and 30, the best and worst position you had (thrown wins, saved losses).
  The LLM only turns those numbers and real examples into strengths, weaknesses, a plan and a checklist.

Puzzles are positions where you went wrong: find the move you missed. Right -> it comes back later (2, 4, 8... days),
wrong -> tomorrow. Telegram: /chess, /chess user NAME, /chess sync, /chess more, /puzzle; answer with a move.
"""
import datetime as dt
import hashlib
import io
import json
import math
import os
import pathlib
import re
import shutil
import threading
import time

import chess
import chess.engine
import chess.pgn
import requests

API = "https://lichess.org"
GIF = "https://lichess1.org/export/fen.gif"
UA = {"User-Agent": "linda-chess-coach (personal assistant)"}
THRESHOLDS = (("blunder", 0.3), ("mistake", 0.2), ("inaccuracy", 0.1))
VALUES = {chess.PAWN: 1, chess.KNIGHT: 3, chess.BISHOP: 3, chess.ROOK: 5, chess.QUEEN: 9, chess.KING: 0}
MATE = 10000
VERSION = 4                         # analysis version: games analysed by an older one are analysed again
WINNING = 0.5                       # winning chances >= this (about +3) = a winning position
PUZZLE_WINDOW = 12 * 3600           # a puzzle waits this long for your answer
SPEEDS = ("ultraBullet", "bullet", "blitz", "rapid", "classical", "correspondence")
GIVE_UP = re.compile(r"^\s*(answer|solution|show( me)?|give up|i give up|skip|pass|javob|ko'?rsat|ответ|покажи|сдаюсь|пропуст\w*)\s*[.!]?\s*$", re.I)
HINT = re.compile(r"^\s*(hint|clue|give me a hint|maslahat|ishora|подсказк\w*)\s*[.!?]?\s*$", re.I)
MOVE_LIKE = re.compile(r"[KQRBNkqrbn]?[a-h]?[1-8]?x?[a-h][1-8](=[QRBNqrbn])?[+#]?|[a-h][1-8]\s*[- ]?\s*[a-h][1-8]|"
                       r"[O0]-[O0](-[O0])?")
GAME_LINK = re.compile(r"lichess\.org/(?:game/)?([A-Za-z0-9]{8})(?:[A-Za-z0-9]{4})?\b")

SCHEMA = """
CREATE TABLE IF NOT EXISTS coach_games (
  id TEXT PRIMARY KEY, source TEXT, white TEXT, black TEXT, user_color TEXT, result TEXT, outcome TEXT,
  opening TEXT, eco TEXT, time_control TEXT, played_at TEXT, user_rating INTEGER, pgn TEXT,
  analysed INTEGER DEFAULT 0, acpl REAL, imported_at TEXT);
CREATE TABLE IF NOT EXISTS coach_mistakes (
  id INTEGER PRIMARY KEY AUTOINCREMENT, game_id TEXT, ply INTEGER, move_no INTEGER, fen TEXT, last_move TEXT,
  played TEXT, best TEXT, best_uci TEXT, line TEXT, cp_before INTEGER, cp_after INTEGER, loss INTEGER,
  wc_drop REAL, kind TEXT, phase TEXT, theme TEXT, clock INTEGER, puzzle INTEGER DEFAULT 0,
  due TEXT, interval INTEGER DEFAULT 0, attempts INTEGER DEFAULT 0, solved INTEGER DEFAULT 0, last_seen TEXT,
  UNIQUE(game_id, ply));
CREATE TABLE IF NOT EXISTS coach_attempts (
  id INTEGER PRIMARY KEY AUTOINCREMENT, mistake_id INTEGER, day TEXT, right INTEGER, ts TEXT);
"""
NEW_COLUMNS = {"coach_games": [("speed", "TEXT"), ("termination", "TEXT"), ("opp_rating", "INTEGER"),
                               ("rating_diff", "INTEGER"), ("accuracy", "REAL"), ("max_wc", "REAL"),
                               ("min_wc", "REAL"), ("details", "TEXT")],
               "coach_mistakes": [("spent", "REAL")]}

_sync_lock = threading.Lock()


# ---------------------------------------------------------------- setup
def ensure(store):
    with store.lock:
        store.db.executescript(SCHEMA)
        for table, cols in NEW_COLUMNS.items():
            have = {r[1] for r in store.db.execute(f"PRAGMA table_info({table})")}
            for name, typ in cols:
                if name not in have:
                    store.db.execute(f"ALTER TABLE {table} ADD COLUMN {name} {typ}")
        for gid, tc in store.db.execute("SELECT id, time_control FROM coach_games WHERE speed IS NULL").fetchall():
            store.db.execute("UPDATE coach_games SET speed=? WHERE id=?", (speed_of(tc), gid))
        store.db.commit()


def kept(agent, alias="coach_games"):
    """SQL: only games of the coach's speeds (and files without a time control). Other speeds stay stored, unused."""
    names = ",".join(f"'{x}'" for x in speeds(agent.cfg))
    return f"({alias}.speed IN ({names}) OR {alias}.speed = '' OR {alias}.speed IS NULL)"


def ccfg(cfg):
    c = dict((cfg or {}).get("chess") or {})
    c.setdefault("coach_games", 30)          # first sync / "more": how many games
    c.setdefault("coach_max_new", 100)       # a later sync adds at most this many new games
    c.setdefault("coach_depth", 16)          # Stockfish depth per position (time cap below)
    c.setdefault("coach_time", 0.4)          # seconds per position at most
    c.setdefault("coach_speeds", "blitz,rapid")
    c.setdefault("coach_engines", 3)         # Stockfish processes analysing games side by side
    c.setdefault("coach_new_per_day", 5)     # new puzzles a day (repeats of old ones always come)
    return c


def speeds(cfg):
    raw = ccfg(cfg)["coach_speeds"]
    items = raw if isinstance(raw, (list, tuple)) else str(raw).split(",")
    return [s.strip() for s in items if s.strip() in SPEEDS] or ["blitz", "rapid"]


def speed_of(tc):
    """Lichess' rule: estimated game time = base + 40 x increment. '' when unknown (over-the-board files)."""
    if not tc or tc in ("?", ""):
        return ""
    if tc == "-":
        return "correspondence"
    m = re.match(r"(\d+)(?:\+(\d+))?$", tc)
    if not m:
        return ""
    est = int(m.group(1)) + 40 * int(m.group(2) or 0)
    return ("ultraBullet" if est < 30 else "bullet" if est < 180 else "blitz" if est < 480
            else "rapid" if est < 1500 else "classical")


def username(agent):
    return (agent.store.get("chess:lichess_user") or ccfg(agent.cfg).get("lichess_user") or "").strip()


def my_names(agent):
    names = {username(agent).lower()} | {str(n).lower() for n in ccfg(agent.cfg).get("names", [])}
    return {n for n in names if n}


def folder(agent):
    return agent.data_dir / "chess"


def win_chance(cp):
    """Centipawns (side's view) -> winning chances in -1..1 (Lichess' formula)."""
    return 2 / (1 + math.exp(-0.00368208 * max(-MATE, min(MATE, cp)))) - 1


def move_accuracy(wc_before, wc_after):
    """Lichess' accuracy of one move from the winning chances before and after (both -1..1). 0..100."""
    a, b = 50 + 50 * wc_before, 50 + 50 * wc_after
    if b >= a:
        return 100.0
    return max(0.0, min(100.0, 103.1668100711649 * math.exp(-0.04354415386753951 * (a - b)) - 3.166924740191411))


def game_accuracy(cps_white):
    """Lichess' game accuracy (volatility-weighted mean + harmonic mean of move accuracies).
    cps_white: eval in centipawns (White's view) after each move. -> (white, black). Checked against Lichess'
    own numbers on 68 player-games: identical."""
    import statistics

    def wp(cp):
        return 50 + 50 * win_chance(max(-1000, min(1000, cp)))
    wps = [wp(15)] + [wp(c) for c in cps_white]
    ws = max(2, min(8, len(cps_white) // 10))
    windows = [wps[:ws]] * (min(ws, len(wps)) - 2) + [wps[i:i + ws] for i in range(max(1, len(wps) - ws + 1))]
    weights = [max(0.5, min(12, statistics.pstdev(w))) for w in windows]
    per = {True: [], False: []}
    for i in range(min(len(wps) - 1, len(weights))):
        white = i % 2 == 0
        a, b = (wps[i], wps[i + 1]) if white else (100 - wps[i], 100 - wps[i + 1])
        acc = 100.0 if b >= a else max(0.0, min(100.0, 103.1668100711649 * math.exp(
            -0.04354415386753951 * (a - b)) - 3.166924740191411 + 1))
        per[white].append((acc, weights[i]))
    out = []
    for white in (True, False):
        xs = per[white]
        if not xs:
            out.append(None)
            continue
        wm = sum(a * w for a, w in xs) / sum(w for _, w in xs)
        hm = len(xs) / sum(1 / max(1, a) for a, _ in xs)
        out.append(round((wm + hm) / 2, 1))
    return tuple(out)


def open_engine(cfg, threads=2):
    path = shutil.which("stockfish")
    if not path:
        return None
    eng = chess.engine.SimpleEngine.popen_uci(path)
    try:
        eng.configure({"Threads": int(threads), "Hash": 64})
    except Exception:
        pass
    return eng


def _limit(cfg):
    c = ccfg(cfg)
    return chess.engine.Limit(depth=int(c["coach_depth"]), time=float(c["coach_time"]))


def _ms(played_at):
    try:
        return int(dt.datetime.strptime(played_at[:19], "%Y-%m-%d %H:%M:%S")
                   .replace(tzinfo=dt.timezone.utc).timestamp() * 1000)
    except (TypeError, ValueError):
        return None


# ---------------------------------------------------------------- import
def _game_id(game, pgn_text):
    h = game.headers
    gid = h.get("GameId") or ""
    if not gid:
        m = GAME_LINK.search(h.get("Site", ""))
        gid = m.group(1) if m else ""
    return gid or "pgn-" + hashlib.sha1(pgn_text.encode()).hexdigest()[:12]


def _played_at(h):
    d = (h.get("UTCDate") or h.get("Date") or "").replace(".", "-")
    t = h.get("UTCTime") or ""
    return f"{d} {t}".strip() if re.match(r"\d{4}-\d{2}-\d{2}", d) else ""


def _int(s):
    s = str(s or "").strip()
    return int(s) if re.fullmatch(r"[+-]?\d+", s) else None


def import_pgn(agent, text, source="file", limit=None, any_speed=False):
    """Every game in a PGN text -> coach_games (new ones only, at most `limit`; only the coach's speeds unless
    any_speed). -> dict added / unknown_side / already_had / other_speed."""
    ensure(agent.store)
    names, keep = my_names(agent), set(speeds(agent.cfg))
    out = {"added": 0, "unknown_side": 0, "already_had": 0, "other_speed": 0}
    stream = io.StringIO(text)
    while True:
        try:
            game = chess.pgn.read_game(stream)
        except Exception as e:
            print("[chess coach] bad PGN:", repr(e)[:100])
            break
        if game is None or (limit and out["added"] >= limit):
            break
        h = game.headers
        if h.get("Variant", "Standard") not in ("Standard", "From Position") or not list(game.mainline_moves()):
            continue
        speed = speed_of(h.get("TimeControl", ""))
        if not any_speed and speed and speed not in keep:
            out["other_speed"] += 1
            continue
        pgn = game.accept(chess.pgn.StringExporter(headers=True, variations=False, comments=True))
        white, black = h.get("White", "?"), h.get("Black", "?")
        color = "white" if white.lower() in names else "black" if black.lower() in names else ""
        if not color:
            out["unknown_side"] += 1
            continue
        gid = _game_id(game, pgn)
        if agent.store.q("SELECT 1 FROM coach_games WHERE id=?", (gid,)):
            out["already_had"] += 1
            continue
        res = h.get("Result", "*")
        outcome = {"1-0": "win" if color == "white" else "loss", "0-1": "win" if color == "black" else "loss",
                   "1/2-1/2": "draw"}.get(res, "")
        me, opp = ("White", "Black") if color == "white" else ("Black", "White")
        agent.store.x(
            "INSERT INTO coach_games (id, source, white, black, user_color, result, outcome, opening, eco, "
            "time_control, played_at, user_rating, pgn, imported_at, speed, termination, opp_rating, rating_diff) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (gid, source, white, black, color, res, outcome, h.get("Opening", ""), h.get("ECO", ""),
             h.get("TimeControl", ""), _played_at(h), _int(h.get(f"{me}Elo")), pgn,
             dt.datetime.now().isoformat(timespec="seconds"), speed, h.get("Termination", ""),
             _int(h.get(f"{opp}Elo")), _int(h.get(f"{me}RatingDiff"))))
        out["added"] += 1
    return out


def _token_headers():
    h = dict(UA)
    tok = os.getenv("LICHESS_TOKEN", "").strip()
    if tok:
        h["Authorization"] = f"Bearer {tok}"
    return h


class NeedToken(Exception):
    pass


def fetch_lichess(agent, user, since_ms=None, until_ms=None, max_games=None):
    """-> PGN text of the user's blitz/rapid games (newest first). Raises NeedToken / ValueError."""
    params = {"clocks": "true", "opening": "true", "evals": "false", "perfType": ",".join(speeds(agent.cfg)),
              "max": int(max_games or ccfg(agent.cfg)["coach_games"])}
    if since_ms:
        params["since"] = int(since_ms)
    if until_ms:
        params["until"] = int(until_ms)
    r = requests.get(f"{API}/api/games/user/{user}", params=params,
                     headers={**_token_headers(), "Accept": "application/x-chess-pgn"}, timeout=180)
    if r.status_code in (401, 403, 404):
        exists = requests.get(f"{API}/api/user/{user}", headers=UA, timeout=20).status_code == 200
        if not exists:
            raise ValueError(f"Lichess has no user called {user}.")
        if not os.getenv("LICHESS_TOKEN"):
            raise NeedToken()
        raise ValueError(f"Lichess refused the download ({r.status_code}). Check LICHESS_TOKEN in .env.")
    if r.status_code == 429:
        raise ValueError("Lichess says too many requests: try again in a minute.")
    r.raise_for_status()
    return r.text


def fetch_game(game_id):
    r = requests.get(f"{API}/game/export/{game_id}", params={"clocks": "true", "opening": "true", "evals": "false"},
                     headers=UA, timeout=30)
    if r.status_code == 404:
        raise ValueError(f"Lichess has no game {game_id}.")
    r.raise_for_status()
    return r.text


def scan_folder(agent):
    """New or changed .pgn files in <data_dir>/chess/ -> import. -> games added."""
    d = folder(agent)
    if not d.is_dir():
        return 0
    seen = json.loads(agent.store.get("chess:files") or "{}")
    added = 0
    for p in sorted(d.glob("*.pgn")):
        key, stamp = p.name, str(p.stat().st_mtime)
        if seen.get(key) == stamp:
            continue
        try:
            added += import_pgn(agent, p.read_text(encoding="utf-8", errors="replace"), source=f"file:{p.name}")["added"]
            seen[key] = stamp
        except Exception as e:
            print(f"[chess coach] {p.name}:", repr(e)[:120])
    agent.store.set("chess:files", json.dumps(seen))
    return added


def _lichess_span(agent, user):
    """(newest, oldest) played_at of this user's saved Lichess games, or (None, None)."""
    r = agent.store.q("SELECT max(played_at), min(played_at) FROM coach_games WHERE source='lichess' AND "
                      f"(lower(white)=? OR lower(black)=?) AND played_at != '' AND {kept(agent)}", (user.lower(), user.lower()))
    return r[0] if r else (None, None)


# ---------------------------------------------------------------- analysis
def _material(board):
    return sum(VALUES[p.piece_type] for p in board.piece_map().values() if p.piece_type != chess.PAWN)


def _phase(board, move_no):
    if _material(board) <= 26:                # both sides' pieces without pawns; the start is 62
        return "endgame"
    return "opening" if move_no <= 12 else "middlegame"


def _base_seconds(tc):
    m = re.match(r"(\d+)\+", tc or "")
    return int(m.group(1)) if m else 0


def _increment(tc):
    m = re.match(r"\d+\+(\d+)", tc or "")
    return int(m.group(1)) if m else 0


FAST, SLOW = 3, 20                  # seconds: a move under FAST is quick, SLOW or more is a long think
TEMPO_FROM = 11                     # moves 1-10 are mostly known theory, played fast on purpose: not counted


def tempo_of(spent):
    return None if spent is None else "fast" if spent < FAST else "slow" if spent >= SLOW else "normal"


def _theme(board_before, board_after, before, after, best, reply, clock, base):
    """Why the move went wrong, as far as code can tell."""
    if before >= MATE - 100 and after < MATE - 100:
        return "missed_mate"
    if after <= -(MATE - 100) and before > -(MATE - 100):
        return "allowed_mate"
    if clock is not None and (clock < 30 or (base and clock < base * 0.1)):
        return "time_trouble"
    if reply is not None and board_after.is_capture(reply):
        victim, taker = board_after.piece_at(reply.to_square), board_after.piece_at(reply.from_square)
        if victim and taker and VALUES[victim.piece_type] >= 3:
            last = board_after.peek()                          # your move: was it itself a capture (a trade)?
            took = board_before.piece_at(last.to_square) if board_before.is_capture(last) else None
            took_v = VALUES[took.piece_type] if took else 0
            defended = board_after.is_attacked_by(victim.color, reply.to_square)
            cheaper = VALUES[taker.piece_type] < VALUES[victim.piece_type]
            if VALUES[victim.piece_type] > took_v and (not defended or cheaper):   # a real loss, not an even trade
                return "hung_piece"
    if best is not None and (board_before.is_capture(best) or board_before.gives_check(best)):
        return "missed_tactic"
    if reply is not None and (board_after.is_capture(reply) or board_after.gives_check(reply)):
        return "allowed_tactic"                                # the opponent's best answer is a capture or check
    return "positional"


def analyse_game(agent, game_id, engine):
    """Rate every position of one game; store your mistakes and the game's numbers. -> mistakes found (any kind)."""
    row = agent.store.q("SELECT pgn, user_color, time_control FROM coach_games WHERE id=?", (game_id,))
    if not row:
        return 0
    pgn, color, tc = row[0]
    game = chess.pgn.read_game(io.StringIO(pgn))
    nodes = list(game.mainline())
    user = chess.WHITE if color == "white" else chess.BLACK
    sign, limit, base = (1 if user == chess.WHITE else -1), _limit(agent.cfg), _base_seconds(tc)
    inc, my_prev = _increment(tc), (_base_seconds(tc) or None)
    board, evals = game.board(), []
    for i in range(len(nodes) + 1):
        if board.is_game_over():
            outcome = board.outcome()
            cp = 0 if outcome.winner is None else (MATE if outcome.winner == chess.WHITE else -MATE)
            evals.append((cp, []))
        else:
            info = engine.analyse(board, limit)
            evals.append((info["score"].white().score(mate_score=MATE), info.get("pv") or []))
        if i < len(nodes):
            board.push(nodes[i].move)

    board, found, losses, accs, rows = game.board(), 0, [], [], []
    phases = {p: {"moves": 0, "loss": 0, "errors": 0, "acc": 0.0} for p in ("opening", "middlegame", "endgame")}
    clocks, wcs = {}, [win_chance(sign * e[0]) for e in evals]
    tempo = {b: {"moves": 0, "errors": 0} for b in ("fast", "normal", "slow")}
    for i, node in enumerate(nodes):
        if board.turn != user:
            board.push(node.move)
            continue
        move_no = i // 2 + 1
        before, after = sign * evals[i][0], sign * evals[i + 1][0]
        pv, reply_pv = evals[i][1], evals[i + 1][1]
        best = pv[0] if pv else None
        loss = min(1000, max(0, before - after))
        drop = win_chance(before) - win_chance(after)
        acc = move_accuracy(win_chance(before), win_chance(after))
        losses.append(loss)
        accs.append(acc)
        clock = node.clock()
        spent = None if clock is None or my_prev is None else round(max(0.0, my_prev + inc - clock), 1)
        my_prev = clock if clock is not None else my_prev
        if clock is not None and move_no in (20, 30):
            clocks[move_no] = clock
        phase = _phase(board, move_no)
        ph = phases[phase]
        ph["moves"] += 1
        ph["loss"] += loss
        ph["acc"] += acc
        kind = next((k for k, t in THRESHOLDS if drop >= t), None)
        serious = bool(kind in ("mistake", "blunder") and node.move != best)
        bucket = tempo_of(spent)
        if bucket and move_no >= TEMPO_FROM:
            tempo[bucket]["moves"] += 1
            tempo[bucket]["errors"] += serious
        if kind and node.move != best:
            if kind in ("mistake", "blunder"):
                ph["errors"] += 1
            before_board = board.copy()
            played = board.san(node.move)
            best_san = board.san(best) if best else ""
            line = _san_line(board, pv[:5])
            fen, last = board.fen(), (board.peek().uci() if board.move_stack else "")
            board.push(node.move)
            theme = _theme(before_board, board, before, after, best, reply_pv[0] if reply_pv else None, clock, base)
            # a puzzle: a clear miss, not already lost, not still winning easily after the mistake
            puzzle = int(kind in ("mistake", "blunder") and win_chance(before) > -0.7 and win_chance(after) < 0.7
                         and best is not None)
            rows.append((game_id, i, move_no, fen, last, played, best_san, best.uci() if best else "", line,
                         before, after, int(loss), round(drop, 3), kind, phase, theme,
                         int(clock) if clock is not None else None, puzzle, str(dt.date.today()) if puzzle else None,
                         spent))
            found += 1
            continue
        board.push(node.move)
    # re-analysis updates rows in place (same id: a puzzle in progress, the attempt log and today's list of new
    # puzzles point at it) and keeps puzzle progress; positions that are no longer mistakes go
    with agent.store.lock:
        agent.store.db.executemany(
            "INSERT INTO coach_mistakes (game_id, ply, move_no, fen, last_move, played, best, best_uci, line, "
            "cp_before, cp_after, loss, wc_drop, kind, phase, theme, clock, puzzle, due, spent) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(game_id, ply) DO UPDATE SET "
            "move_no=excluded.move_no, fen=excluded.fen, last_move=excluded.last_move, played=excluded.played, "
            "best=excluded.best, best_uci=excluded.best_uci, line=excluded.line, cp_before=excluded.cp_before, "
            "cp_after=excluded.cp_after, loss=excluded.loss, wc_drop=excluded.wc_drop, kind=excluded.kind, "
            "phase=excluded.phase, theme=excluded.theme, clock=excluded.clock, spent=excluded.spent, "
            "puzzle=excluded.puzzle, due=CASE WHEN coach_mistakes.attempts > 0 THEN coach_mistakes.due "
            "ELSE COALESCE(coach_mistakes.due, excluded.due) END", rows)
        keep = [r[1] for r in rows]
        if keep:
            agent.store.db.execute(f"DELETE FROM coach_mistakes WHERE game_id=? AND ply NOT IN "
                                   f"({','.join('?' * len(keep))})", (game_id, *keep))
        else:                                  # "NOT IN ()" is not SQL, and "NOT IN (NULL)" deletes nothing
            agent.store.db.execute("DELETE FROM coach_mistakes WHERE game_id=?", (game_id,))
        agent.store.db.commit()
    details = {"phases": {k: v for k, v in phases.items() if v["moves"]},
               "clock_pct": {str(k): round(100 * v / base) for k, v in clocks.items()} if base else {},
               "tempo": tempo,
               "user_moves": len(losses)}
    agent.store.x("UPDATE coach_games SET analysed=?, acpl=?, accuracy=?, max_wc=?, min_wc=?, details=? WHERE id=?",
                  (VERSION, round(sum(losses) / len(losses), 1) if losses else 0.0,
                   game_accuracy([e[0] for e in evals[1:]])[0 if user == chess.WHITE else 1],
                   round(max(wcs[:-1] or [0]), 3), round(min(wcs[:-1] or [0]), 3), json.dumps(details), game_id))
    return found


def _san_line(board, moves):
    b, out = board.copy(), []
    for m in moves:
        if m not in b.legal_moves:
            break
        out.append(b.san(m))
        b.push(m)
    return " ".join(out)


def analyse_pending(agent, progress=None, limit=150):
    """Analyse new games (and kept-speed games of an older analysis version), `coach_engines` at a time."""
    ids = [r[0] for r in agent.store.q(
        f"SELECT id FROM coach_games WHERE (analysed = 0 OR (analysed < ? AND {kept(agent)})) "
        "ORDER BY played_at DESC LIMIT ?", (VERSION, limit))]
    if not ids:
        return 0
    if not shutil.which("stockfish"):
        raise ValueError("Stockfish is not installed (brew install stockfish).")
    n = max(1, min(int(ccfg(agent.cfg)["coach_engines"]), len(ids)))
    threads = max(1, min(2, (os.cpu_count() or 4) // n))
    todo, lock, done = list(ids), threading.Lock(), [0]

    def worker():
        engine = open_engine(agent.cfg, threads)
        try:
            while True:
                with lock:
                    if not todo:
                        return
                    gid = todo.pop(0)
                t0 = time.time()
                try:
                    k = analyse_game(agent, gid, engine)
                except Exception as e:                       # one broken game must not stop the rest
                    print(f"[chess coach] {gid} failed:", repr(e)[:150])
                    continue
                with lock:
                    done[0] += 1
                    print(f"[chess coach] analysed {gid}: {k} mistakes, {time.time() - t0:.1f}s ({done[0]}/{len(ids)})")
                    if progress:
                        progress(done[0], len(ids))
        finally:
            engine.quit()

    workers = [threading.Thread(target=worker, daemon=True) for _ in range(n)]
    for w in workers:
        w.start()
    for w in workers:
        w.join()
    return done[0]


def sync(agent, progress=None, older=False):
    """Lichess (if a username is set) + the folder -> import, analyse.
    Normal: only games newer than your newest saved one (the first time: the last coach_games).
    older=True: coach_games games older than your oldest saved one. -> dict with what happened."""
    ensure(agent.store)
    out = {"added": 0, "analysed": 0, "note": "", "new_ids": [], "first": False}
    before = {r[0] for r in agent.store.q("SELECT id FROM coach_games")}
    user = username(agent)
    if user:
        newest, oldest = _lichess_span(agent, user)
        c = ccfg(agent.cfg)
        try:
            if older and oldest:
                text = fetch_lichess(agent, user, until_ms=_ms(oldest) - 1000, max_games=c["coach_games"])
                limit = int(c["coach_games"])
            elif newest:
                text = fetch_lichess(agent, user, since_ms=_ms(newest) + 1000, max_games=c["coach_max_new"])
                limit = int(c["coach_max_new"])
            else:
                out["first"] = True
                text = fetch_lichess(agent, user, max_games=c["coach_games"])
                limit = int(c["coach_games"])          # a simul can return all its games at once
            out["added"] += import_pgn(agent, text, source="lichess", limit=limit)["added"]
            agent.store.set("chess:need_token", "")
        except NeedToken:
            agent.store.set("chess:need_token", "1")
            out["note"] = ("Lichess refused to send this player's games. A personal token usually fixes it: create one "
                           "at lichess.org/account/oauth/token (tick nothing: public games need no scopes), put "
                           "LICHESS_TOKEN=... into .env and restart me. Until then: paste a game link or send .pgn files.")
        except Exception as e:
            out["note"] = str(e)[:200]
    out["added"] += scan_folder(agent)
    out["new_ids"] = [r[0] for r in agent.store.q("SELECT id FROM coach_games ORDER BY played_at DESC")
                      if r[0] not in before]
    out["analysed"] = analyse_pending(agent, progress)
    return out


def eta_minutes(n):
    return max(1, round(n * 4 / 60))            # ~10 s per blitz game, 3 engines side by side


# ---------------------------------------------------------------- report: numbers
THEME_TEXT = {"missed_mate": "missed a mate", "allowed_mate": "walked into mate", "time_trouble": "in time trouble",
              "hung_piece": "left a piece hanging", "missed_tactic": "missed a winning capture or check",
              "allowed_tactic": "allowed the opponent a winning capture or check",
              "positional": "misjudged the position (no immediate capture or check)"}


def _score(rows, i_outcome):
    pts = sum({"win": 1, "draw": 0.5}.get(r[i_outcome], 0) for r in rows)
    return round(100 * pts / len(rows)) if rows else None


def _avg(xs):
    xs = [x for x in xs if x is not None]
    return round(sum(xs) / len(xs), 1) if xs else None


def stats(agent):
    """All numbers for the report (no LLM)."""
    ensure(agent.store)
    q = agent.store.q
    cols = ("id", "user_color", "outcome", "opening", "acpl", "played_at", "speed", "termination", "user_rating",
            "opp_rating", "accuracy", "max_wc", "min_wc", "details")
    games = [dict(zip(cols, r)) for r in q(
        f"SELECT {', '.join(cols)} FROM coach_games WHERE analysed >= ? AND {kept(agent)} ORDER BY played_at",
        (VERSION,))]
    if not games:
        return None
    for g in games:
        g["details"] = json.loads(g["details"] or "{}")
    n = len(games)
    ids = tuple(g["id"] for g in games)
    marks = ",".join("?" * len(ids))
    big = "kind IN ('mistake','blunder')"
    kinds = dict(q(f"SELECT kind, count(*) FROM coach_mistakes WHERE game_id IN ({marks}) GROUP BY kind", ids))
    themes = dict(q(f"SELECT theme, count(*) FROM coach_mistakes WHERE {big} AND game_id IN ({marks}) "
                    "GROUP BY theme ORDER BY 2 DESC", ids))
    rec = {k: sum(1 for g in games if g["outcome"] == k) for k in ("win", "draw", "loss")}
    accs = [g["accuracy"] for g in games]

    by_speed = {}
    for sp in sorted({g["speed"] or "unknown" for g in games}):
        gs = [g for g in games if (g["speed"] or "unknown") == sp]
        rated = [g["user_rating"] for g in gs if g["user_rating"]]
        by_speed[sp] = {"games": len(gs), "score_pct": _score([(g["outcome"],) for g in gs], 0),
                        "accuracy": _avg(g["accuracy"] for g in gs),
                        "rating_first": rated[0] if rated else None, "rating_last": rated[-1] if rated else None}
    by_color = {c: {"games": len(gs), "score_pct": _score([(g["outcome"],) for g in gs], 0),
                    "accuracy": _avg(g["accuracy"] for g in gs)}
                for c in ("white", "black") for gs in [[g for g in games if g["user_color"] == c]] if gs}

    phase = {}
    for p in ("opening", "middlegame", "endgame"):
        moves = sum(g["details"].get("phases", {}).get(p, {}).get("moves", 0) for g in games)
        if moves:
            tot = lambda k: sum(g["details"].get("phases", {}).get(p, {}).get(k, 0) for g in games)  # noqa: E731
            phase[p] = {"moves": moves, "avg_loss_cp": round(tot("loss") / moves, 1),
                        "accuracy": round(tot("acc") / moves, 1), "errors": tot("errors"),
                        "errors_per_100_moves": round(100 * tot("errors") / moves, 1)}

    lost = [g for g in games if g["outcome"] == "loss"]
    clock20 = [g["details"].get("clock_pct", {}).get("20") for g in games]
    clock30 = [g["details"].get("clock_pct", {}).get("30") for g in games]
    time_errors = themes.get("time_trouble", 0)
    total_big = sum(v for k, v in kinds.items() if k in ("mistake", "blunder")) or 0
    time_mgmt = {"lost_on_time": sum(1 for g in lost if "time" in (g["termination"] or "").lower()),
                 "losses": len(lost), "errors_in_time_trouble": time_errors,
                 "errors_in_time_trouble_pct": round(100 * time_errors / total_big) if total_big else 0,
                 "clock_left_at_move_20_pct": _avg(clock20), "clock_left_at_move_30_pct": _avg(clock30)}
    tempo = {}
    all_moves = sum(g["details"].get("tempo", {}).get(b, {}).get("moves", 0) for g in games for b in
                    ("fast", "normal", "slow")) or 0
    for b in ("fast", "normal", "slow"):
        mv = sum(g["details"].get("tempo", {}).get(b, {}).get("moves", 0) for g in games)
        er = sum(g["details"].get("tempo", {}).get(b, {}).get("errors", 0) for g in games)
        if mv:
            tempo[b] = {"moves": mv, "share_pct": round(100 * mv / all_moves), "errors": er,
                        "errors_per_100_moves": round(100 * er / mv, 1)}

    winning = [g for g in games if (g["max_wc"] or 0) >= WINNING]
    losing = [g for g in games if (g["min_wc"] or 0) <= -WINNING]
    conversion = {"had_winning_position": len(winning),
                  "won_from_winning": sum(1 for g in winning if g["outcome"] == "win"),
                  "thrown_away": sum(1 for g in winning if g["outcome"] != "win"),
                  "had_losing_position": len(losing),
                  "saved_from_losing": sum(1 for g in losing if g["outcome"] != "loss")}

    opp = {}
    for g in games:
        if g["user_rating"] and g["opp_rating"]:
            d = g["opp_rating"] - g["user_rating"]
            key = "stronger (+50 or more)" if d >= 50 else "weaker (-50 or more)" if d <= -50 else "similar"
            opp.setdefault(key, []).append((g["outcome"],))
    vs = {k: {"games": len(v), "score_pct": _score(v, 0)} for k, v in opp.items()}

    openings = {}
    for g in games:
        fam = (g["opening"] or "Unknown").split(":")[0].strip()
        openings.setdefault((g["user_color"], fam), []).append(g)
    op_list = [{"color": c, "opening": f, "games": len(gs), "score_pct": _score([(g["outcome"],) for g in gs], 0),
                "accuracy": _avg(g["accuracy"] for g in gs),
                "opening_loss_cp": _avg(g["details"].get("phases", {}).get("opening", {}).get("loss", 0) /
                                        max(1, g["details"].get("phases", {}).get("opening", {}).get("moves", 0))
                                        for g in gs)}
               for (c, f), gs in openings.items() if len(gs) >= 2]
    op_list.sort(key=lambda o: (o["score_pct"], -o["games"]))
    first = q(f"SELECT avg(m) FROM (SELECT min(move_no) m FROM coach_mistakes WHERE {big} AND game_id IN ({marks}) "
              "GROUP BY game_id)", ids)
    pz = q(f"SELECT count(*), sum(attempts > 0), sum(solved), sum(due <= ?) FROM coach_mistakes WHERE puzzle=1 "
           f"AND game_id IN ({marks})", (str(dt.date.today()),) + ids)[0]
    recent, older = accs[-10:], accs[:-10]
    queue = puzzle_queue(agent)
    return {
        "player": username(agent), "games_analysed": n, "record": rec,
        "score_pct": _score([(g["outcome"],) for g in games], 0),
        "period": [games[0]["played_at"][:10], games[-1]["played_at"][:10]],
        "accuracy": _avg(accs), "accuracy_last_10": _avg(recent), "accuracy_before_that": _avg(older),
        "avg_centipawn_loss": _avg(g["acpl"] for g in games),
        "per_game": {k: round(kinds.get(k, 0) / n, 2) for k in ("blunder", "mistake", "inaccuracy")},
        "by_speed": by_speed, "by_color": by_color, "by_phase": phase,
        "move_speed_from_move_11": tempo,
        "mistakes_and_blunders_by_theme": themes, "time": time_mgmt, "conversion": conversion,
        "vs_opponents": vs,
        "first_serious_mistake_avg_move": round(first[0][0], 1) if first and first[0][0] else None,
        "openings": sorted(op_list, key=lambda o: -o["games"])[:6],
        "worst_openings": op_list[:3], "best_openings": [o for o in reversed(op_list) if (o["score_pct"] or 0) >= 55][:2],
        "puzzles": {"total": pz[0] or 0, "tried": pz[1] or 0, "solved": pz[2] or 0,
                    "due_now": len(queue[0]) + len(queue[1]), "new_waiting": queue[2]},
    }


def examples(agent, per_theme=2, themes=3):
    """Your costliest real mistakes for the most frequent themes (newest games first)."""
    top = [t for t, _ in agent.store.q(
        "SELECT theme, count(*) FROM coach_mistakes m JOIN coach_games g ON g.id=m.game_id WHERE g.analysed >= ? "
        f"AND {kept(agent, 'g')} AND m.kind IN ('mistake','blunder') GROUP BY theme ORDER BY 2 DESC LIMIT ?", (VERSION, themes))]
    out = []
    for t in top:
        for r in agent.store.q(
                "SELECT m.move_no, m.played, m.best, m.line, m.cp_before, m.cp_after, m.kind, m.phase, m.clock, m.ply, "
                "g.id, g.white, g.black, g.user_color, g.played_at, g.speed, g.opening, g.source, m.fen, m.spent "
                "FROM coach_mistakes m JOIN coach_games g ON g.id=m.game_id WHERE m.theme=? AND g.analysed >= ? AND "
                f"{kept(agent, 'g')} AND m.kind IN ('mistake','blunder') ORDER BY g.played_at DESC, m.wc_drop DESC LIMIT ?",
                (t, VERSION, per_theme)):
            keys = ("move_no", "played", "best", "line", "cp_before", "cp_after", "kind", "phase", "clock", "ply",
                    "game_id", "white", "black", "color", "played_at", "speed", "opening", "source", "fen", "spent")
            e = dict(zip(keys, r))
            e["theme"] = t
            e["opponent"] = e["black"] if e["color"] == "white" else e["white"]
            out.append(e)
    return out


# ---------------------------------------------------------------- report: words
def _pawns(cp):
    if abs(cp) >= MATE - 100:
        return "mate" if cp > 0 else "-mate"
    return f"{cp / 100:+.1f}"


def rule_notes(s):
    """Plain-code coaching notes, used when no LLM answers."""
    strengths, weak, plan, checklist = [], [], [], []
    ph = s["by_phase"]
    if ph:
        best_p = max(ph.items(), key=lambda kv: kv[1]["accuracy"])
        worst_p = min(ph.items(), key=lambda kv: kv[1]["accuracy"])
        strengths.append(f"Your {best_p[0]} is your strongest phase ({best_p[1]['accuracy']}% accuracy).")
        if worst_p[0] != best_p[0]:
            weak.append(f"The {worst_p[0]} costs you most: {worst_p[1]['accuracy']}% accuracy, "
                        f"{worst_p[1]['errors_per_100_moves']} mistakes per 100 moves.")
            plan.append({"opening": "Opening: write down the line where you left theory in your last 5 losses and "
                                    "fix each with lichess.org/opening (20 min/day).",
                         "middlegame": "Middlegame: one slow classical-style game a day (15+10), naming the plan "
                                       "before move 15.",
                         "endgame": "Endgame: lichess.org/practice rook and pawn endings, 20 min/day."}[worst_p[0]])
    themes = s["mistakes_and_blunders_by_theme"]
    if themes:
        top, cnt = next(iter(themes.items()))
        weak.append(f"Most frequent error: {THEME_TEXT.get(top, top)} ({cnt} times).")
        plan.append({"hung_piece": "Tactics: 15 min/day on lichess.org/training, theme 'hanging piece'.",
                     "missed_tactic": "Tactics: 15 min/day on lichess.org/training, themes fork, pin, discovered attack.",
                     "missed_mate": "Mates: lichess.org/training/mateIn2 and mateIn3, 10 min/day.",
                     "allowed_mate": "Defence: lichess.org/training/defensiveMove, 10 min/day.",
                     "allowed_tactic": "Blunder check: before each move list the opponent's checks and captures "
                                       "(lichess.org/training/defensiveMove, 10 min/day).",
                     "time_trouble": "Clock: play 5+3 instead of 3+0 this week; never below 30% at move 20.",
                     "positional": "Plans: review one lost game a day with the engine; find the move where the "
                                   "evaluation started to slide."}.get(top, "Review one lost game a day."))
    t = s["time"]
    if t["errors_in_time_trouble_pct"] >= 25 or (t["losses"] and t["lost_on_time"] / t["losses"] >= 0.25):
        weak.append(f"Time: {t['errors_in_time_trouble_pct']}% of your errors come in time trouble, "
                    f"{t['lost_on_time']} of {t['losses']} losses on time.")
        checklist.append("Keep 40% of your clock at move 20.")
    c = s["conversion"]
    if c["had_winning_position"] and c["thrown_away"]:
        weak.append(f"Conversion: {c['thrown_away']} of {c['had_winning_position']} winning positions not won.")
        checklist.append("When winning: trade pieces, not pawns; check the opponent's checks every move.")
    elif c["had_winning_position"]:
        strengths.append(f"You convert: {c['won_from_winning']} of {c['had_winning_position']} winning positions won.")
    if s["worst_openings"]:
        o = s["worst_openings"][0]
        weak.append(f"{o['opening']} (you {o['color']}): {o['score_pct']}% in {o['games']} games.")
    checklist.append("Before each move: what did the opponent's last move attack?")
    plan.append("Every day: your own positions here, /puzzle.")
    return {"strengths": strengths[:2], "weaknesses": weak[:3], "plan": plan[:5], "checklist": checklist[:3]}


def coach_notes(agent, s, ex):
    """-> dict strengths / weaknesses / plan / checklist. The LLM words the numbers; rule_notes when it can't.
    Kept until the games change (same games -> same notes, no LLM call)."""
    key = f"{s['games_analysed']}:{s['period'][1]}:{s['accuracy']}"
    try:
        cached = json.loads(agent.store.get("chess:notes") or "{}")
        if cached.get("key") == key and cached.get("notes"):
            return cached["notes"]
    except ValueError:
        pass
    notes = _coach_notes(agent, s, ex)
    if notes.get("llm"):
        agent.store.set("chess:notes", json.dumps({"key": key, "notes": notes}, ensure_ascii=False))
    return notes


def _coach_notes(agent, s, ex):
    try:
        from linda.channels.telegram.common import llm_text
        rating = max((v["rating_last"] or 0 for v in s["by_speed"].values()), default=0)
        system = (
            "You are a strong, honest chess coach writing to your student. Their rating is about "
            f"{rating or 'unknown'}: pitch the advice at that level (no beginner tips for a strong player). "
            "Use ONLY the statistics and example positions given; quote numbers and refer to examples by opponent "
            "and move number. Facts: evaluations are in pawns from the player's side; +3 or more is winning, "
            "below +1 is roughly equal, so never call +0.8 winning. Opening names are the line played in the game: "
            "'Caro-Kann Defense' with color white means the OPPONENT chose it and the player met it as White, so "
            "advise how to play against it, not to stop playing it. Real lichess.org/training themes: fork, pin, "
            "skewer, discoveredAttack, hangingPiece, trappedPiece, defensiveMove, quietMove, mateIn2, endgame, "
            "rookEndgame, advancedPawn, kingsideAttack, attackingF2F7, sacrifice, zugzwang; link them as "
            "lichess.org/training/<theme>. Plain strings only, no numbering. Reply as JSON with these keys:\n"
            "  strengths: 2 short items, each with its number;\n"
            "  weaknesses: 3 items, each 2 sentences: what goes wrong (with the number or an example) and why it "
            "costs points;\n"
            "  plan: 4-5 concrete items for the next 7 days, each with how long or how often (free resources: "
            "lichess.org/training themes, /practice, /opening, /study; their own puzzles: /puzzle);\n"
            "  checklist: 3 short things to check during their next games.")
        # internal theme keys would leak into the advice (".../training/missed_tactic"): send plain words
        words = lambda t: THEME_TEXT.get(t, t)  # noqa: E731
        brief = [{k: e[k] for k in ("opponent", "move_no", "played", "best", "phase", "speed", "clock")}
                 | {"why": words(e["theme"]), "eval_pawns": f"{_pawns(e['cp_before'])} -> {_pawns(e['cp_after'])}"}
                 for e in ex]
        st = dict(s, mistakes_and_blunders_by_theme={words(k): v for k, v in s["mistakes_and_blunders_by_theme"].items()})
        txt = llm_text(agent, system, json.dumps({"stats": st, "examples": brief}, ensure_ascii=False, default=str))
        m = re.search(r"\{.*\}", txt or "", re.S)
        if m:
            d = json.loads(m.group(0))
            if d.get("weaknesses") and d.get("plan"):
                return {**{k: [_note(x) for x in (d.get(k) or []) if _note(x)][:5]
                           for k in ("strengths", "weaknesses", "plan", "checklist")}, "llm": True}
    except Exception as e:
        print("[chess coach] llm notes failed:", repr(e)[:120])
    return rule_notes(s)


TRAINING = {"fork", "pin", "skewer", "discoveredAttack", "hangingPiece", "trappedPiece", "defensiveMove", "quietMove",
            "mateIn1", "mateIn2", "mateIn3", "endgame", "rookEndgame", "pawnEndgame", "advancedPawn", "kingsideAttack",
            "attackingF2F7", "sacrifice", "zugzwang", "middlegame", "opening", "deflection", "attraction",
            "clearance", "interference", "intermezzo", "xRayAttack", "doubleCheck", "backRankMate", "promotion"}


def _note(x):
    """One LLM note -> plain text: dicts like {"item": .., "frequency": ..} joined, leading "1." removed,
    made-up lichess.org/training/<theme> links replaced by the plain training page."""
    if isinstance(x, dict):
        x = " · ".join(str(v) for v in x.values() if v)
    x = re.sub(r"^\s*(\d+[.)]|[-•*])\s*", "", str(x)).strip()
    return re.sub(r"lichess\.org/training/([^\s,;)]+)",
                  lambda m: m.group(0) if m.group(1).rstrip(".") in TRAINING else "lichess.org/training", x)


def _example_line(e):
    from linda.channels.telegram.telegram import esc
    link = (f"https://lichess.org/{e['game_id']}#{e['ply']}" if not e["game_id"].startswith("pgn-")
            else "https://lichess.org/analysis/standard/" + e["fen"].replace(" ", "_"))
    when = e["played_at"][5:10].replace("-", ".") if e["played_at"] else ""
    clock = f" · {e['clock'] // 60}:{e['clock'] % 60:02d} left" if e["clock"] is not None else ""
    if e.get("spent") is not None:
        clock += f", took {e['spent']:.0f} s"
    return (f"{'🔴' if e['kind'] == 'blunder' else '🟠'} vs {esc(e['opponent'])} ({e['speed'] or '?'}, {when}), "
            f"move {e['move_no']}: <b>{esc(e['played'])}</b>, better <b>{esc(e['best'])}</b> "
            f"({_pawns(e['cp_before'])} → {_pawns(e['cp_after'])}{clock}) <a href=\"{link}\">see</a>")


def tempo_verdict(t):
    """One plain sentence: are the quick moves or the long thinks where it goes wrong?"""
    rates = {b: v["errors_per_100_moves"] for b, v in t.items() if v["moves"] >= 30}
    if len(rates) < 2:
        return "Not enough timed moves yet to compare."
    worst, best = max(rates, key=rates.get), min(rates, key=rates.get)
    if rates[worst] < 1.3 * max(rates[best], 0.1):
        return "About the same error rate at every speed: how fast you move is not the problem."
    # hard positions take longer, so slower moves are always a bit riskier: the verdict only says where to look
    return {"fast": "Your quick moves go wrong most often, even though they are usually the easy ones: "
                    "take 5 seconds for a blunder check in sharp positions.",
            "normal": "Errors cluster in the moves you think about for a few seconds, not the instant ones: "
                      "the problem is what you calculate, not speed. Finish the line before you move.",
            "slow": "Your long thinks go wrong most often: decide earlier, trust the first good candidate "
                    "and save the clock."}[worst]


def report_cards(agent):
    """-> [(title, sections, footer, intro)]: numbers, typical mistakes with examples, coach's notes. [] if empty."""
    from linda.channels.telegram.telegram import esc
    s = stats(agent)
    if not s:
        return []
    r = s["record"]
    trend = ""
    if s["accuracy_before_that"] is not None and s["accuracy_last_10"] is not None:
        diff = s["accuracy_last_10"] - s["accuracy_before_that"]
        trend = f" · last 10 games: {s['accuracy_last_10']}% ({'↑' if diff > 0 else '↓'}{abs(diff):.1f})"
    overview = [f"{s['games_analysed']} games ({s['period'][0]} – {s['period'][1]}) · "
                f"{r['win']}W {r['draw']}D {r['loss']}L · score {s['score_pct']}%",
                f"Accuracy <b>{s['accuracy']}%</b> (Lichess formula){trend}",
                f"Average centipawn loss {s['avg_centipawn_loss']} · per game: {s['per_game']['blunder']} blunders, "
                f"{s['per_game']['mistake']} mistakes, {s['per_game']['inaccuracy']} inaccuracies"]
    if s["first_serious_mistake_avg_move"]:
        overview.append(f"First serious mistake: around move {s['first_serious_mistake_avg_move']}")
    for sp, v in s["by_speed"].items():
        rating = (f" · rating {v['rating_first']} → {v['rating_last']}"
                  if v["rating_first"] and v["rating_last"] else "")
        overview.append(f"{sp}: {v['games']} games, score {v['score_pct']}%, accuracy {v['accuracy']}%{rating}")
    for c, v in s["by_color"].items():
        overview.append(f"as {c}: {v['games']} games, score {v['score_pct']}%, accuracy {v['accuracy']}%")
    for k, v in s["vs_opponents"].items():
        overview.append(f"vs {k} opponents: {v['score_pct']}% ({v['games']} games)")

    phases = [f"{p}: accuracy {v['accuracy']}% · avg loss {v['avg_loss_cp']} cp · "
              f"{v['errors_per_100_moves']} mistakes per 100 moves" for p, v in s["by_phase"].items()]
    themes = [f"{THEME_TEXT.get(k, k)}: {v}" for k, v in s["mistakes_and_blunders_by_theme"].items()]
    t, c = s["time"], s["conversion"]
    clock = [f"clock left at move 20: {t['clock_left_at_move_20_pct']}% · move 30: {t['clock_left_at_move_30_pct']}%"
             if t["clock_left_at_move_20_pct"] is not None else "",
             f"{t['errors_in_time_trouble_pct']}% of your mistakes in time trouble (under 30 s)",
             f"lost on time: {t['lost_on_time']} of {t['losses']} losses"]
    conv = [f"winning positions (about +3 or more): {c['had_winning_position']} → won {c['won_from_winning']}, "
            f"not won {c['thrown_away']}",
            f"losing positions: {c['had_losing_position']} → saved {c['saved_from_losing']}"]
    ops = [f"{esc(o['opening'])} (you {o['color']}): {o['games']} games, score {o['score_pct']}%, "
           f"accuracy {o['accuracy']}%" for o in s["openings"]]
    names = {"fast": f"under {FAST} s", "normal": f"{FAST}–{SLOW} s", "slow": f"{SLOW} s or more"}
    tempo = [f"{names[b]}: {v['share_pct']}% of moves · {v['errors_per_100_moves']} mistakes per 100 moves"
             for b, v in s["move_speed_from_move_11"].items()]
    if tempo:
        tempo.append(tempo_verdict(s["move_speed_from_move_11"]))
    stats_sections = [("📊 Overview", overview), ("🧩 By phase", phases), ("⚠️ Why mistakes happen", themes),
                      ("⏱ Clock", [x for x in clock if x]), ("⚡ Fast vs slow moves (from move 11)", tempo),
                      ("🏁 Converting and saving", conv)]
    if ops:
        stats_sections.append(("📖 Openings (2+ games)", ops))
    cards = [(f"Chess report · {s['player'] or 'you'}", stats_sections, "", "")]

    ex = examples(agent)
    if ex:
        by_theme = {}
        for e in ex:
            by_theme.setdefault(e["theme"], []).append(_example_line(e))
        cards.append(("Your typical mistakes", [(f"{THEME_TEXT.get(k, k).capitalize()}", v)
                                                for k, v in by_theme.items()],
                      "Train exactly these positions: /puzzle", ""))

    notes = coach_notes(agent, s, ex)
    pz = s["puzzles"]
    sections = [(h, [f"{i}. {esc(x)}" if numbered else f"• {esc(x)}" for i, x in enumerate(notes.get(k) or [], 1)])
                for h, k, numbered in (("💪 Strengths", "strengths", False), ("🎯 Weaknesses", "weaknesses", False),
                                       ("🗓 Next 7 days", "plan", True), ("✅ In your next games", "checklist", False))
                if notes.get(k)]
    cards.append(("Coach's notes", sections,
                  f"Puzzles: {pz['due_now']} for today ({pz['new_waiting']} new waiting, "
                  f"{ccfg(agent.cfg)['coach_new_per_day']} a day) · /puzzle", ""))
    return cards


def send_report(agent, tg, intro=""):
    cards = report_cards(agent)
    for i, (title, sections, footer, _) in enumerate(cards):
        tg.send_styled(title, sections, icon="♟" if i == 0 else "🔍" if i == 1 and len(cards) == 3 else "🧠",
                       footer=footer, intro=intro if i == 0 else "")
    return bool(cards)


# ---------------------------------------------------------------- weekly progress
def _week(agent, start, end):
    """Numbers for games played in [start, end) (dates) and puzzles tried then."""
    rows = agent.store.q(
        f"SELECT outcome, accuracy, speed, user_rating, id FROM coach_games WHERE analysed >= ? AND {kept(agent)} "
        "AND played_at >= ? AND played_at < ? ORDER BY played_at", (VERSION, str(start), str(end)))
    ids = tuple(r[4] for r in rows)
    bl = (agent.store.q(f"SELECT count(*) FROM coach_mistakes WHERE kind='blunder' AND game_id IN "
                        f"({','.join('?' * len(ids))})", ids)[0][0] if ids else 0)
    pz = agent.store.q("SELECT count(*), sum(right) FROM coach_attempts WHERE day >= ? AND day < ?",
                       (str(start), str(end)))[0]
    rating = {}
    for _, _, sp, r, _ in rows:
        if r:
            rating.setdefault(sp, [r, r])[1] = r
    return {"games": len(rows), "score_pct": _score([(r[0],) for r in rows], 0),
            "accuracy": _avg(r[1] for r in rows), "blunders_per_game": round(bl / len(rows), 2) if rows else None,
            "rating": rating, "puzzles_tried": pz[0] or 0, "puzzles_right": pz[1] or 0}


def weekly_card(agent, today=None):
    """-> (title, sections, footer) comparing the last 7 days with the 7 before, or None if nothing happened."""
    today = today or dt.date.today()
    end = today + dt.timedelta(days=1)
    this, last = _week(agent, end - dt.timedelta(days=7), end), _week(agent, end - dt.timedelta(days=14),
                                                                        end - dt.timedelta(days=7))
    if not this["games"] and not this["puzzles_tried"]:
        return None

    def cmp(a, b, unit="", lower_better=False):
        if a is None:
            return "–"
        if b is None:
            return f"{a}{unit}"
        d = round(a - b, 1)
        good = (d < 0) if lower_better else (d > 0)
        return f"{a}{unit} ({'↑' if d > 0 else '↓' if d < 0 else '='}{abs(d)}{' 👍' if good and d else ''})"
    lines = [f"Games: {this['games']} (last week {last['games']})",
             f"Score: {cmp(this['score_pct'], last['score_pct'], '%')}",
             f"Accuracy: {cmp(this['accuracy'], last['accuracy'], '%')}",
             f"Blunders per game: {cmp(this['blunders_per_game'], last['blunders_per_game'], '', True)}"]
    for sp, (a, b) in this["rating"].items():
        lines.append(f"{sp} rating: {a} → {b} ({'+' if b >= a else ''}{b - a})")
    pz = [f"Tried {this['puzzles_tried']}, right {this['puzzles_right']}"
          + (f" ({round(100 * this['puzzles_right'] / this['puzzles_tried'])}%)" if this["puzzles_tried"] else "")
          + f" · last week {last['puzzles_tried']}"]
    return "Your chess week", [("📈 This week vs last", lines), ("🧩 Puzzles", pz)], "Full report: /chess"


def send_weekly(agent, tg, quiet=False):
    card_ = weekly_card(agent)
    if card_:
        tg.send_styled(card_[0], card_[1], icon="📈", footer=card_[2])
    elif not quiet:
        tg.send_styled("Your chess week", icon="📈", intro="No games or puzzles in the last 7 days.")
    return bool(card_)


# ---------------------------------------------------------------- questions about your games
OPENING_FILLER = {"defense", "defence", "opening", "game", "attack", "variation", "system", "gambit"}
THEME_WORDS = [(r"hang|hung|undefended", "hung_piece"), (r"time trouble|time pressure|flag|clock", "time_trouble"),
               (r"walked into mate|got mated|allowed mate", "allowed_mate"), (r"missed (a )?mate", "missed_mate"),
               (r"allowed|let (him|her|them|the opponent)", "allowed_tactic"),
               (r"missed (a |the )?tactic|missed (a )?(winning )?(capture|check)", "missed_tactic"),
               (r"positional|misjudg", "positional")]


def _norm(t):
    return re.sub(r"[^a-z0-9 ]+", " ", (t or "").lower().replace("-", " ").replace("'", "")).strip()


def _families(agent):
    """Opening families in your games -> their short name to look for in a question ('caro kann', 'sicilian')."""
    out = {}
    for (op,) in agent.store.q("SELECT DISTINCT opening FROM coach_games WHERE opening != ''"):
        fam = op.split(":")[0].strip()
        core = " ".join(w for w in _norm(fam).split() if w not in OPENING_FILLER)
        if core:
            out[fam] = core
    return out


def parse_query(agent, text):
    """Plain words -> filters for search(). Only what is clearly said; {} when it isn't about your games."""
    t = " " + _norm(text) + " "
    f = {}
    if re.search(r" (loss|losses|lost|lose|defeats?) ", t):
        f["outcome"] = "loss"
    elif re.search(r" (wins?|won|victor(y|ies)) ", t):
        f["outcome"] = "win"
    elif re.search(r" (draws?|drawn) ", t):
        f["outcome"] = "draw"
    m = re.search(r" (?:as|with) (white|black) ", t)
    if m:
        f["color"] = m.group(1)
    for fam, core in sorted(_families(agent).items(), key=lambda kv: -len(kv[1])):
        hit = next((c for c in (core, re.sub(r"s\b", "", core)) if f" {c} " in t), None)
        if hit:
            f["opening"] = fam
            t = t.replace(f" {hit} ", " ").replace(" opening ", " ")   # its name must not read as the phase
            break
    mistakes = re.search(r" (mistakes?|blunders?|errors?|inaccurac(y|ies)|bad moves?|worst moves?) ", t)
    for ph in ("opening", "middlegame", "endgame"):
        if f" {ph}" in t and (mistakes or ph != "opening"):
            f["phase"] = ph
    for rx, theme in THEME_WORDS:
        if re.search(rx, t):
            f["theme"] = theme
            break
    m = re.search(r" (?:vs|versus|against) ([a-z0-9_]+) ", " " + (text or "").lower() + " ")
    if m:
        f["opponent"] = m.group(1)
    if re.search(r" (this|last|past) week ", t):
        f["days"] = 7
    elif re.search(r" (this|last|past) month ", t):
        f["days"] = 30
    elif re.search(r" today ", t):
        f["days"] = 1
    m = re.search(r" last (\d+) days ", t)
    if m:
        f["days"] = int(m.group(1))
    m = re.search(r" (?:last|latest|recent) (\d+) games ", t)
    if m:
        f["limit"] = int(m.group(1))
    if mistakes or "phase" in f or "theme" in f:
        f["what"] = "mistakes"
        if re.search(r" (worst|biggest|costliest) ", t):
            f["sort"] = "worst"
    return f


def search(agent, f):
    """Filters -> {"what": games|mistakes, "rows": [...], "filters": f}. Only the coach's speeds."""
    ensure(agent.store)
    where, args = [f"g.analysed >= {VERSION}", kept(agent, "g")], []
    if f.get("outcome"):
        where.append("g.outcome = ?"); args.append(f["outcome"])
    if f.get("color"):
        where.append("g.user_color = ?"); args.append(f["color"])
    if f.get("opening"):
        where.append("(lower(g.opening) LIKE ? OR lower(g.eco) = ?)")
        args += [f"%{str(f['opening']).lower()}%", str(f["opening"]).lower()]
    if f.get("speed"):
        where.append("g.speed = ?"); args.append(f["speed"])
    if f.get("opponent"):
        where.append("(CASE g.user_color WHEN 'white' THEN lower(g.black) ELSE lower(g.white) END) LIKE ?")
        args.append(f"%{str(f['opponent']).lower()}%")
    if _int(f.get("days")):
        where.append("g.played_at >= ?")
        args.append(str(dt.date.today() - dt.timedelta(days=_int(f["days"]) - 1)))
    limit = max(1, min(25, _int(f.get("limit")) or 10))
    if f.get("what") == "mistakes" or f.get("phase") or f.get("theme"):
        where.append("m.kind IN ('mistake','blunder')")
        if f.get("phase"):
            where.append("m.phase = ?"); args.append(f["phase"])
        if f.get("theme"):
            where.append("m.theme = ?"); args.append(f["theme"])
        order = "m.wc_drop DESC" if f.get("sort") == "worst" else "g.played_at DESC, m.ply"
        rows = agent.store.q(
            "SELECT m.move_no, m.played, m.best, m.line, m.cp_before, m.cp_after, m.kind, m.phase, m.clock, m.ply, "
            "g.id, g.white, g.black, g.user_color, g.played_at, g.speed, g.opening, g.source, m.fen, m.spent, m.theme "
            f"FROM coach_mistakes m JOIN coach_games g ON g.id=m.game_id WHERE {' AND '.join(where)} "
            f"ORDER BY {order} LIMIT ?", tuple(args) + (limit,))
        keys = ("move_no", "played", "best", "line", "cp_before", "cp_after", "kind", "phase", "clock", "ply",
                "game_id", "white", "black", "color", "played_at", "speed", "opening", "source", "fen", "spent", "theme")
        out = []
        for r in rows:
            e = dict(zip(keys, r))
            e["opponent"] = e["black"] if e["color"] == "white" else e["white"]
            out.append(e)
        return {"what": "mistakes", "rows": out, "filters": f}
    rows = agent.store.q(f"SELECT g.id FROM coach_games g WHERE {' AND '.join(where)} ORDER BY g.played_at DESC "
                         "LIMIT ?", tuple(args) + (limit,))
    total = agent.store.q(f"SELECT count(*), sum(g.outcome='win'), sum(g.outcome='draw'), avg(g.accuracy) "
                          f"FROM coach_games g WHERE {' AND '.join(where)}", tuple(args))[0]
    return {"what": "games", "rows": [r[0] for r in rows], "filters": f,
            "total": {"games": total[0] or 0, "wins": total[1] or 0, "draws": total[2] or 0,
                      "accuracy": round(total[3], 1) if total[3] else None}}


def _describe(f):
    bits = [f.get("outcome") and {"loss": "losses", "win": "wins", "draw": "draws"}[f["outcome"]],
            f.get("opening") and f"in the {f['opening']}", f.get("color") and f"as {f['color']}",
            f.get("phase") and f"in the {f['phase']}", f.get("theme") and THEME_TEXT.get(f["theme"]),
            f.get("opponent") and f"vs {f['opponent']}", f.get("days") and f"last {f['days']} days"]
    return ", ".join(b for b in bits if b) or "all games"


def _fit(lines, budget=3300):
    """Keep lines while they fit in one Telegram message (links make each one long); say how many were left out."""
    out, used = [], 0
    for i, l in enumerate(lines):
        if used + len(l) > budget:
            return out + [f"…and {len(lines) - i} more"]
        out.append(l)
        used += len(l) + 1
    return out


def search_card(agent, f):
    r = search(agent, f)
    what = _describe(f)
    if not r["rows"]:
        return "Your games", [("Found nothing", [f"No {'mistakes' if r['what'] == 'mistakes' else 'games'}: "
                                                 f"{esc_text(what)}."])], ""
    if r["what"] == "mistakes":
        lines = [_example_line(e) + f" · {THEME_TEXT.get(e['theme'], e['theme'])}" for e in r["rows"]]
        return "Your mistakes", [(what[:1].upper() + what[1:], _fit(lines))], "Train them: /puzzle"
    t = r["total"]
    head = (f"{t['games']} games · {t['wins']}W {t['draws']}D {t['games'] - t['wins'] - t['draws']}L · "
            f"accuracy {t['accuracy']}%")
    lines = _fit([game_lines(agent, g) for g in r["rows"]])
    more = f"Showing the latest {len(r['rows'])}." if t["games"] > len(r["rows"]) else ""
    return "Your games", [(f"{what[:1].upper() + what[1:]} · {head}", lines)], more


QUESTION = re.compile(r"\b(show|list|find|which|what|my|where)\b", re.I)


def looks_like_question(agent, text):
    """A question about your own games: question words + something clearly chess (never 'show my losses' alone,
    which could be money)."""
    if len(text) > 200 or not QUESTION.search(text):
        return False
    t = " " + _norm(text) + " "
    chessy = re.search(r" (chess|blunders?|endgames?|middlegames?|lichess|puzzles?) ", t) or any(
        f" {c} " in t for core in _families(agent).values() for c in (core, re.sub(r"s\b", "", core)))
    gamey = re.search(r" (games?|loss(es)?|lost|wins?|won|draws?|mistakes?|blunders?|errors?) ", t)
    return bool(chessy and gamey)


# ---------------------------------------------------------------- puzzles
def _shown_new(agent):
    """Ids of new puzzles introduced today."""
    try:
        return json.loads(agent.store.get(f"chess:new:{dt.date.today()}") or "[]")
    except ValueError:
        return []


def puzzle_queue(agent):
    """-> (repeats due, new ones allowed today, new ones waiting in all). Repeats always come; new ones at most
    coach_new_per_day a day, the costliest mistakes first. A puzzle you once solved never comes back:
    only the ones you missed (or gave up on) are repeated."""
    ensure(agent.store)
    today, k = str(dt.date.today()), kept(agent, "g")
    base = (f"SELECT m.id FROM coach_mistakes m JOIN coach_games g ON g.id=m.game_id "
            f"WHERE m.puzzle=1 AND m.solved=0 AND m.due <= ? AND {k}")
    repeats = [r[0] for r in agent.store.q(base + " AND m.attempts > 0 ORDER BY m.due, m.wc_drop DESC", (today,))]
    fresh = [r[0] for r in agent.store.q(base + " AND m.attempts = 0 ORDER BY m.wc_drop DESC, g.played_at DESC",
                                         (today,))]
    shown = _shown_new(agent)
    room = max(0, int(ccfg(agent.cfg)["coach_new_per_day"]) - len(shown))
    allowed = [i for i in fresh if i in shown] + [i for i in fresh if i not in shown][:room]
    return repeats, allowed, len(fresh)


def next_puzzle(agent):
    repeats, allowed, _ = puzzle_queue(agent)
    return (repeats + allowed or [None])[0]


def _puzzle(agent, pid):
    r = agent.store.q(
        "SELECT m.fen, m.last_move, m.played, m.best, m.best_uci, m.line, m.move_no, m.cp_before, m.cp_after, "
        "m.kind, m.theme, m.ply, g.id, g.white, g.black, g.user_color, g.played_at, g.source, m.interval "
        "FROM coach_mistakes m JOIN coach_games g ON g.id=m.game_id WHERE m.id=?", (pid,))
    if not r:
        return None
    keys = ("fen", "last_move", "played", "best", "best_uci", "line", "move_no", "cp_before", "cp_after", "kind",
            "theme", "ply", "game_id", "white", "black", "color", "played_at", "source", "interval")
    return dict(zip(keys, r[0]))


def board_image(p):
    from urllib.parse import urlencode
    q = {"fen": p["fen"], "color": p["color"]}
    if p["last_move"]:
        q["lastMove"] = p["last_move"]
    return f"{GIF}?{urlencode(q)}"


def board_png(p):
    """Lichess' board GIF -> a local PNG (macOS sips), so Telegram gets a normal photo upload. None on failure."""
    import subprocess, tempfile
    try:
        r = requests.get(board_image(p), headers=UA, timeout=20)
        r.raise_for_status()
        d = pathlib.Path(tempfile.gettempdir())
        gif, png = d / "linda_chess_board.gif", d / "linda_chess_board.png"
        gif.write_bytes(r.content)
        subprocess.run(["sips", "-s", "format", "png", str(gif), "--out", str(png)], capture_output=True, timeout=20,
                       check=True)
        return png if png.exists() and png.stat().st_size else None
    except Exception as e:
        print("[chess coach] board picture:", repr(e)[:120])
        return None


def _game_link(p):
    if p["source"] == "lichess" or not p["game_id"].startswith("pgn-"):
        return f"https://lichess.org/{p['game_id']}#{p['ply']}"
    return "https://lichess.org/analysis/standard/" + p["fen"].replace(" ", "_")


def send_puzzle(agent, tg, quiet=False):
    """Sends the next due puzzle. -> True if one was sent."""
    from linda.channels.telegram.telegram import esc
    repeats, allowed, waiting = puzzle_queue(agent)
    pid = (repeats + allowed or [None])[0]
    if pid is None:
        if not quiet:
            have = agent.store.q("SELECT count(*) FROM coach_mistakes WHERE puzzle=1")[0][0] if _has_tables(agent) else 0
            cap = ccfg(agent.cfg)["coach_new_per_day"]
            more = (f" {waiting} new ones are waiting: {cap} a day, so they stick." if waiting else
                    " Old ones come back as they fall due.")
            tg.send_styled("Chess puzzle", icon="♟", intro=("All done for today 🎉" + more) if have else
                           "No puzzles yet. Import your games first: /chess")
        return False
    if pid in allowed:
        shown = _shown_new(agent)
        if pid not in shown:
            agent.store.set(f"chess:new:{dt.date.today()}", json.dumps(shown + [pid]))
    left = len(repeats) + len(allowed) - 1
    p = _puzzle(agent, pid)
    opp = p["black"] if p["color"] == "white" else p["white"]
    side = "White" if p["color"] == "white" else "Black"
    when = (p["played_at"] or "")[:10]
    caption = (f"♟ <b>Your game vs {esc(opp)}</b>{' · ' + when if when else ''}, move {p['move_no']}\n"
               f"You played <b>{esc(p['played'])}</b> here ({p['kind']}).\n"
               f"<b>{side} to move: find the better move.</b>\n"
               f"Reply with a move (like Nf3), or <i>hint</i> / <i>answer</i>."
               f"\n<i>{'New puzzle' if pid in allowed else 'Repeat'} · {left} more today</i>")
    agent.store.set("chess:puzzle", json.dumps({"id": pid, "ts": time.time(), "tries": 0}))
    agent.store.x("UPDATE coach_mistakes SET last_seen=? WHERE id=?", (dt.datetime.now().isoformat(timespec="seconds"), pid))
    sent = False
    if hasattr(tg, "send_photo"):
        for photo in (board_png(p), board_image(p)):             # local PNG upload first, then Telegram fetches the URL
            if not photo or sent:
                continue
            try:
                sent = tg.send_photo(str(photo), caption)
            except Exception as e:
                print("[chess coach] photo failed:", repr(e)[:120])
    if not sent:
        tg.send_html(caption + f"\n\n<a href=\"{_game_link(p)}\">Open the position</a>")
    return True


def _has_tables(agent):
    return bool(agent.store.q("SELECT 1 FROM sqlite_master WHERE name='coach_mistakes'"))


def pending(agent):
    raw = agent.store.get("chess:puzzle")
    if not raw:
        return None
    try:
        d = json.loads(raw)
    except ValueError:
        return None
    return d if time.time() - d.get("ts", 0) < PUZZLE_WINDOW else None


# a short token ending in a square, like "Cf5", "Zxd4", "f5!": a move attempt ("ok" and "hi" are not)
SQUARE_ISH = re.compile(r"[A-Za-zА-Яа-я]{0,3}x?[a-hA-H][1-8](=?[QRBNqrbn])?[+#!?]{0,2}")
_PIECE_LETTERS = {"Кр": "K", "Ф": "Q", "Л": "R", "С": "B", "C": "B", "К": "N"}   # Russian notation, Latin C = bishop


def piece_letters(text):
    """'Cf5' / 'Сf5' / 'Кр e2' -> 'Bf5' / 'Bf5' / 'K e2'. Only a capital letter right before a square is changed."""
    return re.sub(r"(?<![\w])(Кр|Ф|Л|С|C|К)(?=\s?x?[a-h]?[1-8]?x?[a-hа-х][1-8])",
                  lambda m: _PIECE_LETTERS[m.group(1)], text)


def _parse_move(board, text):
    from linda.skills.chess_game import ChessGame
    g = ChessGame.__new__(ChessGame)
    g.board = board
    try:
        return g.parse(text)
    except Exception:
        return None


def _good_enough(agent, board, move, p):
    """Engine check: an answer that keeps (almost) the same winning chances as the best move also counts."""
    eng = open_engine(agent.cfg)
    if eng is None:
        return False
    try:
        b = board.copy()
        b.push(move)
        if b.is_checkmate():
            return True
        info = eng.analyse(b, _limit(agent.cfg))
        user = chess.WHITE if p["color"] == "white" else chess.BLACK
        cp = info["score"].pov(user).score(mate_score=MATE)
        return win_chance(cp) >= win_chance(p["cp_before"]) - 0.05
    finally:
        eng.quit()


def _schedule(agent, pid, right, interval):
    agent.store.x("INSERT INTO coach_attempts (mistake_id, day, right, ts) VALUES (?,?,?,?)",
                  (pid, str(dt.date.today()), int(bool(right)), dt.datetime.now().isoformat(timespec="seconds")))
    if right:
        nxt = max(1, interval * 2) if interval else 2
        agent.store.x("UPDATE coach_mistakes SET attempts=attempts+1, solved=solved+1, interval=?, due=? WHERE id=?",
                      (nxt, str(dt.date.today() + dt.timedelta(days=nxt)), pid))
    else:
        agent.store.x("UPDATE coach_mistakes SET attempts=attempts+1, interval=1, due=? WHERE id=?",
                      (str(dt.date.today() + dt.timedelta(days=1)), pid))


def _reveal(p, right):
    from linda.channels.telegram.telegram import esc
    head = "✅ Correct!" if right else "The move was"
    lines = [f"{head} <b>{esc(p['best'])}</b>" + (f"  ({esc(p['line'])})" if p["line"] else ""),
             f"In the game {esc(p['played'])} turned {_pawns(p['cp_before'])} into {_pawns(p['cp_after'])}"
             + (f": {THEME_TEXT.get(p['theme'], p['theme'])}." if p["theme"] else "."),
             f"<a href=\"{_game_link(p)}\">See it on Lichess</a>"]
    return "\n".join(lines)


def answer(agent, tg, text):
    """A reply while a puzzle waits. -> True if it was about the puzzle."""
    d = pending(agent)
    if not d:
        return False
    p = _puzzle(agent, d["id"])
    if not p:
        agent.store.set("chess:puzzle", "")
        return False
    t = text.strip()
    board = chess.Board(p["fen"])
    if GIVE_UP.match(t):
        _schedule(agent, d["id"], False, p["interval"])
        agent.store.set("chess:puzzle", "")
        tg.send_html(_reveal(p, False) + "\n\nIt comes back tomorrow. Next one: /puzzle")
        return True
    if HINT.match(t):
        best = chess.Move.from_uci(p["best_uci"])
        piece = board.piece_at(best.from_square)
        name = chess.piece_name(piece.piece_type) if piece else "piece"
        tg.send_html(f"💡 Look at your <b>{name}</b> on {chess.square_name(best.from_square)}.")
        return True
    if len(t) > 30:                            # a sentence, not a move: leave it to the normal routing
        return False
    t = piece_letters(t)                       # "Cf5" / "Сf5" (Russian notation) -> "Bf5"
    moves = []                                 # "Bf5 or castle": two candidates, ask for one (not a try)
    for part in re.split(r"\s*(?:\bor\b|\byoki\b|\bили\b|/|,|;)\s*", t, flags=re.I):
        mv = _parse_move(board, part) if part.strip() else None
        if mv and mv not in moves:
            moves.append(mv)
    if len(moves) > 1:
        names = " or ".join(esc_text(board.san(m)) for m in moves)
        tg.send_html(f"One move, please: {names}? Send just the one you'd play.")
        return True
    move = moves[0] if moves else _parse_move(board, t)
    if move is None:
        if MOVE_LIKE.fullmatch(t.strip(" .!?")) or SQUARE_ISH.fullmatch(t.strip(" .!?")):
            tg.send_html(f"{esc_text(t)} isn't a legal move in this position. Try again, or <i>hint</i> / <i>answer</i>.")
            return True                        # chess notation, but not legal here: never a task or a note
        return False
    right = move.uci() == p["best_uci"] or _good_enough(agent, board, move, p)
    if right:
        _schedule(agent, d["id"], True, p["interval"])
        agent.store.set("chess:puzzle", "")
        extra = "" if move.uci() == p["best_uci"] else f"\n(Your {esc_text(board.san(move))} works too.)"
        tg.send_html(_reveal(p, True) + extra + "\n\nNext one: /puzzle")
        return True
    d["tries"] = d.get("tries", 0) + 1
    if d["tries"] >= 2:
        _schedule(agent, d["id"], False, p["interval"])
        agent.store.set("chess:puzzle", "")
        tg.send_html(f"Not {esc_text(board.san(move))}. " + _reveal(p, False) + "\n\nIt comes back tomorrow. /puzzle")
    else:
        agent.store.set("chess:puzzle", json.dumps(d))
        tg.send_html(f"Not quite: {esc_text(board.san(move))} doesn't hold it. One more try, or <i>hint</i>.")
    return True


def esc_text(s):
    from linda.channels.telegram.telegram import esc
    return esc(s)


# ---------------------------------------------------------------- one game, background sync
def _n(k, word):
    return f"{k} {word}{'' if k == 1 else 's'}"


def game_lines(agent, gid):
    """One line per game: result, accuracy, worst moment."""
    g = agent.store.q("SELECT white, black, user_color, outcome, speed, accuracy, opening FROM coach_games WHERE id=?",
                      (gid,))
    if not g:
        return ""
    white, black, color, outcome, speed, acc, opening = g[0]
    opp = black if color == "white" else white
    worst = agent.store.q("SELECT move_no, played, best, kind FROM coach_mistakes WHERE game_id=? AND kind IN "
                          "('mistake','blunder') ORDER BY wc_drop DESC LIMIT 1", (gid,))
    n_bl = agent.store.q("SELECT count(*) FROM coach_mistakes WHERE game_id=? AND kind='blunder'", (gid,))[0][0]
    icon = {"win": "✅", "draw": "🤝", "loss": "❌"}.get(outcome, "•")
    tail = (f" · worst: move {worst[0][0]} {esc_text(worst[0][1])} (better {esc_text(worst[0][2])})" if worst
            else " · clean game")
    return (f"{icon} vs {esc_text(opp)} ({speed or '?'}, {color}) · accuracy {acc}% · {_n(n_bl, 'blunder')}{tail} "
            f"<a href=\"https://lichess.org/{gid}\">↗</a>" if not gid.startswith("pgn-") else
            f"{icon} vs {esc_text(opp)} ({speed or '?'}, {color}) · accuracy {acc}% · {_n(n_bl, 'blunder')}{tail}")


def game_summary(agent, gid):
    from linda.channels.telegram.telegram import esc
    g = agent.store.q("SELECT white, black, user_color, outcome, opening, acpl, accuracy, speed, details "
                      "FROM coach_games WHERE id=?", (gid,))
    if not g:
        return None
    white, black, color, outcome, opening, acpl, acc, speed, details = g[0]
    opp = black if color == "white" else white
    ph = json.loads(details or "{}").get("phases", {})
    ms = agent.store.q("SELECT move_no, played, best, kind, theme, cp_before, cp_after FROM coach_mistakes "
                       "WHERE game_id=? AND kind IN ('mistake','blunder') ORDER BY ply", (gid,))
    lines = [f"{'🔴' if k == 'blunder' else '🟠'} move {n}: {esc(pl)} → better {esc(b)} "
             f"({_pawns(cb)} → {_pawns(ca)}, {THEME_TEXT.get(th, th)})"
             for n, pl, b, k, th, cb, ca in ms] or ["No mistakes or blunders: well played 👏"]
    phase_lines = [f"{p}: accuracy {round(v['acc'] / v['moves'], 1)}% over {v['moves']} moves"
                   for p, v in ph.items() if v.get("moves")]
    intro = (f"vs {opp} as {color} · {speed or '?'} · {outcome or 'unfinished'} · {opening or ''}\n"
             f"Accuracy {acc}% · average centipawn loss {acpl}")
    return f"Game {gid[:8]}", [("Your mistakes", lines)] + ([("By phase", phase_lines)] if phase_lines else []), intro


def run_in_background(agent, tg, job, done):
    """Analysis takes minutes: run it in a thread and message when finished."""
    if not _sync_lock.acquire(blocking=False):
        tg.send_styled("Chess coach", icon="♟", intro="I'm already analysing games. I'll message you when it's done.")
        return

    def work():
        try:
            done(job())
        except Exception as e:
            print("[chess coach]", repr(e)[:200])
            tg.send_styled("Chess coach", icon="♟", intro=f"That didn't work: {str(e)[:200]}")
        finally:
            _sync_lock.release()
    threading.Thread(target=work, daemon=True).start()


def _sync_done(agent, tg, out, quiet):
    total = agent.store.q(f"SELECT count(*) FROM coach_games WHERE analysed >= ? AND {kept(agent)}",
                          (VERSION,))[0][0]
    intro = (f"Added {out['added']} new game{'s' if out['added'] != 1 else ''} "
             f"(now {total} analysed in total, {', '.join(speeds(agent.cfg))}).")
    if out["note"]:
        intro += "\n" + out["note"]
    if out["new_ids"]:
        lines = [game_lines(agent, g) for g in out["new_ids"][:12]]
        more = len(out["new_ids"]) - 12
        tg.send_styled("New games", [("Your latest games", [x for x in lines if x] +
                                      ([f"…and {more} more"] if more > 0 else []))], icon="♟", intro=intro)
        intro = ""
    if not out["added"] and not out["analysed"] and not quiet and not out["note"] and _has_tables(agent) \
            and stats(agent):
        newest = _lichess_span(agent, username(agent))[0] if username(agent) else None
        tg.send_styled("Chess coach", icon="♟", intro="No new games" + (f" since {newest[:16]} UTC" if newest else "")
                       + ". The full report: /chess · this week: /chess week")
        return
    if out["analysed"] or not quiet:
        if not send_report(agent, tg, intro=intro) and (intro or not quiet):
            tg.send_styled("Chess coach", icon="♟", intro=(intro + " " if intro else "") + _how_to(agent))
    elif out["note"]:
        tg.send_styled("Chess coach", icon="♟", intro=intro)


def start_sync(agent, tg, quiet=False, older=False):
    user = username(agent)
    if not quiet:
        newest, oldest = _lichess_span(agent, user) if user else (None, None)
        if older and oldest:
            what = f"{ccfg(agent.cfg)['coach_games']} games played before {oldest[:10]}"
        elif newest:
            what = f"new games since {newest[:16]} UTC"
        else:
            what = f"your last {ccfg(agent.cfg)['coach_games']} {' and '.join(speeds(agent.cfg))} games"
        tg.send_styled("Chess coach", icon="♟", intro=f"Fetching {what} and analysing them with Stockfish "
                       f"(about 5 s per game). I'll message you when it's done.")
    run_in_background(agent, tg, lambda: sync(agent, older=older), lambda out: _sync_done(agent, tg, out, quiet))


def analyse_link(agent, tg, gid):
    def job():
        r = import_pgn(agent, fetch_game(gid), source="link", any_speed=True)   # never moves the sync point
        if r["unknown_side"]:
            raise ValueError("I can't tell which side you played. Tell me your Lichess name: /chess user NAME")
        analyse_pending(agent)
        return gid

    def done(g):
        s = game_summary(agent, g)
        if s:
            tg.send_styled(s[0], s[1], icon="♟", intro=s[2], footer="Practise these positions: /puzzle")
    tg.send_styled("Chess coach", icon="♟", intro=f"Analysing game {gid} with Stockfish…")
    run_in_background(agent, tg, job, done)


def _how_to(agent):
    user = username(agent)
    lines = [] if user else ["Tell me your Lichess name: /chess user NAME."]
    if user and agent.store.get("chess:need_token") and not os.getenv("LICHESS_TOKEN"):
        lines.append("Lichess refused the download: a token helps (lichess.org/account/oauth/token, no scopes), "
                     "then LICHESS_TOKEN=... in .env.")
    lines.append("Or paste a game link, send me .pgn files, or drop them into "
                 f"{folder(agent)}.")
    return " ".join(lines)


# ---------------------------------------------------------------- Telegram
def telegram_command(agent, tg, cmd, rest):
    ensure(agent.store)
    if cmd == "puzzle":
        return send_puzzle(agent, tg)
    words = rest.split()
    sub = words[0].lower() if words else ""
    if sub in ("user", "name", "username") and len(words) > 1:
        name = words[1].lstrip("@")
        if name.lower() != username(agent).lower():
            agent.store.set("chess:lichess_user", name)
            tg.send_styled("Chess coach", icon="♟", intro=f"Saved: your Lichess name is {name}.")
        return start_sync(agent, tg)              # same name again: only the games since the last one are added
    if sub in ("sync", "update", "import", "analyse", "analyze", "new"):
        return start_sync(agent, tg)
    if sub in ("more", "older", "history"):
        return start_sync(agent, tg, older=True)
    if sub in ("week", "weekly", "progress"):
        return send_weekly(agent, tg)
    if sub in ("find", "show", "search", "games", "mistakes", "losses", "wins"):
        q = rest if sub in ("games", "mistakes", "losses", "wins") else rest.split(None, 1)[1] if len(words) > 1 else ""
        f = parse_query(agent, q)
        c = search_card(agent, f)
        return tg.send_styled(c[0], c[1], icon="🔎", footer=c[2])
    m = GAME_LINK.search(rest)
    if m:
        return analyse_link(agent, tg, m.group(1))
    if send_report(agent, tg):
        return True
    if username(agent) or folder(agent).is_dir():
        return start_sync(agent, tg)
    return tg.send_styled("Chess coach", icon="♟", intro="I analyse your own games and train you on your mistakes. "
                          + _how_to(agent))


def telegram_text(agent, tg, text):
    """Puzzle answers and pasted Lichess game links. -> True if handled."""
    if answer(agent, tg, text):
        return True
    m = GAME_LINK.search(text)
    if m and len(text) < 200:
        ensure(agent.store)
        analyse_link(agent, tg, m.group(1))
        return True
    if _has_tables(agent) and looks_like_question(agent, text):        # "show my losses in the Caro-Kann"
        f = parse_query(agent, text)
        if f:
            c = search_card(agent, f)
            tg.send_styled(c[0], c[1], icon="🔎", footer=c[2])
            return True
    return False


def telegram_file(agent, tg, name, data):
    """A .pgn file sent to the bot. -> True if handled."""
    if not name.lower().endswith(".pgn"):
        return False
    r = import_pgn(agent, data.decode("utf-8", errors="replace"), source=f"file:{name}")
    skipped = []
    if r["other_speed"]:
        skipped.append(f"{r['other_speed']} not {'/'.join(speeds(agent.cfg))}")
    if r["unknown_side"]:
        skipped.append(f"{r['unknown_side']} where I can't tell your side (/chess user NAME)")
    if not r["added"]:
        why = ("Nothing new: " + "; ".join(skipped) if skipped else
               "I already have these games." if r["already_had"] else "No standard games found in that file.")
        tg.send_styled("Chess coach", icon="♟", intro=why)
        return True
    tg.send_styled("Chess coach", icon="♟", intro=f"Got {r['added']} game{'s' if r['added'] != 1 else ''} from "
                   f"{name}. Analysing (about {eta_minutes(r['added'])} min)…"
                   + (f" Skipped: {'; '.join(skipped)}." if skipped else ""))

    def job():
        ids = [x[0] for x in agent.store.q("SELECT id FROM coach_games WHERE analysed = 0 ORDER BY played_at DESC")]
        analyse_pending(agent)
        return {"added": r["added"], "analysed": len(ids), "note": "", "new_ids": ids, "first": False}
    run_in_background(agent, tg, job, lambda out: _sync_done(agent, tg, out, False))
    return True


# ---------------------------------------------------------------- scheduler + brain tool
def daily(agent):
    """Scheduler job 'chess_coach': quietly add new games (with a short note if there were any), then one puzzle."""
    tg = getattr(agent, "tg", None)
    if tg is None:
        return True
    ensure(agent.store)
    if (username(agent) or folder(agent).is_dir()) and _sync_lock.acquire(blocking=False):
        try:
            try:
                out = sync(agent)
            finally:
                _sync_lock.release()
            if out["new_ids"]:
                lines = [game_lines(agent, g) for g in out["new_ids"][:12]]
                tg.send_styled("New games", [("Since yesterday", [x for x in lines if x])], icon="♟",
                               footer="Full report: /chess")
        except Exception as e:
            print("[chess coach] daily sync:", repr(e)[:150])
    if dt.date.today().weekday() == 6 and agent.store.get("chess:weekly") != str(dt.date.today()):
        agent.store.set("chess:weekly", str(dt.date.today()))
        try:
            send_weekly(agent, tg, quiet=True)
        except Exception as e:
            print("[chess coach] weekly:", repr(e)[:150])
    send_puzzle(agent, tg, quiet=True)
    return True


def tool(agent, a, text=""):
    """Brain tool chess_coach. report -> numbers + examples for the model to explain; sync / puzzle / set_user act."""
    action = str(a.get("action") or "report").lower()
    tg = getattr(agent, "tg", None)
    ensure(agent.store)
    if action == "set_user" and a.get("username"):
        agent.store.set("chess:lichess_user", str(a["username"]).lstrip("@"))
        action = "sync"
    if action == "sync":
        if tg is not None:
            start_sync(agent, tg, quiet=True)
            return agent.say("Started adding the new games and analysing them in the background; the report will "
                             "arrive in Telegram when it's done.")
        out = sync(agent)
        return agent.say(json.dumps({k: out[k] for k in ("added", "analysed", "note")}))
    if action in ("search", "games", "mistakes", "find"):
        f = {k: a[k] for k in ("outcome", "opening", "color", "phase", "theme", "opponent", "days", "speed", "limit",
                               "sort") if a.get(k)}
        if action == "mistakes":
            f["what"] = "mistakes"
        f = {**parse_query(agent, a.get("query") or text), **f}
        r = search(agent, f)
        if r["what"] == "mistakes":
            rows = [{"game": f"https://lichess.org/{e['game_id']}#{e['ply']}", "date": (e["played_at"] or "")[:10],
                     "opponent": e["opponent"], "move": e["move_no"], "played": e["played"], "better": e["best"],
                     "eval_pawns": f"{_pawns(e['cp_before'])} -> {_pawns(e['cp_after'])}", "phase": e["phase"],
                     "why": THEME_TEXT.get(e["theme"], e["theme"]), "seconds_spent": e["spent"]} for e in r["rows"]]
        else:
            rows = [dict(zip(("id", "date", "opponent", "color", "outcome", "opening", "accuracy"), g)) for g in
                    agent.store.q(
                        f"SELECT id, substr(played_at,1,10), CASE user_color WHEN 'white' THEN black ELSE white END, "
                        f"user_color, outcome, opening, accuracy FROM coach_games WHERE id IN "
                        f"({','.join('?' * len(r['rows']))})", tuple(r["rows"]))] if r["rows"] else []
            for g in rows:
                g["link"] = f"https://lichess.org/{g.pop('id')}"
        return agent.say(json.dumps({"filters": f, "total": r.get("total"), r["what"]: rows,
                                     "how_to_answer": "List them briefly with their links; then one sentence on "
                                                      "what they have in common."}, ensure_ascii=False, default=str))
    if action in ("week", "weekly", "progress"):
        c = weekly_card(agent)
        return agent.say(json.dumps({"week": c[1] if c else "no games or puzzles in the last 7 days"},
                                    ensure_ascii=False))
    if action == "puzzle":
        if tg is None:
            return agent.say("Puzzles are sent in Telegram; it is not configured.")
        return agent.say("Sent a puzzle to Telegram." if send_puzzle(agent, tg, quiet=True)
                         else "No puzzle is due right now.")
    s = stats(agent)
    if not s:
        return agent.say("No analysed games yet. " + _how_to(agent))
    ex = [{k: e[k] for k in ("theme", "opponent", "move_no", "played", "best", "phase", "speed")} for e in examples(agent)]
    agent.say(json.dumps({"chess_stats": s, "examples": ex, "how_to_answer": [
        "strengths (2), then the 2-3 biggest weaknesses with their numbers and an example each, then a 7-day plan",
        "pitch it at the player's rating; themes: hung_piece = left a piece hanging, missed_tactic = missed a winning "
        "capture/check, allowed_tactic = allowed the opponent one, time_trouble = under 30 s, positional = no "
        "immediate tactic",
        "suggest /puzzle for training on their own mistakes, /chess for the full report"]},
        ensure_ascii=False, default=str))
