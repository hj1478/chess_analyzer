"""Keep the analysed games in git, as text: one file per month, one line per game.

    python saved.py save    # data/analysis.db -> games/2026-12.jsonl, ...
    python saved.py load    # and back

The database itself is not in git: it is one large binary file, so every
update would store all of it again. Lines of text only cost the new games.
"""

import argparse
import json
import sqlite3
from pathlib import Path

from analyze import connect, save_game


def save(db: Path, folder: Path) -> int:
    """Write every game in `db` to `folder`; returns how many there are."""
    conn = connect(db)
    conn.row_factory = sqlite3.Row
    moves: dict[str, list[dict]] = {}
    for row in conn.execute("SELECT * FROM moves ORDER BY game_id, ply"):
        move = dict(row)
        moves.setdefault(move.pop("game_id"), []).append(move)
    months: dict[str, list[str]] = {}
    for row in conn.execute("SELECT * FROM games ORDER BY played_at, id"):
        game = dict(row)
        played = moves.get(game["id"], [])
        columns = list(played[0]) if played else []
        entry = {"game": game, "columns": columns, "moves": [list(move.values()) for move in played]}
        line = json.dumps(entry, ensure_ascii=False, separators=(",", ":"))
        months.setdefault((game["played_at"] or "undated")[:7], []).append(line)
    conn.close()

    folder.mkdir(parents=True, exist_ok=True)
    for month, lines in months.items():
        (folder / f"{month}.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return sum(map(len, months.values()))


def load(db: Path, folder: Path) -> int:
    """Put every game saved in `folder` into `db`; returns how many there are."""
    conn = connect(db)
    count = 0
    for path in sorted(folder.glob("*.jsonl")):
        with path.open(encoding="utf-8") as lines:
            for line in lines:
                entry = json.loads(line)
                game = entry["game"]
                save_game(conn, game, [{"game_id": game["id"], **dict(zip(entry["columns"], move))} for move in entry["moves"]])
                count += 1
    conn.close()
    return count


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Save the analysed games as text files, or load them back.")
    parser.add_argument("action", choices=["save", "load"])
    parser.add_argument("--db", type=Path, default=Path("data/analysis.db"))
    parser.add_argument("--games", type=Path, default=Path("games"), help="folder of the text files (default: games)")
    args = parser.parse_args(argv)
    if args.action == "save":
        print(f"{save(args.db, args.games)} games saved in {args.games}")
    else:
        print(f"{load(args.db, args.games)} games loaded into {args.db}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
