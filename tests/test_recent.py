"""The "most recent N games" option of report.py and patterns.py."""

import sqlite3

import pytest

import chess.pgn

import patterns
import report
from analyze import SCHEMA, connect, relink

START = "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1"
# (id, played at, blunders by me): g4 is the newest, g0 has no date.
GAMES = [("g1", "2026-01-01 10:00:00", 0), ("g2", "2026-01-02 10:00:00", 1), ("g3", "2026-01-03 10:00:00", 0),
         ("g4", "2026-01-04 10:00:00", 2), ("g0", None, 3)]  # fmt: skip


@pytest.fixture
def db(tmp_path):
    path = tmp_path / "analysis.db"
    conn = sqlite3.connect(path)
    conn.executescript(SCHEMA)
    for gid, played, blunders in GAMES:
        conn.execute(
            "INSERT INTO games (id, my_color, my_result, score, played_at, accuracy) VALUES (?, 'white', 'win', 1, ?, 80)",
            (gid, played),
        )
        for ply in range(1, 7):  # three moves each; mine are the odd plies
            mine = ply % 2
            label = "Blunder" if mine and (ply + 1) // 2 <= blunders else "Best"
            conn.execute(
                "INSERT INTO moves (game_id, ply, move_number, color, mine, san, uci, fen, eval_before, eval_after,"
                " win_before, win_after, win_drop, classification) VALUES (?, ?, ?, ?, ?, 'e4', 'e2e4', ?, 0, 0, 50, 50, ?, ?)",
                (
                    gid,
                    ply,
                    (ply + 1) // 2,
                    "white" if mine else "black",
                    mine,
                    START,
                    30.0 if label == "Blunder" else 0.0,
                    label,
                ),
            )
    conn.commit()
    conn.close()
    return path


def test_all_games_by_default(db):
    games, moves = report.load(db)
    assert len(games) == 5
    assert len(moves) == 15
    assert int(moves["blunder"].sum()) == 6


@pytest.mark.parametrize("last, ids, blunders", [(1, {"g4"}, 2), (2, {"g4", "g3"}, 2), (3, {"g4", "g3", "g2"}, 3)])
def test_last_keeps_the_most_recent_games(db, last, ids, blunders):
    games, moves = report.load(db, last)
    assert set(games["id"]) == ids
    assert set(moves["game_id"]) == ids
    assert int(moves["blunder"].sum()) == blunders


def test_undated_games_count_as_the_oldest(db):
    assert "g0" not in set(report.load(db, 4)[0]["id"])
    assert "g0" in set(report.load(db, 5)[0]["id"])


def test_last_larger_than_the_database_is_everything(db):
    assert len(report.load(db, 99)[0]) == 5


def test_build_uses_only_the_selected_games(db):
    tables = report.build(db, 2)
    assert int(tables["by_color"]["games"].sum()) == 2
    assert int(tables["by_color"]["blunders"].sum()) == 2
    assert int(tables["phases"]["moves"].sum()) == 6


def test_patterns_rows_follow_the_same_selection(db):
    assert {row["game_id"] for row in patterns.load_rows(db, 2)} == {"g4", "g3"}
    assert len(patterns.load_rows(db)) == 15


def pgn_game(link, white="me", black="them", date="2026.01.04", time="10:00:00"):
    headers = chess.pgn.Headers(White=white, Black=black, UTCDate=date, UTCTime=time, Link=link)
    return headers, "1. e4 e5 *"


def relink_db(tmp_path, ids):
    conn = connect(tmp_path / "relink.db")
    for gid in ids:
        conn.execute(
            "INSERT INTO games (id, url, white, black, played_at) VALUES (?, ?, 'me', 'them', '2026-01-04 10:00:00')",
            (gid, gid),
        )
        conn.execute("INSERT INTO moves (game_id, ply, uci) VALUES (?, 1, 'e2e4')", (gid,))
    conn.commit()
    return conn


def test_relink_moves_analysis_to_the_new_link(tmp_path):
    conn = relink_db(tmp_path, ["old-link"])
    assert relink(conn, [pgn_game("new-link")]) == 1
    assert conn.execute("SELECT id, url FROM games").fetchall() == [("new-link", "new-link")]
    assert conn.execute("SELECT game_id FROM moves").fetchall() == [("new-link",)]
    assert relink(conn, [pgn_game("new-link")]) == 0


def test_relink_drops_a_copy_analysed_under_both_links(tmp_path):
    conn = relink_db(tmp_path, ["old-link", "new-link"])
    assert relink(conn, [pgn_game("new-link")]) == 1
    assert conn.execute("SELECT id FROM games").fetchall() == [("new-link",)]
    assert conn.execute("SELECT game_id FROM moves").fetchall() == [("new-link",)]


def test_relink_leaves_other_games_alone(tmp_path):
    conn = relink_db(tmp_path, ["old-link"])
    assert relink(conn, [pgn_game("other", time="10:00:01"), pgn_game("another", black="someone else")]) == 0
    assert conn.execute("SELECT id FROM games").fetchall() == [("old-link",)]
