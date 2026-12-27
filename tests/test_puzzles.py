import json
from pathlib import Path

import chess
import pytest

import build_site

WEB = Path(build_site.__file__).parent / "web"
# White mates with Ra8; the game went Kf1 instead.
BACK_RANK = {
    "game_id": "g",
    "ply": 40,
    "mine": 1,
    "fen": "6k1/5ppp/8/8/8/8/8/R5K1 w - - 0 1",
    "move_number": 21,
    "color": "white",
    "san": "Kf1",
    "uci": "g1f1",
    "best_move_san": "Ra8#",
    "best_line": "a1a8",
    "refutation": "h7h6",
    "mate_before": 1,
    "mate_after": None,
    "eval_before": 10000,
    "eval_after": 500,
    "win_before": 100.0,
    "win_after": 90.0,
    "classification": "Good",
}


def test_a_missed_checkmate_is_a_puzzle_even_when_not_a_blunder():
    puzzle = build_site.own_puzzle(BACK_RANK, {})
    assert puzzle["line"] == ["a1a8"] and puzzle["mate"] == 1 and puzzle["motif"] == "missed_mate"


def test_other_moves_are_not_puzzles():
    assert build_site.own_puzzle({**BACK_RANK, "mate_after": 1}, {}) is None  # still mating
    assert build_site.own_puzzle({**BACK_RANK, "mate_before": None}, {}) is None  # nothing lost
    assert build_site.own_puzzle({**BACK_RANK, "uci": "a1a8", "san": "Ra8#"}, {}) is None  # found it
    assert build_site.own_puzzle({**BACK_RANK, "best_line": ""}, {}) is None


@pytest.mark.parametrize("level", ["easy", "medium", "hard", "expert"])
def test_general_puzzles_can_be_played(level):
    themes = json.loads((WEB / "puzzles" / "themes.json").read_text())
    puzzles = json.loads((WEB / "puzzles" / f"{level}.json").read_text())
    assert len(puzzles) > 500 and len({p["id"] for p in puzzles}) == len(puzzles)
    for puzzle in puzzles:
        board = chess.Board(puzzle["fen"])
        assert len(puzzle["line"]) % 2 == 1  # I make the first move and the last
        for uci in puzzle["line"]:
            board.push(board.parse_uci(uci))  # raises if it is not legal
        if any(themes[i].startswith("Checkmate in") for i in puzzle["themes"]):
            assert board.is_checkmate()


def test_every_script_of_the_page_has_an_address():
    files = {file.stem for file in WEB.glob("*.js")} | {"board"}
    assert files == {*build_site.MODULES, "site"}
