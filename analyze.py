#!/usr/bin/env python3
"""Analyse every game in data/games.pgn with Stockfish and store the results.

    python analyze.py                 # settings from config.toml
    python analyze.py --depth 14 --workers 4 --max-games 50
    python analyze.py --last 100      # only my 100 most recent games
    python analyze.py --reclassify    # apply changed thresholds, no engine needed

Results go to SQLite (data/analysis.db), tables `games` and `moves`. A game is
written in one transaction once it is fully analysed, so the run can be
interrupted and restarted: games already in the database are skipped.

`moves` holds one row per ply for both sides, with `mine = 1` on my moves.
Evaluations are centipawns from MY point of view (mate = +/-10000); win_drop
and classification are from the point of view of whoever made the move.
"""

from __future__ import annotations

import argparse
import hashlib
import io
import math
import multiprocessing as mp
import os
import re
import signal
import sqlite3
import statistics
import sys
import tomllib
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

import chess
import chess.engine
import chess.pgn
from rich.console import Console
from rich.progress import BarColumn, MofNCompleteColumn, Progress, TextColumn, TimeElapsedColumn, TimeRemainingColumn

MATE_CP = 10000
PV_PLIES = 12  # how much of each engine line is stored
DEFAULT_DEPTH = 18

CLASSES = ["Best", "Excellent", "Good", "Inaccuracy", "Mistake", "Blunder"]


@dataclass(frozen=True)
class Thresholds:
    """Win-probability drop (percentage points) at which a move gets each label.

    The defaults are Lichess's: it defines Inaccuracy/Mistake/Blunder as
    0.1/0.2/0.3 on its [-1, 1] winning-chances scale, which is 5/10/15 points
    on the 0-100 scale used here. Lichess has no Good/Excellent/Best labels;
    the Good cut-off is our own. config.toml can override all but Good.
    """

    good: float = 2.0
    inaccuracy: float = 5.0
    mistake: float = 10.0
    blunder: float = 15.0

    def __post_init__(self) -> None:
        if not 0 < self.good <= self.inaccuracy <= self.mistake <= self.blunder:
            raise ValueError("classification thresholds must rise: good <= inaccuracy <= mistake <= blunder")


LICHESS = Thresholds()

console = Console(stderr=True)


# ---------------------------------------------------------------- the maths


def win_prob(cp: float) -> float:
    """Lichess win probability (0-100) for a centipawn evaluation."""
    return 50 + 50 * (2 / (1 + math.exp(-0.00368208 * cp)) - 1)


def classify(win_drop: float, is_best: bool = False, t: Thresholds = LICHESS) -> str:
    """Label a move by how many win-probability points it gave away."""
    if is_best or win_drop <= 0:
        return "Best"
    if win_drop >= t.blunder:
        return "Blunder"
    if win_drop >= t.mistake:
        return "Mistake"
    if win_drop >= t.inaccuracy:
        return "Inaccuracy"
    if win_drop >= t.good:
        return "Good"
    return "Excellent"


def move_accuracy(win_before: float, win_after: float) -> float:
    """Lichess accuracy (0-100) of one move, win probabilities from the mover's side."""
    if win_after >= win_before:
        return 100.0
    raw = 103.1668100711649 * math.exp(-0.04354415386753951 * (win_before - win_after)) - 3.166924740191411
    return min(100.0, max(0.0, raw + 1))


def game_accuracy(wins: list[float], i_move_first: bool) -> tuple[float | None, float | None]:
    """Lichess game accuracy as (mine, opponent's).

    `wins` is my win probability in every position of the game, start position
    included. As on Lichess, the result is the mean of a volatility-weighted
    mean and a harmonic mean of the per-move accuracies.
    """
    plies = len(wins) - 1
    if plies < 1:
        return None, None
    size = min(max(plies // 10, 2), 8)
    windows = [wins[:size]] * (size - 2) + [wins[i : i + size] for i in range(len(wins) - size + 1)]
    weights = [min(max(statistics.pstdev(w), 0.5), 12.0) for w in windows]

    mine: list[tuple[float, float]] = []
    theirs: list[tuple[float, float]] = []
    for i, weight in enumerate(weights):
        before, after = wins[i], wins[i + 1]
        if (i % 2 == 0) == i_move_first:
            mine.append((move_accuracy(before, after), weight))
        else:
            theirs.append((move_accuracy(100 - before, 100 - after), weight))

    def combine(pairs: list[tuple[float, float]]) -> float | None:
        if not pairs:
            return None
        weighted = sum(a * w for a, w in pairs) / sum(w for _, w in pairs)
        harmonic = len(pairs) / sum(1 / max(a, 1.0) for a, _ in pairs)
        return (weighted + harmonic) / 2

    return combine(mine), combine(theirs)


# ------------------------------------------------------------------ config


@dataclass
class Config:
    username: str = ""
    engine_path: str = "stockfish"
    threads: int = 1
    hash_mb: int = 128
    depth: int | None = DEFAULT_DEPTH
    time: float | None = None
    workers: int = 0
    thresholds: Thresholds = LICHESS

    @property
    def limit(self) -> chess.engine.Limit:
        return chess.engine.Limit(depth=self.depth, time=self.time)

    @property
    def worker_count(self) -> int:
        return self.workers or max(1, (os.cpu_count() or 1) // max(1, self.threads))


def load_config(path: Path | str = "config.toml") -> Config:
    with open(path, "rb") as f:
        raw = tomllib.load(f)
    engine = raw.get("engine", {})
    depth, time = engine.get("depth"), engine.get("time")
    if depth is None and time is None:
        depth = DEFAULT_DEPTH
    return Config(
        username=str(raw.get("username", "")).strip(),
        engine_path=str(engine.get("path", "stockfish")),
        threads=int(engine.get("threads", 1)),
        hash_mb=int(engine.get("hash", 128)),
        depth=depth,
        time=time,
        workers=int(raw.get("analysis", {}).get("workers", 0)),
        thresholds=Thresholds(
            **{
                k: float(v)
                for k, v in raw.get("classification", {}).items()
                if k in ("inaccuracy", "mistake", "blunder")
            }
        ),
    )


# ---------------------------------------------------------------- database

SCHEMA = """
CREATE TABLE IF NOT EXISTS games (
    id                TEXT PRIMARY KEY,   -- game URL (or a hash if the PGN has no Link)
    url               TEXT,
    white             TEXT,
    black             TEXT,
    my_color          TEXT,               -- 'white' / 'black'
    opponent          TEXT,
    my_rating         INTEGER,
    opponent_rating   INTEGER,
    result            TEXT,               -- PGN result, e.g. '1-0'
    my_result         TEXT,               -- 'win' / 'draw' / 'loss'
    score             REAL,               -- 1 / 0.5 / 0
    termination       TEXT,
    played_at         TEXT,               -- 'YYYY-MM-DD HH:MM:SS' UTC
    time_control      TEXT,               -- raw PGN value, e.g. '180+2'
    time_class        TEXT,               -- bullet / blitz / rapid / daily
    base_seconds      INTEGER,
    increment_seconds INTEGER,
    eco               TEXT,
    opening           TEXT,
    chess960          INTEGER,
    plies             INTEGER,
    accuracy          REAL,               -- mine, Lichess formula
    opponent_accuracy REAL,
    engine            TEXT,
    depth             INTEGER,
    time_limit        REAL,
    analyzed_at       TEXT,
    pgn               TEXT
);
CREATE TABLE IF NOT EXISTS moves (
    game_id         TEXT NOT NULL REFERENCES games(id) ON DELETE CASCADE,
    ply             INTEGER NOT NULL,     -- 1 = first move of the game
    move_number     INTEGER,
    color           TEXT,                 -- side that moved
    mine            INTEGER,              -- 1 if I made this move
    san             TEXT,
    uci             TEXT,
    fen             TEXT,                 -- position before the move
    clock           REAL,                 -- seconds left after the move (%clk)
    eval_before     INTEGER,              -- cp, my point of view
    eval_after      INTEGER,
    mate_before     INTEGER,              -- moves to mate if forced: >0 I mate, <0 I get mated
    mate_after      INTEGER,
    best_move       TEXT,                 -- engine's choice (UCI)
    best_move_san   TEXT,
    best_eval       INTEGER,              -- eval of the best move (= eval_before, same search)
    best_line       TEXT,                 -- engine line from the position before the move (UCI)
    refutation_line TEXT,                 -- engine line from the position after the move (UCI)
    win_before      REAL,                 -- my win probability, 0-100
    win_after       REAL,
    win_drop        REAL,                 -- points lost by the side that moved
    classification  TEXT,
    PRIMARY KEY (game_id, ply)
);
CREATE INDEX IF NOT EXISTS moves_mine ON moves (mine, classification);
"""


def connect(path: Path | str) -> sqlite3.Connection:
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.execute("PRAGMA foreign_keys = ON")
    conn.executescript(SCHEMA)
    return conn


def reclassify(conn: sqlite3.Connection, t: Thresholds) -> int:
    """Relabel every stored move with thresholds `t`; returns how many labels changed.

    Needs no engine: a label depends only on the stored win-probability drop.
    """
    with conn:
        return conn.execute(
            """
            UPDATE moves SET classification = new.label
            FROM (
                SELECT game_id, ply, CASE
                    WHEN uci = best_move OR win_drop <= 0 THEN 'Best'
                    WHEN win_drop >= :blunder THEN 'Blunder'
                    WHEN win_drop >= :mistake THEN 'Mistake'
                    WHEN win_drop >= :inaccuracy THEN 'Inaccuracy'
                    WHEN win_drop >= :good THEN 'Good'
                    ELSE 'Excellent' END AS label
                FROM moves
            ) AS new
            WHERE moves.game_id = new.game_id AND moves.ply = new.ply AND moves.classification <> new.label
            """,
            {"blunder": t.blunder, "mistake": t.mistake, "inaccuracy": t.inaccuracy, "good": t.good},
        ).rowcount


def save_game(conn: sqlite3.Connection, game: dict, moves: list[dict]) -> None:
    """Insert (or replace) one analysed game and its moves atomically."""
    with conn:
        conn.execute("DELETE FROM games WHERE id = ?", (game["id"],))
        conn.execute(
            f"INSERT INTO games ({', '.join(game)}) VALUES ({', '.join('?' * len(game))})", list(game.values())
        )
        if moves:
            cols = list(moves[0])
            conn.executemany(
                f"INSERT INTO moves ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
                [[m[c] for c in cols] for m in moves],
            )


def relink(conn: sqlite3.Connection, games: list[tuple[chess.pgn.Headers, str]]) -> int:
    """Follow games whose link changed since they were analysed.

    chess.com has re-issued game links (numeric ids became UUIDs), which would
    make an analysed game look new and count twice. The same two players
    starting at the same second is the same game: its stored analysis is moved
    to the link in the PGN, or dropped if that link is analysed too. Returns
    the number of games fixed.
    """
    stored: dict[tuple, set[str]] = {}
    for gid, white, black, played in conn.execute(
        "SELECT id, white, black, played_at FROM games WHERE played_at IS NOT NULL"
    ):
        stored.setdefault((white, black, played), set()).add(gid)
    fixed = 0
    for headers, text in games:
        ids = stored.get((headers.get("White"), headers.get("Black"), played_at(headers)), set())
        new = game_id(headers, text)
        stale = sorted(ids - {new})
        if not stale:
            continue
        with conn:
            conn.execute("PRAGMA defer_foreign_keys = ON")  # the two UPDATEs below are consistent only together
            if new not in ids:
                keep = stale.pop()
                conn.execute("UPDATE games SET id = ?, url = ? WHERE id = ?", (new, headers.get("Link"), keep))
                conn.execute("UPDATE moves SET game_id = ? WHERE game_id = ?", (new, keep))
            for old in stale:
                conn.execute("DELETE FROM moves WHERE game_id = ?", (old,))
                conn.execute("DELETE FROM games WHERE id = ?", (old,))
        ids.clear()
        ids.add(new)
        fixed += 1
    return fixed


# ------------------------------------------------------------- PGN helpers


def game_id(headers: chess.pgn.Headers, pgn_text: str) -> str:
    return headers.get("Link") or hashlib.sha1(pgn_text.strip().encode()).hexdigest()


def split_pgn(text: str) -> list[tuple[chess.pgn.Headers, str]]:
    """Split a multi-game PGN into (headers, text of that game)."""
    stream = io.StringIO(text)
    starts, all_headers = [], []
    while True:
        while True:  # skip blank lines so each offset points at the first tag
            start = stream.tell()
            line = stream.readline()
            if not line or line.strip():
                break
        stream.seek(start)
        headers = chess.pgn.read_headers(stream)
        if headers is None:
            break
        starts.append(start)
        all_headers.append(headers)
    ends = starts[1:] + [len(text)]
    return [(h, text[s:e].strip() + "\n") for h, s, e in zip(all_headers, starts, ends)]


def my_color(headers: chess.pgn.Headers, username: str) -> chess.Color | None:
    me = username.lower()
    if headers.get("White", "").lower() == me:
        return chess.WHITE
    if headers.get("Black", "").lower() == me:
        return chess.BLACK
    return None


def parse_time_control(tc: str) -> tuple[str | None, int | None, int | None]:
    """Return (time class, base seconds, increment seconds) for a PGN TimeControl."""
    if "/" in tc:
        return "daily", None, None
    m = re.fullmatch(r"(\d+)(?:\+(\d+))?", tc)
    if not m:
        return None, None, None
    base, inc = int(m[1]), int(m[2] or 0)
    estimate = base + 40 * inc
    return ("bullet" if estimate < 180 else "blitz" if estimate < 600 else "rapid"), base, inc


def opening_name(headers: chess.pgn.Headers) -> str | None:
    """Opening name from the PGN: `Opening` if present, else chess.com's ECOUrl."""
    if headers.get("Opening"):
        return headers["Opening"]
    url = headers.get("ECOUrl", "")
    if "/openings/" not in url:
        return None
    # Drop the trailing move list: "Sicilian-Defense-2...e6-3.Nc3" -> "Sicilian Defense".
    slug = re.split(r"(?:-|\.\.\.)\d+\.", url.rsplit("/", 1)[1])[0]
    words = slug.split("-")
    while words and words[-1].lower() == "with":
        words.pop()
    return " ".join(words) or None


def to_int(value: str | None) -> int | None:
    try:
        return int(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None


def played_at(headers: chess.pgn.Headers) -> str | None:
    date = headers.get("UTCDate") or headers.get("Date") or ""
    if not re.fullmatch(r"\d{4}\.\d{2}\.\d{2}", date):
        return None
    clock = headers.get("UTCTime", "00:00:00")
    return f"{date.replace('.', '-')} {clock}"


# ---------------------------------------------------------------- analysis


@dataclass
class Eval:
    """Engine verdict on one position, from White's point of view."""

    cp: int
    mate: int | None
    pv: list[chess.Move]

    def pov(self, color: chess.Color) -> tuple[int, int | None]:
        sign = 1 if color == chess.WHITE else -1
        return self.cp * sign, None if self.mate is None else self.mate * sign


def open_engine(cfg: Config) -> chess.engine.SimpleEngine:
    engine = chess.engine.SimpleEngine.popen_uci(cfg.engine_path)
    try:
        engine.configure({"Threads": cfg.threads, "Hash": cfg.hash_mb})
    except Exception:
        engine.quit()
        raise
    return engine


def evaluate(engine: chess.engine.SimpleEngine, board: chess.Board, limit: chess.engine.Limit, game: object) -> Eval:
    """Evaluate one position; finished positions are scored without the engine."""
    if board.is_checkmate():
        return Eval(-MATE_CP if board.turn == chess.WHITE else MATE_CP, 0, [])
    if board.is_stalemate() or board.is_insufficient_material():
        return Eval(0, None, [])

    best: chess.engine.InfoDict = {}
    with engine.analysis(board, limit, game=game) as analysis:
        for info in analysis:
            # Keep the last exact score; aspiration-window bounds are not evaluations.
            if "score" in info and not info.get("lowerbound") and not info.get("upperbound"):
                best = {**best, **info} if "pv" not in info else info
    if "score" not in best:
        raise RuntimeError(f"engine returned no score for {board.fen()}")

    score = best["score"].white()
    if score.is_mate():
        mate = score.mate()
        return Eval(MATE_CP if mate > 0 else -MATE_CP, mate, list(best.get("pv", [])))
    cp = max(-MATE_CP + 1, min(MATE_CP - 1, score.score()))
    return Eval(cp, None, list(best.get("pv", [])))


def line_uci(pv: list[chess.Move]) -> str | None:
    return " ".join(m.uci() for m in pv[:PV_PLIES]) or None


def analyze_game(
    engine: chess.engine.SimpleEngine,
    pgn_text: str,
    username: str,
    limit: chess.engine.Limit,
    thresholds: Thresholds = LICHESS,
) -> tuple[dict, list[dict]]:
    """Analyse one game. Returns (row for `games`, rows for `moves`)."""
    game = chess.pgn.read_game(io.StringIO(pgn_text))
    if game is None:
        raise ValueError("no game in PGN")
    headers = game.headers
    me = my_color(headers, username)
    if me is None:
        raise ValueError(f"{username!r} is neither White nor Black in this game")
    board = game.board()
    if board.uci_variant != "chess":
        raise ValueError(f"unsupported variant {board.uci_variant!r}")

    nodes = list(game.mainline())
    i_move_first = board.turn == me
    session = object()  # tells python-chess these positions belong to one game

    evals = [evaluate(engine, board, limit, session)]
    boards = [board.copy(stack=False)]
    for node in nodes:
        board.push(node.move)
        boards.append(board.copy(stack=False))
        evals.append(evaluate(engine, board, limit, session))

    povs = [e.pov(me) for e in evals]
    wins = [win_prob(cp) for cp, _ in povs]

    moves = []
    for i, node in enumerate(nodes):
        before, mover = boards[i], boards[i].turn
        mine = mover == me
        best = evals[i].pv[0] if evals[i].pv else None
        # Rounded before labelling so that reclassify(), which sees the stored value, agrees.
        drop = round(max(0.0, wins[i] - wins[i + 1] if mine else wins[i + 1] - wins[i]), 2)
        moves.append(
            {
                "game_id": None,
                "ply": i + 1,
                "move_number": before.fullmove_number,
                "color": "white" if mover == chess.WHITE else "black",
                "mine": int(mine),
                "san": before.san(node.move),
                "uci": node.move.uci(),
                "fen": before.fen(),
                "clock": node.clock(),
                "eval_before": povs[i][0],
                "eval_after": povs[i + 1][0],
                "mate_before": povs[i][1],
                "mate_after": povs[i + 1][1],
                "best_move": best.uci() if best else None,
                "best_move_san": before.san(best) if best else None,
                "best_eval": povs[i][0],
                "best_line": line_uci(evals[i].pv),
                "refutation_line": line_uci(evals[i + 1].pv),
                "win_before": round(wins[i], 2),
                "win_after": round(wins[i + 1], 2),
                "win_drop": drop,
                "classification": classify(drop, node.move == best, thresholds),
            }
        )

    accuracy, opponent_accuracy = game_accuracy(wins, i_move_first)
    result = headers.get("Result", "*")
    white_score = {"1-0": 1.0, "0-1": 0.0, "1/2-1/2": 0.5}.get(result)
    score = None if white_score is None else (white_score if me == chess.WHITE else 1 - white_score)
    time_class, base, inc = parse_time_control(headers.get("TimeControl", ""))
    gid = game_id(headers, pgn_text)
    mine_tag, theirs_tag = ("White", "Black") if me == chess.WHITE else ("Black", "White")

    row = {
        "id": gid,
        "url": headers.get("Link"),
        "white": headers.get("White"),
        "black": headers.get("Black"),
        "my_color": "white" if me == chess.WHITE else "black",
        "opponent": headers.get(theirs_tag),
        "my_rating": to_int(headers.get(mine_tag + "Elo")),
        "opponent_rating": to_int(headers.get(theirs_tag + "Elo")),
        "result": result,
        "my_result": {1.0: "win", 0.5: "draw", 0.0: "loss"}.get(score),
        "score": score,
        "termination": headers.get("Termination"),
        "played_at": played_at(headers),
        "time_control": headers.get("TimeControl"),
        "time_class": time_class,
        "base_seconds": base,
        "increment_seconds": inc,
        "eco": headers.get("ECO"),
        "opening": opening_name(headers),
        "chess960": int(game.board().chess960),
        "plies": len(nodes),
        "accuracy": None if accuracy is None else round(accuracy, 2),
        "opponent_accuracy": None if opponent_accuracy is None else round(opponent_accuracy, 2),
        "engine": engine.id.get("name"),
        "depth": limit.depth,
        "time_limit": limit.time,
        "analyzed_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "pgn": pgn_text,
    }
    for move in moves:
        move["game_id"] = gid
    return row, moves


# ------------------------------------------------------------ parallel run

_engine: chess.engine.SimpleEngine | None = None
_cfg: Config | None = None


def _init_worker(cfg: Config) -> None:
    global _cfg, _engine
    signal.signal(signal.SIGINT, signal.SIG_IGN)  # the parent handles Ctrl-C
    _cfg = cfg
    _engine = open_engine(cfg)


def _work(task: tuple[str, str]) -> tuple[str, dict | None, list[dict] | None, str | None]:
    global _engine
    gid, pgn_text = task
    try:
        row, moves = analyze_game(_engine, pgn_text, _cfg.username, _cfg.limit, _cfg.thresholds)
        return gid, row, moves, None
    except chess.engine.EngineTerminatedError as exc:  # restart so later games still run
        try:
            _engine = open_engine(_cfg)
        except Exception:
            pass
        return gid, None, None, f"engine died: {exc}"
    except Exception as exc:  # one bad game must not stop the run
        return gid, None, None, f"{type(exc).__name__}: {exc}"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Analyse data/games.pgn with Stockfish into data/analysis.db.")
    parser.add_argument("--config", type=Path, default=Path("config.toml"))
    parser.add_argument("--pgn", type=Path, default=Path("data/games.pgn"))
    parser.add_argument("--db", type=Path, default=Path("data/analysis.db"))
    parser.add_argument("--username", help="override the username in the config")
    parser.add_argument("--depth", type=int, help="fixed search depth (overrides the config's limit)")
    parser.add_argument("--time", type=float, help="seconds per position (overrides the config's limit)")
    parser.add_argument("--workers", type=int, help="parallel games, one engine each")
    parser.add_argument("--max-games", type=int, help="analyse at most this many new games")
    parser.add_argument(
        "--last", type=int, metavar="N", help="only look at my N most recent games in the PGN (skipping analysed ones)"
    )
    parser.add_argument(
        "--reclassify", action="store_true", help="only relabel stored moves with the config's thresholds (no engine)"
    )
    args = parser.parse_args(argv)
    if args.last is not None and args.last < 1:
        parser.error("--last must be at least 1")

    try:
        cfg = load_config(args.config)
    except (OSError, tomllib.TOMLDecodeError, ValueError) as exc:
        console.print(f"[red]Cannot read {args.config}:[/red] {exc}")
        return 2
    if args.username:
        cfg.username = args.username
    if args.depth is not None or args.time is not None:
        cfg.depth, cfg.time = args.depth, args.time
    if args.workers:
        cfg.workers = args.workers
    if args.reclassify:
        if not args.db.exists():
            console.print(f"[red]{args.db} not found.[/red]")
            return 2
        conn = connect(args.db)
        changed = reclassify(conn, cfg.thresholds)
        conn.close()
        console.print(f"Relabelled {changed} move(s) in {args.db}")
        return 0
    if not cfg.username:
        console.print(f"[red]Set `username` in {args.config} (or pass --username).[/red]")
        return 2
    if not args.pgn.exists():
        console.print(f"[red]{args.pgn} not found.[/red] Run fetch.py first.")
        return 2

    try:  # fail fast on a bad engine path instead of once per worker
        engine = open_engine(cfg)
        engine_name = engine.id.get("name", "engine")
        engine.quit()
    except Exception as exc:
        console.print(f"[red]Cannot start the engine at {cfg.engine_path!r}:[/red] {exc}")
        return 2

    conn = connect(args.db)
    reclassify(conn, cfg.thresholds)  # keep earlier games consistent with the current thresholds
    games = split_pgn(args.pgn.read_text(encoding="utf-8"))
    relinked = relink(conn, games)
    if relinked:
        console.print(f"{relinked} analysed game(s) had a new link on chess.com; kept their analysis.")
    done = {row[0] for row in conn.execute("SELECT id FROM games")}
    mine, seen = [], set()  # (played at, id, pgn) for every game of mine that can be analysed
    not_mine = variants = 0
    for headers, text in games:
        gid = game_id(headers, text)
        if gid in seen:
            continue
        seen.add(gid)
        if gid not in done and my_color(headers, cfg.username) is None:
            not_mine += 1
        elif gid not in done and headers.get("Variant", "Standard") not in ("Standard", "Chess960", "From Position"):
            variants += 1
        else:
            mine.append((played_at(headers) or "", gid, text))
    if args.last is not None:
        mine = sorted(mine, key=lambda game: game[0], reverse=True)[: args.last]
    already = sum(1 for _, gid, _ in mine if gid in done)
    tasks = [(gid, text) for _, gid, text in mine if gid not in done]
    if args.max_games is not None:
        tasks = tasks[: args.max_games]

    workers = min(cfg.worker_count, max(1, len(tasks)))
    limit = " and ".join(
        part for part in (cfg.depth and f"depth {cfg.depth}", cfg.time and f"{cfg.time}s per position") if part
    )
    console.print(f"{engine_name}: {limit}, {workers} worker(s) x {cfg.threads} thread(s), {cfg.hash_mb} MB hash each")
    console.print(
        f"{len(tasks)} game(s) to analyse; skipped: {already} already analysed, "
        f"{not_mine} without {cfg.username}, {variants} variant"
    )
    if not tasks:
        return 0

    failures: list[tuple[str, str]] = []
    accuracies: list[float] = []
    # spawn: the same behaviour on every platform, and no forking of a process
    # that already has threads running.
    pool = mp.get_context("spawn").Pool(workers, initializer=_init_worker, initargs=(cfg,))
    progress = Progress(
        TextColumn("[bold]Analysing"),
        BarColumn(),
        MofNCompleteColumn(),
        TimeElapsedColumn(),
        TextColumn("eta"),
        TimeRemainingColumn(),
        TextColumn("{task.description}"),
        console=console,
    )
    interrupted = False
    try:
        with progress:
            bar = progress.add_task("", total=len(tasks))
            for gid, row, moves, error in pool.imap_unordered(_work, tasks):
                if error:
                    failures.append((gid, error))
                    progress.console.print(f"[red]failed[/red] {gid}: {error}")
                else:
                    save_game(conn, row, moves)
                    if row["accuracy"] is not None:
                        accuracies.append(row["accuracy"])
                    acc = "-" if row["accuracy"] is None else f"{row['accuracy']:.1f}%"
                    progress.update(bar, description=f"{row['white']} - {row['black']}  accuracy {acc}")
                progress.advance(bar)
    except KeyboardInterrupt:
        interrupted = True
    finally:
        # terminate, not close: python-chess keeps a non-daemon thread per engine,
        # so a worker never exits by itself. Every result is already saved, and
        # Stockfish quits when its stdin closes.
        pool.terminate()
        pool.join()
        conn.close()

    analysed = len(accuracies) if interrupted else len(tasks) - len(failures)
    console.print(
        f"Analysed {analysed} game(s) into {args.db}" + (" (interrupted; rerun to continue)" if interrupted else "")
    )
    if accuracies:
        console.print(f"Average accuracy: {sum(accuracies) / len(accuracies):.1f}%")
    if failures:
        console.print(f"[red]{len(failures)} game(s) failed[/red] and will be retried on the next run")
    return 130 if interrupted else 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
