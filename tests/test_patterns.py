"""Motif detectors on known positions (no engine needed)."""

import chess

from patterns import (
    balance,
    captured_piece,
    find_patterns,
    fork_targets,
    material_won,
    new_pins,
    parse_line,
    tag_move,
)


def line(board, *sans):
    """Moves of a SAN variation from `board`."""
    scratch, moves = board.copy(), []
    for san in sans:
        moves.append(scratch.push_san(san))
    return moves


def row(fen, san, refutation="", best="", **extra):
    """A moves-table row for playing `san` in `fen`; lines are given in SAN."""
    board = chess.Board(fen)
    move = board.parse_san(san)
    after = board.copy()
    after.push(move)
    base = {
        "game_id": "g1",
        "url": "https://example.test/g1",
        "chess960": 0,
        "my_result": "loss",
        "fen": fen,
        "uci": move.uci(),
        "san": san,
        "color": "white" if board.turn else "black",
        "move_number": board.fullmove_number,
        "classification": "Blunder",
        "eval_before": 0,
        "eval_after": -400,
        "mate_before": None,
        "mate_after": None,
        "best_move_san": best.split()[0] if best else None,
        "best_line": " ".join(m.uci() for m in line(board, *best.split())),
        "refutation_line": " ".join(m.uci() for m in line(after, *refutation.split())),
        "win_drop": 30.0,
    }
    return {**base, **extra}


def test_balance():
    assert balance(chess.Board(), chess.WHITE) == 0
    board = chess.Board("4k3/8/8/8/8/8/8/R3K3 w - - 0 1")
    assert balance(board, chess.WHITE) == 5
    assert balance(board, chess.BLACK) == -5


def test_parse_line_stops_at_an_illegal_move():
    assert [m.uci() for m in parse_line(chess.Board(), "e2e4 e7e5 e4e5 g1f3")] == ["e2e4", "e7e5"]


def test_material_won_ignores_an_even_trade():
    # Queens come off: nothing is won.
    board = chess.Board("3qk3/8/8/8/8/8/8/3QK3 w - - 0 1")
    assert material_won(board, line(board, "Qxd8+", "Kxd8")) == 0


def test_capturing_a_loose_knight_wins_a_piece():
    board = chess.Board("4k3/8/8/4n3/8/8/8/4RK2 w - - 0 1")
    moves = line(board, "Rxe5+", "Kd7")
    assert material_won(board, moves) == 3
    assert captured_piece(board, moves).piece_type == chess.KNIGHT


def test_capturing_a_defended_knight_with_a_rook_wins_nothing():
    board = chess.Board("4k3/8/3p4/4n3/8/8/8/4RK2 w - - 0 1")
    assert captured_piece(board, line(board, "Rxe5+", "dxe5")) is None


def test_knight_fork_of_king_and_rook():
    board = chess.Board("r3k3/8/8/3N4/8/8/8/4K3 w - - 0 1")
    assert sorted(fork_targets(board, board.parse_san("Nc7+"))) == [chess.A8, chess.E8]


def test_attacking_one_piece_is_not_a_fork():
    board = chess.Board("r3k3/8/8/3N4/8/8/8/4K3 w - - 0 1")
    assert fork_targets(board, board.parse_san("Nb6")) == []


def test_queen_attacking_two_defended_pieces_is_not_a_fork():
    # Pawns defend the rook and the bishop, so the queen threatens neither.
    board = chess.Board("k7/8/8/p5p1/1r3b2/8/8/3QK3 w - - 0 1")
    assert fork_targets(board, board.parse_san("Qd4")) == []
    # Take the pawns away and the same move is a fork.
    loose = chess.Board("k7/8/8/8/1r3b2/8/8/3QK3 w - - 0 1")
    assert sorted(fork_targets(loose, loose.parse_san("Qd4"))) == [chess.B4, chess.F4]


def test_pin_to_the_king():
    board = chess.Board("4k3/8/8/8/4n3/8/8/R4K2 w - - 0 1")
    assert new_pins(board, board.parse_san("Re1")) == [chess.E4]


def test_pin_to_the_queen():
    board = chess.Board("3qk3/8/5n2/8/8/8/8/2B1K3 w - - 0 1")
    assert new_pins(board, board.parse_san("Bg5")) == [chess.F6]


def test_no_pin_without_a_bigger_piece_behind():
    board = chess.Board("4k3/3p4/5n2/8/8/8/8/2B1K3 w - - 0 1")
    assert new_pins(board, board.parse_san("Bg5")) == []


# 1. e4 e5 2. Qh5 Nc6 3. Qxe5+?? walks the queen into the knight.
QUEEN_HANG = "r1bqkbnr/pppp1ppp/2n5/4p2Q/4P3/8/PPPP1PPP/RNB1KBNR w KQkq - 2 3"


def test_tag_hung_piece():
    motif, detail = tag_move(row(QUEEN_HANG, "Qxe5+", refutation="Nxe5", best="Nf3"))
    assert motif == "hung_piece"
    assert "queen" in detail


def test_tag_allowed_fork():
    # Black plays ...Ra8?? and Nc7+ forks king and rook.
    fen = "1r2k3/8/8/3N4/8/8/8/4K3 b - - 0 1"
    motif, detail = tag_move(row(fen, "Ra8", refutation="Nc7+ Kd7 Nxa8", best="Rb1+"))
    assert motif == "allowed_fork"
    assert "forks" in detail


def test_tag_missed_fork():
    fen = "r3k3/8/8/3N4/8/8/8/4K3 w - - 0 1"
    assert tag_move(row(fen, "Kd2", refutation="Ra2+", best="Nc7+ Kd7 Nxa8"))[0] == "missed_fork"


def test_tag_missed_capture():
    fen = "4k3/8/8/4n3/8/8/8/4RK2 w - - 0 1"
    assert tag_move(row(fen, "Kg2", refutation="Kd7", best="Rxe5+ Kd7"))[0] == "missed_capture"


def test_tag_allowed_pin():
    # ...Ne4?? steps onto the open e-file in front of the queen: Re1 pins it and wins it.
    fen = "4q1k1/8/3p1n2/8/8/8/3P4/R5K1 b - - 0 1"
    tagged = tag_move(row(fen, "Ne4", refutation="Re1 d5 d3 Kf7 dxe4 dxe4", best="Qe2"))
    assert tagged is not None and tagged[0] == "allowed_pin"


def test_tag_missed_mate_even_when_not_a_blunder():
    fen = "6k1/5ppp/8/8/8/8/8/R3K3 w - - 0 1"
    quiet = row(fen, "Ke2", best="Ra8#", classification="Good", mate_before=1, eval_before=10000, eval_after=900)
    assert tag_move(quiet) == ("missed_mate", "missed mate in 1 (Ra8#)")


def test_long_missed_mate_only_counts_for_blunders():
    fen = "6k1/5ppp/8/8/8/8/8/R3K3 w - - 0 1"
    quiet = row(fen, "Ke2", best="Ra8#", classification="Good", mate_before=7, eval_before=10000, eval_after=900)
    assert tag_move(quiet) is None
    assert tag_move({**quiet, "classification": "Blunder"})[0] == "missed_mate"


def test_delivering_mate_is_not_a_missed_mate():
    fen = "6k1/5ppp/8/8/8/8/8/R3K3 w - - 0 1"
    mate = row(fen, "Ra8#", best="Ra8#", classification="Best", mate_before=1, mate_after=0, eval_before=10000, eval_after=10000)
    assert tag_move(mate) is None


def test_tag_allowed_mate():
    # 1. e4 e5 2. Bc4 Nc6 3. Qh5 Nf6?? 4. Qxf7#
    fen = "r1bqkbnr/pppp1ppp/2n5/4p2Q/2B1P3/8/PPPP1PPP/RNB1K1NR b KQkq - 3 3"
    blunder = row(fen, "Nf6", refutation="Qxf7#", best="g6", mate_after=-1, eval_after=-10000)
    assert tag_move(blunder) == ("allowed_mate", "allows mate in 1")


def test_quiet_blunder_has_no_motif():
    assert tag_move(row(chess.STARTING_FEN, "f3", refutation="e5 Nc3", best="e4 e5")) is None


def test_lost_endgame_is_counted_once_per_game():
    fen = "8/8/4k3/8/8/4K3/4P3/8 w - - 0 45"
    rows = [
        row(fen, "Kd4", classification="Good", eval_before=250, move_number=45),
        row(fen, "Kd4", classification="Good", eval_before=-20, move_number=52),
        row(fen, "Kd4", classification="Good", eval_before=-600, move_number=60),
    ]
    findings, blunders, matched = find_patterns(rows)
    assert [(f.motif, f.move_number) for f in findings] == [("lost_endgame", 52)]
    assert "drawn" in findings[0].detail
    assert (blunders, matched) == (0, 0)
    assert find_patterns([{**r, "my_result": "win"} for r in rows])[0] == []


def test_even_trade_is_not_a_hung_piece():
    # Bxc6 takes a knight and bxc6 takes the bishop back: nothing was hung.
    fen = "r1bqkbnr/pppp1ppp/2n5/1B2p3/4P3/5N2/PPPP1PPP/RNBQK2R w KQkq - 0 4"
    tagged = tag_move(row(fen, "Bxc6", refutation="bxc6"))
    assert tagged is None or tagged[0] != "hung_piece"


def test_giving_a_piece_for_a_pawn_is_a_hung_piece():
    # Nxe5 wins a pawn, but the knight on c6 takes back.
    fen = "r1bqkbnr/pppp1ppp/2n5/4p3/4P3/5N2/PPPP1PPP/RNBQKB1R w KQkq - 2 3"
    assert tag_move(row(fen, "Nxe5", refutation="Nxe5"))[0] == "hung_piece"
