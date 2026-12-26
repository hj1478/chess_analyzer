#!/usr/bin/env python3
"""Pick the general puzzles for the site from the Lichess collection into web/puzzles/.

    pip install zstandard
    python get_puzzles.py

The collection (https://database.lichess.org/#puzzles) is in the public domain (CC0).
Only its first part is downloaded: puzzles are in no particular order, so that is a
fair sample. Run it again only to get different puzzles.
"""

from __future__ import annotations

import csv
import io
import json
import random
import sys
from collections.abc import Iterator
from pathlib import Path

import chess
import requests

URL = "https://database.lichess.org/lichess_db_puzzle.csv.zst"
OUT = Path(__file__).resolve().parent / "web" / "puzzles"
LEVELS = {"easy": (400, 1000), "medium": (1000, 1400), "hard": (1400, 1800), "expert": (1800, 2600)}
THEMES = {
    "mateIn1": "Checkmate in 1",
    "mateIn2": "Checkmate in 2",
    "hangingPiece": "Free piece",
    "fork": "Fork",
    "pin": "Pin",
    "skewer": "Skewer",
    "discoveredAttack": "Discovered attack",
    "backRankMate": "Back-rank checkmate",
    "trappedPiece": "Trapped piece",
    "promotion": "Promotion",
    "defensiveMove": "Defence",
    "endgame": "Endgame",
}
PER_THEME = 60  # for each level


def rows(data: bytes) -> Iterator[dict]:
    import zstandard

    text = io.BytesIO()
    reader = zstandard.ZstdDecompressor().stream_reader(io.BytesIO(data))
    while block := reader.read(1 << 20):
        text.write(block)
    lines = text.getvalue().decode("utf-8", "ignore").splitlines()
    yield from csv.DictReader(lines[:-1])  # the last line is cut short


def main() -> int:
    answer = requests.get(URL, headers={"Range": "bytes=0-60000000"}, timeout=300)
    answer.raise_for_status()
    pools: dict[tuple[str, str], list[dict]] = {}
    for row in rows(answer.content):
        # Liked, much played and with a settled rating.
        if int(row["Popularity"]) < 90 or int(row["NbPlays"]) < 1000 or int(row["RatingDeviation"]) > 90:
            continue
        level = next((name for name, (low, high) in LEVELS.items() if low <= int(row["Rating"]) < high), None)
        for theme in THEMES.keys() & set(row["Themes"].split()):
            pools.setdefault((level, theme), []).append(row)

    OUT.mkdir(parents=True, exist_ok=True)
    pick = random.Random(1)
    names = list(THEMES)
    for level in LEVELS:
        chosen = {}
        for theme in names:
            pool = pools.get((level, theme), [])
            for row in pick.sample(pool, min(PER_THEME, len(pool))):
                chosen[row["PuzzleId"]] = row
        puzzles = []
        for row in chosen.values():
            board = chess.Board(row["FEN"])
            moves = row["Moves"].split()
            board.push_uci(moves[0])  # theirs: the puzzle starts after it
            puzzles.append(
                {
                    "id": row["PuzzleId"],
                    "fen": board.fen(),
                    "prev": moves[0],
                    "line": moves[1:],
                    "rating": int(row["Rating"]),
                    "themes": [i for i, name in enumerate(names) if name in row["Themes"].split()],
                }
            )
        pick.shuffle(puzzles)
        (OUT / f"{level}.json").write_text(json.dumps(puzzles, separators=(",", ":")) + "\n", encoding="utf-8")
        print(f"{level}: {len(puzzles)} puzzles")
    (OUT / "themes.json").write_text(json.dumps(list(THEMES.values()), indent=1) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
