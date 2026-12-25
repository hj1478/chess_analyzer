"""Trendlines, accuracy bands, lessons and practice positions."""

import random

import chess
import pytest

import lessons
from lessons import Exercise


def row(game, ply, fen, uci, best, drop=30.0, refutation="", played_at="2026-01-01 10:00:00", **extra):
    board = chess.Board(fen)
    base = {
        "game_id": game, "ply": ply, "move_number": board.fullmove_number,
        "color": "white" if board.turn else "black", "san": board.san(chess.Move.from_uci(uci)), "uci": uci,
        "fen": fen, "chess960": 0, "url": f"https://example.test/{game}", "my_result": "win", "played_at": played_at,
        "eval_before": 0, "eval_after": -300, "mate_before": None, "mate_after": None,
        "best_move": best, "best_move_san": board.san(chess.Move.from_uci(best)), "best_line": best,
        "refutation_line": refutation, "win_before": 50.0, "win_after": 50.0 - drop, "win_drop": drop,
        "classification": "Blunder" if drop >= 20 else "Mistake" if drop >= 10 else "Inaccuracy" if drop >= 5 else "Good",
    }  # fmt: skip
    return {**base, **extra}


# ---- trends


def test_trend_of_a_straight_line():
    line = lessons.trend([50 + 0.1 * i for i in range(101)])
    assert (line.start, line.end, line.per_100) == pytest.approx((50, 60, 10))
    assert line.clear


def test_trend_ignores_noise_without_direction():
    rng = random.Random(1)
    assert not lessons.trend([68 + rng.gauss(0, 18) for _ in range(300)]).clear


def test_trend_finds_a_real_change_in_noise():
    rng = random.Random(1)
    line = lessons.trend([60 + 0.05 * i + rng.gauss(0, 18) for i in range(400)])
    assert line.clear and line.per_100 > 0


def test_trend_needs_enough_games():
    assert lessons.trend([1.0] * (lessons.MIN_TREND_GAMES - 1)) is None


def test_flat_values_have_no_trend():
    assert not lessons.trend([0.0] * 50).clear


def test_moving_average():
    assert lessons.moving_average([1, 2, 3, 4], 2) == [None, 1.5, 2.5, 3.5]


def test_rating_change_uses_both_ends():
    assert lessons.rating_change([300] * 20 + [350] * 5 + [400] * 20) == (300, 400)
    assert lessons.rating_change([300] * 39) is None
    assert lessons.rating_change([1, 2, 3, 4], window=2) == (1.5, 3.5)


# ---- accuracy


def test_accuracy_bands_cover_every_game_once():
    bands = lessons.accuracy_bands([(0, False), (49.9, True), (50, True), (89.9, True), (90, True), (100, False)])
    assert sum(b["games"] for b in bands) == 6
    assert (bands[0]["band"], bands[0]["games"], bands[0]["won_pct"]) == ("under 50", 2, 50)
    assert (bands[-1]["band"], bands[-1]["games"]) == ("90 or more", 2)
    assert bands[2]["won_pct"] is None


def test_better_than():
    assert lessons.better_than(70, [50, 60, 70, 80]) == 50


# ---- lessons

# White's queen on d1 can go to d5, where the e6 pawn takes it, or stay safe.
QUEEN = "4k3/8/4p3/8/8/8/8/3QK3 w - - 0 20"
# Black's rook attacks the knight on d4, which only the queen protects.
KNIGHT = "3rk3/8/8/8/3N4/8/8/3QK3 w - - 0 20"


def test_moved_into_danger_or_left_behind():
    assert lessons.moved_into_danger(row("g", 39, QUEEN, "d1d5", "d1d2", refutation="e6d5"))
    assert not lessons.moved_into_danger(row("g", 39, KNIGHT, "d1a4", "d4f3", refutation="d8d4"))
    assert lessons.moved_into_danger(row("g", 39, QUEEN, "d1d5", "d1d2")) is None


def test_lessons_are_built_from_my_repeated_mistakes():
    ids = [f"g{i}" for i in range(8)]
    rows = [row(gid, 39, QUEEN, "d1d5", "d1d2", 40, "e6d5") for gid in ids[:7]]
    (lesson,) = lessons.tactical_lessons(rows, ids)
    assert (lesson.motif, lesson.count, lesson.cost) == ("hung_piece", 7, 280)
    assert len(lesson.exercises) == lessons.EXERCISES
    assert lesson.exercises[0].url.endswith("g6")  # newest first
    assert lesson.exercises[0].detail == "exd5 wins the queen"
    assert lesson.trend is None  # too few games


def test_a_mistake_made_twice_is_not_a_lesson():
    ids = ["a", "b"]
    assert lessons.tactical_lessons([row(g, 39, QUEEN, "d1d5", "d1d2", 40, "e6d5") for g in ids], ids) == []


def test_every_lesson_has_a_text_for_its_motif():
    import patterns

    assert set(lessons.LESSONS) == set(patterns.MOTIFS) - {"lost_endgame"}


AFTER_E4_D5 = "rnbqkbnr/ppp1pppp/8/3p4/4P3/8/PPPP1PPP/RNBQKBNR w KQkq - 0 2"


def test_repeated_opening_slip():
    rows = [row(f"g{i}", 3, AFTER_E4_D5, "g1f3", "e4d5", 16, played_at=f"2026-01-0{i} 10:00:00") for i in (1, 2, 3)]
    rows.append(row("g4", 3, AFTER_E4_D5, "e4d5", "e4d5", 0))
    (slip,) = lessons.opening_slips(rows, {f"g{i}": ["e4", "d5", "Nf3"] for i in (1, 2, 3)})
    assert (slip.line, slip.seen, slip.times, slip.average_cost) == ("1. e4 d5", 4, 3, 16)
    assert (slip.exercise.played, slip.exercise.best, slip.last_played[:10]) == ("Nf3", "exd5", "2026-01-03")


def test_rare_or_cheap_opening_moves_are_not_slips():
    sans = {f"g{i}": ["e4", "d5", "Nf3"] for i in range(5)}
    assert lessons.opening_slips([row(f"g{i}", 3, AFTER_E4_D5, "g1f3", "e4d5", 16) for i in range(2)], sans) == []
    assert lessons.opening_slips([row(f"g{i}", 3, AFTER_E4_D5, "g1f3", "e4d5", 3) for i in range(5)], sans) == []


def test_opening_line():
    assert lessons.opening_line([]) == ""
    assert lessons.opening_line(["e4", "e5", "Nf3"]) == "1. e4 e5 2. Nf3"


# ---- practice


def exercise(fen, played, best):
    board = chess.Board(fen)
    san = lambda uci: board.san(chess.Move.from_uci(uci))  # noqa: E731
    return Exercise(fen, False, "white", san(played), played, san(best), best, 50, 20, "20.", None, None)


def test_check_guess():
    ex = exercise("6k1/5ppp/8/8/8/8/5PPP/R2Q2K1 w - - 0 20", "a1a2", "a1a8")
    assert lessons.check_guess(ex, "Ra8+" if "Ra8+" in lessons.legal_choices(ex.fen) else "Ra8#") == "best"
    assert lessons.check_guess(ex, "Qd8#") == "mate"
    assert lessons.check_guess(ex, "Ra2") == "played"
    assert lessons.check_guess(ex, "h3") == "other"


def test_legal_choices_in_words():
    start = lessons.legal_choices(chess.STARTING_FEN)
    assert len(start) == 20
    assert start["Nf3"] == "Knight g1 to f3"
    assert lessons.legal_choices(AFTER_E4_D5)["exd5"] == "Pawn e4 takes d5"
    castle = lessons.legal_choices("4k3/P7/8/8/8/8/8/4K2R w K - 0 1")
    assert castle["O-O"] == "Castle kingside"
    assert castle["a8=Q+"] == "Pawn a7 to a8, promoting to a queen"
