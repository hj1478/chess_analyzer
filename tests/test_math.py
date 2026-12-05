"""Win probability, classification and accuracy maths (no engine needed)."""

import pytest

import sqlite3

from analyze import (
    SCHEMA,
    Thresholds,
    classify,
    game_accuracy,
    move_accuracy,
    opening_name,
    parse_time_control,
    reclassify,
    win_prob,
)


# Reference values of Lichess's formula, computed independently of analyze.py.
@pytest.mark.parametrize(
    "cp, expected",
    [(0, 50.0), (100, 59.1026), (300, 75.1126), (-300, 24.8874), (500, 86.3072), (1000, 97.5447)],
)
def test_win_prob_known_values(cp, expected):
    assert win_prob(cp) == pytest.approx(expected, abs=1e-3)


def test_win_prob_is_symmetric_and_monotonic():
    for cp in (1, 50, 250, 900, 5000):
        assert win_prob(cp) + win_prob(-cp) == pytest.approx(100)
    values = [win_prob(cp) for cp in range(-2000, 2001, 100)]
    assert values == sorted(values)


def test_win_prob_of_mate_scores():
    assert win_prob(10000) == pytest.approx(100, abs=1e-6)
    assert win_prob(-10000) == pytest.approx(0, abs=1e-6)


@pytest.mark.parametrize(
    "drop, label",
    [
        (0, "Best"),
        (-3, "Best"),
        (0.5, "Excellent"),
        (1.99, "Excellent"),
        (2, "Good"),
        (4.99, "Good"),
        (5, "Inaccuracy"),
        (9.99, "Inaccuracy"),
        (10, "Mistake"),
        (14.99, "Mistake"),
        (15, "Blunder"),
        (80, "Blunder"),
    ],
)
def test_classify_thresholds(drop, label):
    assert classify(drop) == label


def test_engine_first_choice_is_always_best():
    assert classify(12, is_best=True) == "Best"


def test_custom_thresholds():
    lenient = Thresholds(blunder=20)
    assert classify(17, t=lenient) == "Mistake"
    assert classify(20, t=lenient) == "Blunder"
    with pytest.raises(ValueError):
        Thresholds(mistake=25, blunder=20)


def test_reclassify_relabels_stored_moves():
    conn = sqlite3.connect(":memory:")
    conn.executescript(SCHEMA)
    conn.execute("INSERT INTO games (id) VALUES ('g')")
    drops = [(1, "e2e4", "e2e4", 17.0), (2, "a7a6", "e7e5", 17.0), (3, "g1f3", "d2d4", 22.0), (4, "h7h6", "g8f6", 0.0)]
    for ply, uci, best, drop in drops:
        conn.execute(
            "INSERT INTO moves (game_id, ply, uci, best_move, win_drop, classification) VALUES ('g', ?, ?, ?, ?, ?)",
            (ply, uci, best, drop, classify(drop, uci == best)),
        )
    labels = lambda: [r[0] for r in conn.execute("SELECT classification FROM moves ORDER BY ply")]
    assert labels() == ["Best", "Blunder", "Blunder", "Best"]
    assert reclassify(conn, Thresholds(blunder=20)) == 1
    assert labels() == ["Best", "Mistake", "Blunder", "Best"]
    assert reclassify(conn, Thresholds(blunder=20)) == 0


@pytest.mark.parametrize(
    "before, after, label",
    [
        (0, -50, "Good"),  # 4.6 points
        (0, -100, "Inaccuracy"),  # 9.1 points
        (0, -150, "Mistake"),  # 13.5 points
        (0, -300, "Blunder"),  # 25.1 points
        (800, 500, "Inaccuracy"),  # 300 cp, but only 8.7 points: still winning
        (1500, 1000, "Good"),  # 500 cp, but 2.1 points: both are winning
        (10000, 300, "Blunder"),  # threw away a forced mate
        (-500, -10000, "Mistake"),  # 13.7 points: was already lost
    ],
)
def test_classify_from_evals(before, after, label):
    assert classify(win_prob(before) - win_prob(after)) == label


@pytest.mark.parametrize("drop, expected", [(5, 80.8153), (10, 64.5798), (20, 41.0168), (50, 9.5278)])
def test_move_accuracy_known_values(drop, expected):
    assert move_accuracy(60, 60 - drop) == pytest.approx(expected, abs=1e-3)


def test_move_accuracy_bounds():
    assert move_accuracy(50, 50) == 100
    assert move_accuracy(40, 70) == 100
    assert move_accuracy(100, 0) == 0


def test_game_accuracy_perfect_game():
    assert game_accuracy([50, 50, 50, 50, 50], i_move_first=True) == (100, 100)


def test_game_accuracy_hand_computed():
    # I move first and lose 20 points on move one, then play a perfect move.
    # Windows of two positions give volatility weights 10, 0.5, 0.5, 0.5, so:
    #   weighted mean = (41.0168 * 10 + 100 * 0.5) / 10.5 = 43.8255
    #   harmonic mean = 2 / (1 / 41.0168 + 1 / 100)       = 58.1729
    mine, theirs = game_accuracy([50, 30, 30, 30, 30], i_move_first=True)
    assert mine == pytest.approx((43.8255 + 58.1729) / 2, abs=1e-3)
    assert theirs == 100


def test_game_accuracy_swaps_with_the_side_to_move():
    wins = [50, 30, 30, 30, 30]
    mirrored = [100 - w for w in wins]
    mine, theirs = game_accuracy(wins, i_move_first=True)
    assert game_accuracy(mirrored, i_move_first=False) == pytest.approx((theirs, mine))


def test_game_accuracy_without_moves():
    assert game_accuracy([50], i_move_first=True) == (None, None)


@pytest.mark.parametrize(
    "tc, expected",
    [
        ("60", ("bullet", 60, 0)),
        ("120+1", ("bullet", 120, 1)),
        ("180", ("blitz", 180, 0)),
        ("300+5", ("blitz", 300, 5)),
        ("600", ("rapid", 600, 0)),
        ("1/86400", ("daily", None, None)),
        ("-", (None, None, None)),
    ],
)
def test_parse_time_control(tc, expected):
    assert parse_time_control(tc) == expected


@pytest.mark.parametrize(
    "slug, name",
    [
        ("Pirc-Defense", "Pirc Defense"),
        ("Sicilian-Defense-Open-Najdorf-Variation-6.Be3-e5", "Sicilian Defense Open Najdorf Variation"),
        ("Nimzowitsch-Larsen-Attack-Indian-Variation...3.g3-Bg7", "Nimzowitsch Larsen Attack Indian Variation"),
    ],
)
def test_opening_name_from_chess_com_url(slug, name):
    assert opening_name({"ECOUrl": f"https://www.chess.com/openings/{slug}"}) == name
