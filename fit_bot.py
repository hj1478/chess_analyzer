#!/usr/bin/env python3
"""Learn how the players I meet choose their moves, for the easier levels of the site's bot.

    python fit_bot.py            # a few minutes; needs node. Prints the weights for web/human.js

web/human.js describes every legal move the way a person sees it: what it takes, whether
it leaves something hanging, what it costs. Here those descriptions are weighed so that
the moves my opponents really played become as likely as possible (a conditional logit).
A quarter of the games is kept apart to see how well that works on moves it has not seen.
"""

from __future__ import annotations

import argparse
import json
import random
import re
import sqlite3
import subprocess
import tempfile
import zlib
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
RATED = 450  # opponents at least this strong; the ones I meet now
BLUNDER = 300  # a move that costs this many centipawns
QUERY = """SELECT m.fen, m.uci, p.uci AS last, m.game_id AS game FROM moves m
    JOIN moves p ON p.game_id = m.game_id AND p.ply = m.ply - 1 JOIN games g ON g.id = m.game_id
    WHERE m.mine = 0 AND m.ply > 8 AND g.opponent_rating >= ? AND g.time_class != 'bullet' ORDER BY m.game_id, m.ply"""


def describe(positions: list[dict], workers: int) -> list[dict]:
    with tempfile.TemporaryDirectory() as folder, ThreadPoolExecutor(workers) as pool:

        def run(i: int) -> list[dict]:
            asked, answered = Path(folder, f"{i}.json"), Path(folder, f"{i}.jsonl")
            asked.write_text(json.dumps(positions[i::workers]))
            subprocess.run(["node", HERE / "fit_bot.mjs", asked, answered], check=True)
            return [json.loads(line) for line in answered.read_text().splitlines()]

        return [row for part in pool.map(run, range(workers)) for row in part]


class Moves:
    """Every legal move of some positions, one row each."""

    def __init__(self, rows: list[dict]):
        sizes = np.array([len(row["seen"]) for row in rows])
        self.starts = np.r_[0, np.cumsum(sizes)[:-1]]
        self.of = np.repeat(np.arange(len(rows)), sizes)  # the position each move belongs to
        self.played = self.starts + np.array([row["played"] for row in rows])
        self.seen = np.array([seen for row in rows for seen in row["seen"]], float)
        points = np.array([p for row in rows for p in row["points"]], float)
        self.blunder = np.maximum.reduceat(points, self.starts)[self.of] - points >= BLUNDER

    def chances(self, weights: np.ndarray) -> np.ndarray:
        score = self.seen @ weights
        score = np.exp(score - np.maximum.reduceat(score, self.starts)[self.of])
        return score / np.add.reduceat(score, self.starts)[self.of]

    def blunders(self, weights: np.ndarray) -> float:
        return 100 * self.chances(weights)[self.blunder].sum() / len(self.starts)


def fit(moves: Moves, hold_back: float = 2.0) -> np.ndarray:
    weights = np.zeros(moves.seen.shape[1])
    for _ in range(50):  # Newton's method
        p = moves.chances(weights)[:, None]
        mean = np.add.reduceat(moves.seen * p, moves.starts)
        slope = moves.seen[moves.played].sum(0) - mean.sum(0) - hold_back * weights
        curve = (moves.seen * p).T @ moves.seen - mean.T @ mean + hold_back * np.eye(len(weights))
        step = np.linalg.solve(curve, slope)
        weights += step * min(1, 2 / np.abs(step).max())
        if np.abs(step).max() < 1e-6:
            break
    return weights


def main() -> int:
    parser = argparse.ArgumentParser(description="Learn how the players I meet choose their moves.")
    parser.add_argument("--db", type=Path, default=Path("data/analysis.db"))
    parser.add_argument("--positions", type=int, default=6400)
    parser.add_argument("--workers", type=int, default=4)
    args = parser.parse_args()
    conn = sqlite3.connect(args.db)
    conn.row_factory = sqlite3.Row
    positions = [dict(row) for row in conn.execute(QUERY, (RATED,))]
    random.Random(5).shuffle(positions)
    rows = describe(positions[: args.positions], args.workers)

    apart = [zlib.crc32(row["game"].encode()) % 4 == 0 for row in rows]
    seen, unseen = (Moves([row for row, a in zip(rows, apart) if a == side]) for side in (False, True))
    weights = fit(seen)
    typical = np.exp(np.log(unseen.chances(weights)[unseen.played]).mean())
    print(f"On {len(unseen.starts)} moves it had not seen: blunders {unseen.blunders(weights):.1f}%,")
    print(f"really {100 * unseen.blunder[unseen.played].mean():.1f}%; the move played was given a chance of {100 * typical:.1f}%.")

    moves = Moves(rows)
    weights = fit(moves)
    source = (HERE / "web" / "human.js").read_text(encoding="utf-8")
    costs = int(re.search(r"COSTS = (\d+)", source)[1])
    print(f"\nFrom all {len(rows)} moves; really {100 * moves.blunder[moves.played].mean():.1f}% blunders. With care:")
    for care in (0, 0.05, 0.1, 0.2, 0.35, 0.5, 0.75, 0.9, 1, 1.25, 1.5, 2):
        print(f"  {care:4}: {moves.blunders(np.r_[weights[:costs] * care, weights[costs:]]):.1f}%")
    print("\nconst WEIGHTS = [" + ", ".join(f"{w:.2f}" for w in weights) + "];")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
