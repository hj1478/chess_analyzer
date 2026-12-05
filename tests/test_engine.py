"""End-to-end checks on known positions. Skipped when Stockfish is not installed.

The engine is looked up in $STOCKFISH_PATH, then config.toml, then on PATH.
"""

import os
import shutil
from pathlib import Path

import chess
import chess.engine
import pytest

import analyze
from patterns import tag_move

LIMIT = chess.engine.Limit(depth=10)


def stockfish_path():
    candidates = [os.environ.get("STOCKFISH_PATH")]
    config = Path(__file__).resolve().parent.parent / "config.toml"
    if config.exists():
        candidates.append(analyze.load_config(config).engine_path)
    candidates += ["stockfish", "/usr/games/stockfish"]
    for candidate in candidates:
        if candidate and shutil.which(candidate):
            return shutil.which(candidate)
    return None


@pytest.fixture(scope="module")
def engine():
    path = stockfish_path()
    if path is None:
        pytest.skip("Stockfish not found (set STOCKFISH_PATH)")
    engine = analyze.open_engine(analyze.Config(engine_path=path, hash_mb=16))
    yield engine
    engine.quit()


def test_mate_in_one_is_plus_10000(engine):
    board = chess.Board("6k1/5ppp/8/8/8/8/8/R3K3 w - - 0 1")
    result = analyze.evaluate(engine, board, LIMIT, object())
    assert (result.cp, result.mate) == (10000, 1)
    assert result.pv[0] == chess.Move.from_uci("a1a8")
    assert result.pov(chess.BLACK) == (-10000, -1)


def test_finished_positions_need_no_engine():
    mated = chess.Board("R5k1/5ppp/8/8/8/8/8/4K3 b - - 1 1")
    assert analyze.evaluate(None, mated, LIMIT, object()).cp == 10000  # White has mated
    stalemate = chess.Board("7k/5Q2/6K1/8/8/8/8/8 b - - 0 1")
    assert analyze.evaluate(None, stalemate, LIMIT, object()).cp == 0


SCHOLARS_MATE = """[White "attacker"]
[Black "victim"]
[Result "1-0"]
[TimeControl "180+2"]
[Link "https://example.test/scholars-mate"]

1. e4 {[%clk 0:03:00]} e5 {[%clk 0:02:59]} 2. Bc4 Nc6 3. Qh5 Nf6 {[%clk 0:02:41.5]} 4. Qxf7# 1-0
"""


def test_scholars_mate_from_the_losing_side(engine):
    game, moves = analyze.analyze_game(engine, SCHOLARS_MATE, "Victim", LIMIT)
    assert (game["my_color"], game["my_result"], game["score"]) == ("black", "loss", 0.0)
    assert (game["time_class"], game["plies"], game["id"]) == ("blitz", 7, "https://example.test/scholars-mate")
    assert [m["mine"] for m in moves] == [0, 1, 0, 1, 0, 1, 0]

    blunder = moves[5]  # 3... Nf6??
    assert (blunder["san"], blunder["classification"]) == ("Nf6", "Blunder")
    assert blunder["best_move_san"] != "Nf6"
    assert blunder["eval_before"] == blunder["best_eval"] > -300
    assert (blunder["eval_after"], blunder["mate_after"]) == (-10000, -1)
    assert blunder["refutation_line"] == "h5f7"
    assert blunder["win_after"] == pytest.approx(0, abs=0.01)
    assert blunder["clock"] == pytest.approx(161.5)
    assert tag_move({**blunder, "chess960": 0}) == ("allowed_mate", "allows mate in 1")

    mate = moves[6]  # 4. Qxf7#, the opponent's move, still scored from my side
    assert (mate["classification"], mate["eval_after"], mate["mate_after"]) == ("Best", -10000, 0)
    assert game["accuracy"] < game["opponent_accuracy"]


def test_scholars_mate_from_the_winning_side(engine):
    game, moves = analyze.analyze_game(engine, SCHOLARS_MATE, "attacker", LIMIT)
    assert (game["my_color"], game["my_result"]) == ("white", "win")
    final = moves[6]
    assert (final["mine"], final["classification"], final["eval_after"]) == (1, "Best", 10000)
    assert (final["mate_before"], final["mate_after"]) == (1, 0)


QUEEN_BLUNDER = """[White "me"]
[Black "them"]
[Result "0-1"]

1. e4 e5 2. Qh5 Nc6 3. Qxe5+ Nxe5 0-1
"""


def test_hanging_the_queen_is_a_blunder(engine):
    game, moves = analyze.analyze_game(engine, QUEEN_BLUNDER, "me", LIMIT)
    blunder = moves[4]
    assert (blunder["san"], blunder["mine"], blunder["classification"]) == ("Qxe5+", 1, "Blunder")
    assert blunder["eval_after"] < -500 and blunder["win_drop"] > 30
    assert blunder["refutation_line"].startswith("c6e5")
    assert tag_move({**blunder, "chess960": 0})[0] == "hung_piece"
    assert moves[5]["classification"] == "Best"  # ...Nxe5 is the only good move
    assert game["accuracy"] < 70


def test_other_players_game_is_rejected(engine):
    with pytest.raises(ValueError):
        analyze.analyze_game(engine, QUEEN_BLUNDER, "somebody-else", LIMIT)
