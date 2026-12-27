"""The text files in games/ must hold everything the database does."""

import sqlite3

import saved
from analyze import connect, save_game


def rows(path):
    conn = sqlite3.connect(path)
    result = [conn.execute(f"SELECT * FROM {table} ORDER BY {order}").fetchall()
              for table, order in (("games", "id"), ("moves", "game_id, ply"))]
    conn.close()
    return result


def test_games_survive_the_round_trip(tmp_path):
    conn = connect(tmp_path / "a.db")
    for id, played_at in (("x", "2026-11-30 23:59:00"), ("y", "2026-12-01 00:01:00")):
        save_game(conn, {"id": id, "played_at": played_at, "opponent": "Zoë", "accuracy": 71.123456789, "pgn": "1. e4\n*"},
                  [{"game_id": id, "ply": ply, "san": "e4", "clock": None, "win_drop": 0.1 * ply} for ply in (1, 2, 3)])
    save_game(conn, {"id": "empty", "played_at": "2026-12-02 10:00:00"}, [])
    conn.close()

    assert saved.save(tmp_path / "a.db", tmp_path / "games") == 3
    assert sorted(p.name for p in (tmp_path / "games").iterdir()) == ["2026-11.jsonl", "2026-12.jsonl"]
    assert saved.load(tmp_path / "b.db", tmp_path / "games") == 3
    assert rows(tmp_path / "a.db") == rows(tmp_path / "b.db")


def test_a_new_game_only_adds_a_line(tmp_path):
    conn = connect(tmp_path / "a.db")
    save_game(conn, {"id": "x", "played_at": "2026-12-01 00:01:00"}, [])
    saved.save(tmp_path / "a.db", tmp_path / "games")
    before = (tmp_path / "games/2026-12.jsonl").read_text()
    save_game(conn, {"id": "a", "played_at": "2026-12-01 00:05:00"}, [])
    conn.close()
    saved.save(tmp_path / "a.db", tmp_path / "games")
    assert (tmp_path / "games/2026-12.jsonl").read_text().startswith(before)
