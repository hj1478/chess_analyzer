#!/usr/bin/env python3
"""Make the openings for the site: web/openings/*.json.

    pip install zstandard pyarrow
    python get_openings.py work/          # downloads into work/, then takes about twenty minutes

Every named opening comes from Lichess's list, and what people really play in them from
Lichess's archive of rated games (https://database.lichess.org). Both are public domain (CC0).
Stockfish says how good each move is and what to answer. The site only reads the
results, so this needs running again only to refresh them.
"""

from __future__ import annotations

import argparse
import json
import multiprocessing as mp
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

import chess
import chess.engine
import requests

import analyze

LINES = "https://huggingface.co/datasets/Lichess/chess-openings/resolve/main/data/train-00000-of-00001.parquet"
GAMES = "https://database.lichess.org/standard/lichess_db_standard_rated_2026-11.pgn.zst"
OUT = Path(__file__).resolve().parent / "web" / "openings"
LEVELS = (1000, 1400, 1800)  # average rating of the two players: below, up to, up to, above
DEPTH = 14
SHARE = 0.03  # a move is listed if at least this many play it, at some level...
AT_LEAST = 10  # ...and at least this many games had it

Edge = tuple[str, str]  # position, move (UCI)


def epd(board: chess.Board) -> str:
    return board.epd()  # leaves out the move counters, so transpositions meet


def read_lines(path: Path) -> list[dict]:
    import pyarrow.parquet as pq

    if not path.exists():
        path.write_bytes(requests.get(LINES, timeout=120).content)
    rows = pq.read_table(path, columns=["eco", "name", "uci"]).to_pylist()
    return [{"eco": r["eco"], "name": r["name"], "uci": r["uci"].split()} for r in rows]


def book_of(lines: list[dict]) -> dict[str, dict[str, str]]:
    """Every position on the way to a named opening -> the moves that stay on such a way -> where they lead."""
    book: dict[str, dict[str, str]] = {}
    for line in lines:
        board = chess.Board()
        for uci in line["uci"]:
            here = epd(board)
            board.push_uci(uci)
            book.setdefault(here, {})[uci] = epd(board)
        book.setdefault(epd(board), {})
    return book


# ----------------------------------------------------- what people play

GAME = re.compile(
    rb'\[Event "Rated (Rapid|Blitz|Classical)[^\n]*\n(?:\[[^\n]*\n)*?\[WhiteElo "(\d+)"\]\n\[BlackElo "(\d+)"\]\n(?:\[[^\n]*\n)*\n(1\. [^\n]*)'
)
NOTE = re.compile(rb"\{[^}]*\}|\d+\.+|[?!]+")

_book: dict[str, dict[str, str]] = {}
_step: dict[tuple[str, bytes], tuple[str, str] | None] = {}


def _start(book: dict) -> None:
    global _book
    _book = book


def step(here: str, san: bytes) -> tuple[str, str] | None:
    """The move and the position after it. Remembered, as nearly all games begin alike."""
    key = (here, san)
    if key not in _step:
        board = chess.Board(here + " 0 1")
        try:
            move = board.parse_san(san.decode())
        except ValueError:
            _step[key] = None
        else:
            board.push(move)
            _step[key] = (move.uci(), epd(board))
    return _step[key]


def count_games(text: bytes) -> tuple[int, Counter]:
    counts: Counter = Counter()  # (position, move, level) -> games
    start, games = epd(chess.Board()), 0
    for _, white, black, moves in GAME.findall(text):
        games += 1
        rating = (int(white) + int(black)) / 2
        level = sum(rating >= limit for limit in LEVELS)
        here, off = start, 0
        for san in NOTE.sub(b" ", moves[:2600]).split()[:37]:
            if san[:1] in b"01*" and san[:2] != b"O-":  # the result
                break
            known = here in _book
            off = 0 if known else off + 1
            if off > 1:  # one move outside the book may lead back into it, by another move order
                break
            went = step(here, san)
            if went is None:
                break
            if known:
                counts[here, went[0], level] += 1
            here = went[1]
    return games, counts


def blocks(path: Path, size: int = 24 << 20):
    """The text of the archive in pieces that hold whole games."""
    import zstandard

    rest = b""
    with path.open("rb") as file:
        reader = zstandard.ZstdDecompressor().stream_reader(file)
        while True:
            try:
                data = reader.read(size)
            except zstandard.ZstdError:  # only the first part was downloaded
                return
            if not data:
                return
            data = rest + data
            cut = data.rfind(b"\n\n[Event ")
            if cut < 0:
                rest = data
                continue
            yield data[: cut + 1]
            rest = data[cut + 2 :]


def play_counts(path: Path, book: dict) -> tuple[int, dict[str, dict[str, list[int]]]]:
    totals: dict[str, dict[str, list[int]]] = defaultdict(lambda: defaultdict(lambda: [0] * (len(LEVELS) + 1)))
    games = 0
    with mp.Pool(initializer=_start, initargs=(book,)) as pool:
        for n, counts in pool.imap_unordered(count_games, blocks(path)):
            games += n
            for (here, uci, level), times in counts.items():
                totals[here][uci][level] += times
    return games, {here: dict(moves) for here, moves in totals.items()}


# ------------------------------------------------------------ the engine

_engine: chess.engine.SimpleEngine | None = None


def _start_engine(path: str) -> None:
    global _engine
    _engine = chess.engine.SimpleEngine.popen_uci(path)
    _engine.configure({"Threads": 1, "Hash": 16})


def judge(here: str) -> tuple[str, float, str | None]:
    """White's chance of winning, and the best move."""
    board = chess.Board(here + " 0 1")
    if board.is_game_over():
        result = board.outcome().winner
        return here, 50.0 if result is None else 100.0 * result, None
    info = _engine.analyse(board, chess.engine.Limit(depth=DEPTH), game=object())
    score = info["score"].white().score(mate_score=10000)
    return here, round(analyze.win_prob(score), 1), info["pv"][0].uci()


# ---------------------------------------------------------------- the files


def side_of(line: list[str]) -> int:
    """Whose opening it is: the player who made the move that names it. 0 is White."""
    return (len(line) + 1) % 2


def main() -> int:
    parser = argparse.ArgumentParser(description="Make the openings for the site.")
    parser.add_argument("work", type=Path, help="folder for the downloads and the unfinished work")
    parser.add_argument("--megabytes", type=int, default=500, help="how much of the month's games to use")
    parser.add_argument("--engine", default="stockfish")
    args = parser.parse_args()
    args.work.mkdir(parents=True, exist_ok=True)
    lines = read_lines(args.work / "o.parquet")
    book = book_of(lines)
    print(f"{len(lines)} openings, {len(book)} positions", flush=True)

    played_file = args.work / "played.json"
    if not played_file.exists():
        archive = args.work / "games.zst"
        if not archive.exists():
            with requests.get(GAMES, headers={"Range": f"bytes=0-{args.megabytes * 10**6}"}, stream=True, timeout=120) as r:
                r.raise_for_status()
                with archive.open("wb") as out:
                    for part in r.iter_content(1 << 20):
                        out.write(part)
        games, played = play_counts(archive, book)
        played_file.write_text(json.dumps({"games": games, "played": played}))
    saved = json.loads(played_file.read_text())
    games, played = saved["games"], saved["played"]
    print(f"{games:,} games", flush=True)

    # The moves worth showing in each position: those of the book, and those that people really play.
    shown: dict[str, dict[str, str]] = {}
    for here, onward in book.items():
        moves = dict(onward)
        counts = played.get(here, {})
        for level in range(len(LEVELS) + 1):
            total = sum(c[level] for c in counts.values())
            for uci, c in counts.items():
                if uci not in moves and c[level] >= max(AT_LEAST, SHARE * total):
                    board = chess.Board(here + " 0 1")
                    board.push_uci(uci)
                    moves[uci] = epd(board)
        shown[here] = moves
    wanted = sorted({to for moves in shown.values() for to in moves.values()} | set(book))
    print(f"{sum(map(len, shown.values()))} moves, {len(wanted)} positions to judge", flush=True)

    judged_file = args.work / "judged.jsonl"
    judged = {}
    if judged_file.exists():
        judged = {row[0]: row[1:] for row in map(json.loads, judged_file.read_text().splitlines())}
    todo = [here for here in wanted if here not in judged]
    with mp.Pool(initializer=_start_engine, initargs=(args.engine,)) as pool, judged_file.open("a") as out:
        for i, row in enumerate(pool.imap_unordered(judge, todo, chunksize=8), 1):
            judged[row[0]] = row[1:]
            out.write(json.dumps(row) + "\n")
            if i % 2000 == 0:
                print(f"  {i} of {len(todo)}", flush=True)
                out.flush()
        # Leaving stops the workers. Waiting for them to stop by themselves would take forever: their engines keep running.

    write(lines, book, shown, played, judged, games)
    return 0


def write(lines, book, shown, played, judged, games) -> None:
    """index.json: the openings. tree.json: the positions, each with its moves."""
    number = {here: i for i, here in enumerate(book)}  # the start is 0
    positions = []
    for here in book:
        counts = played.get(here, {})
        moves = []
        for uci, to in shown[here].items():
            win, answer = judged[to]
            # move, position after it (-1: outside the book), games at each level, White's chance, the best answer
            moves.append([uci, number.get(to, -1), counts.get(uci, [0] * (len(LEVELS) + 1)), round(win), answer])
        moves.sort(key=lambda m: -sum(m[2]))
        everything = [sum(c[level] for c in counts.values()) for level in range(len(LEVELS) + 1)]
        positions.append([round(judged[here][0]), judged[here][1], everything, moves])

    rows = []
    for line in sorted(lines, key=lambda line: (line["name"], len(line["uci"]))):
        san = chess.Board().variation_san([chess.Move.from_uci(uci) for uci in line["uci"]])
        board = chess.Board()
        for uci in line["uci"]:
            board.push_uci(uci)
        at = number[epd(board)]
        rows.append([line["name"], line["eco"], " ".join(line["uci"]), san, at, side_of(line["uci"]), positions[at][2]])
    OUT.mkdir(parents=True, exist_ok=True)
    for name, data in (("index", {"games": games, "openings": rows}), ("tree", positions)):
        (OUT / f"{name}.json").write_text(json.dumps(data, separators=(",", ":"), ensure_ascii=False), encoding="utf-8")
        print(f"{name}.json: {(OUT / f'{name}.json').stat().st_size / 1e6:.1f} MB")


if __name__ == "__main__":
    sys.exit(main())
