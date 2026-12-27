"""The openings on the site: every line is legal, and the numbers in both files agree."""

import json
from functools import cache

import chess
import pytest

import build_site

FOLDER = build_site.WEB / "openings"


@cache
def data(name):
    return json.loads((FOLDER / f"{name}.json").read_text(encoding="utf-8"))


def test_every_named_opening_can_be_played_and_ends_where_it_says():
    tree, openings = data("tree"), data("index")["openings"]
    assert len(openings) > 3600 and len({row[0] for row in openings}) > 3100
    for name, eco, line, sans, end, side, played in openings:
        board, at = chess.Board(), 0
        for uci in line.split():
            assert chess.Move.from_uci(uci) in board.legal_moves, name
            board.push_uci(uci)
            at = next(move[1] for move in tree[at][3] if move[0] == uci)
        assert at == end and side == board.turn and played == tree[end][2], name
        assert sans == chess.Board().variation_san(chess.Move.from_uci(uci) for uci in line.split()), name


def test_moves_shown_are_legal_and_never_add_up_to_more_than_all_games():
    tree, place = data("tree"), build_site.opening_positions()
    assert sorted(place.values()) == list(range(len(tree)))  # every position can be reached
    for epd, i in place.items():
        board, (win, best, total, choices) = chess.Board(epd + " 0 1"), tree[i]
        legal = {move.uci() for move in board.legal_moves}
        assert 0 <= win <= 100 and (best in legal or not legal)
        assert len({c[0] for c in choices}) == len(choices) and {c[0] for c in choices} <= legal
        for level in range(4):
            assert sum(c[2][level] for c in choices) <= total[level]
        for uci, to, _, after, answer in choices:
            assert 0 <= after <= 100
            board.push_uci(uci)
            assert answer is None if board.is_game_over() else chess.Move.from_uci(answer) in board.legal_moves
            board.pop()


def test_nothing_but_real_opening_names_has_an_idea():
    families = {row[0].split(":")[0].split(",")[0] for row in data("index")["openings"]}
    assert set(data("ideas")) <= families


@pytest.mark.parametrize("move, share", [("e2e4", 0.5), ("d2d4", 0.15)])
def test_the_usual_first_moves_are_the_most_played(move, share):
    _, _, total, choices = data("tree")[0]
    assert sum(next(c[2] for c in choices if c[0] == move)) > share * sum(total)
