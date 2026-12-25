#!/usr/bin/env python3
"""Find the tactical motifs that recur in my blunders.

    python patterns.py                # top 5 recurring mistakes
    python patterns.py --top 8 --examples 5 --include-mistakes
    python patterns.py --last 50      # my 50 most recent games only

Reads data/analysis.db. Every blunder gets at most one tactical motif, checked
in the order of MOTIFS below, from the engine lines stored by analyze.py:
the refutation (the opponent's best play after my move) and the best line (what
I should have played). "Lost a drawn or won endgame" is counted per game on top.
These are heuristics over short engine lines, not proofs.
"""

from __future__ import annotations

import argparse
import sqlite3
import sys
from dataclasses import dataclass
from pathlib import Path

import chess
from rich.console import Console
from rich.table import Table

MATE_CP = 10000
VALUES = {chess.PAWN: 1, chess.KNIGHT: 3, chess.BISHOP: 3, chess.ROOK: 5, chess.QUEEN: 9, chess.KING: 0}
NAMES = {chess.PAWN: "pawn", chess.KNIGHT: "knight", chess.BISHOP: "bishop", chess.ROOK: "rook", chess.QUEEN: "queen"}
MATERIAL_PLIES = 6  # how far into an engine line material is counted
MIN_MATERIAL = 2  # points a line must win to count (2 = the exchange, or a piece for a pawn)
QUICK_MATE = 3  # a missed mate this short counts even if the move was not a blunder
ENDGAME_MOVE = 40
HOLDABLE_CP = -100  # at or above this the position was still drawn or better
WON_CP = 200

# Tactical motifs in the order they are tested; the first match wins.
MOTIFS = {
    "allowed_mate": "Walked into a forced mate",
    "missed_mate": "Missed a forced mate",
    "hung_piece": "Hung a piece",
    "allowed_fork": "Walked into a fork",
    "allowed_pin": "Walked into a pin",
    "missed_capture": "Missed a free piece",
    "missed_fork": "Missed a fork",
    "missed_pin": "Missed a pin",
    "lost_endgame": f"Lost an endgame that was drawn or won at move {ENDGAME_MOVE}+",
}

console = Console()


# ------------------------------------------------------- board-level checks


def balance(board: chess.Board, color: chess.Color) -> int:
    """Material of `color` minus the opponent's, in pawns."""
    total = 0
    for piece_type, value in VALUES.items():
        total += value * (len(board.pieces(piece_type, color)) - len(board.pieces(piece_type, not color)))
    return total


def parse_line(board: chess.Board, line: str | None) -> list[chess.Move]:
    """The legal prefix of a space-separated UCI line."""
    moves, scratch = [], board.copy(stack=False)
    for uci in (line or "").split():
        try:
            move = scratch.parse_uci(uci)
        except ValueError:
            break
        moves.append(move)
        scratch.push(move)
    return moves


def material_won(board: chess.Board, line: list[chess.Move], plies: int = MATERIAL_PLIES) -> int:
    """Material the side to move wins over the first `plies` of `line`.

    Counted after the defender's replies (even plies) so a half-finished
    exchange is not mistaken for a win, or at the end of a shorter line.
    """
    side, scratch = board.turn, board.copy(stack=False)
    start = end = balance(scratch, side)
    window = line[:plies]
    for i, move in enumerate(window, 1):
        scratch.push(move)
        if i % 2 == 0 or i == len(window):
            end = balance(scratch, side)
    return end - start


def captured_piece(board: chess.Board, line: list[chess.Move]) -> chess.Piece | None:
    """The piece (not pawn) that `line` wins by capturing it on its first move."""
    if not line:
        return None
    victim = board.piece_at(line[0].to_square)
    if victim is None or victim.color == board.turn or victim.piece_type in (chess.PAWN, chess.KING):
        return None
    return victim if material_won(board, line) >= MIN_MATERIAL else None


def fork_targets(board: chess.Board, move: chess.Move) -> list[chess.Square]:
    """Enemy pieces the moved piece attacks at once, if there are at least two.

    A piece is a target if it is the king, worth more than the attacker, or
    undefended. Pawns are not targets.
    """
    after = board.copy(stack=False)
    after.push(move)
    attacker = after.piece_at(move.to_square)
    if attacker is None:
        return []
    attacker_value = 99 if attacker.piece_type == chess.KING else VALUES[attacker.piece_type]
    targets = []
    for square in after.attacks(move.to_square):
        victim = after.piece_at(square)
        if victim is None or victim.color == attacker.color or victim.piece_type == chess.PAWN:
            continue
        if (
            victim.piece_type == chess.KING
            or VALUES[victim.piece_type] > attacker_value
            or not after.is_attacked_by(victim.color, square)
        ):
            targets.append(square)
    return targets if len(targets) >= 2 else []


_RAYS = {
    chess.BISHOP: [(1, 1), (1, -1), (-1, 1), (-1, -1)],
    chess.ROOK: [(1, 0), (-1, 0), (0, 1), (0, -1)],
}
_RAYS[chess.QUEEN] = _RAYS[chess.BISHOP] + _RAYS[chess.ROOK]


def _first_two_on_ray(board: chess.Board, square: chess.Square, step: tuple[int, int]) -> list[chess.Square]:
    found = []
    file, rank = chess.square_file(square) + step[0], chess.square_rank(square) + step[1]
    while 0 <= file < 8 and 0 <= rank < 8 and len(found) < 2:
        target = chess.square(file, rank)
        if board.piece_at(target):
            found.append(target)
        file, rank = file + step[0], rank + step[1]
    return found


def new_pins(board: chess.Board, move: chess.Move) -> list[chess.Square]:
    """Enemy pieces (not pawns) that `move` pins.

    Covers pins to the king, including discovered ones, and pins by the moved
    piece to a queen or rook worth more than both the pinned piece and the
    pinning piece.
    """
    side, enemy = board.turn, not board.turn
    after = board.copy(stack=False)
    after.push(move)

    def absolute(b: chess.Board) -> set[chess.Square]:
        return {
            sq
            for sq, piece in b.piece_map().items()
            if piece.color == enemy and piece.piece_type not in (chess.PAWN, chess.KING) and b.is_pinned(enemy, sq)
        }

    pins = absolute(after) - absolute(board)
    attacker = after.piece_at(move.to_square)
    if attacker and attacker.color == side and attacker.piece_type in _RAYS:
        for step in _RAYS[attacker.piece_type]:
            pieces = _first_two_on_ray(after, move.to_square, step)
            if len(pieces) < 2:
                continue
            front, back = after.piece_at(pieces[0]), after.piece_at(pieces[1])
            if front.color != enemy or back.color != enemy or front.piece_type in (chess.PAWN, chess.KING):
                continue
            if back.piece_type in (chess.QUEEN, chess.ROOK) and VALUES[back.piece_type] > max(
                VALUES[front.piece_type], VALUES[attacker.piece_type]
            ):
                pins.add(pieces[0])
    return sorted(pins)


# ------------------------------------------------------------ move tagging


@dataclass
class Finding:
    motif: str
    detail: str
    game_id: str
    url: str | None
    move_number: int
    color: str
    san: str
    win_drop: float
    ply: int = 0

    @property
    def move_label(self) -> str:
        return f"{self.move_number}{'.' if self.color == 'white' else '...'} {self.san}"


def _names(board: chess.Board, squares: list[chess.Square]) -> str:
    return " and ".join(
        "king" if board.piece_type_at(sq) == chess.KING else NAMES[board.piece_type_at(sq)] for sq in squares
    )


def _tactic(board: chess.Board, line: list[chess.Move]) -> tuple[str, str] | None:
    """What the side to move wins with `line`: ('capture' | 'fork' | 'pin', description)."""
    if not line:
        return None
    first = board.san(line[0])
    victim = captured_piece(board, line)
    if victim:
        return "capture", f"{first} wins the {NAMES[victim.piece_type]}"
    if material_won(board, line) < MIN_MATERIAL:
        return None
    after = board.copy(stack=False)
    after.push(line[0])
    targets = fork_targets(board, line[0])
    if targets:
        return "fork", f"{first} forks {_names(after, targets)}"
    pins = new_pins(board, line[0])
    if pins:
        return "pin", f"{first} pins the {_names(after, pins)}"
    return None


def tag_move(row: dict) -> tuple[str, str] | None:
    """The tactical motif of one of my moves as (motif, detail), or None.

    `row` is a row of the moves table plus the game's `chess960` flag.
    """
    is_blunder = row["classification"] == "Blunder" or row.get("force", False)
    mate_before, mate_after = row["mate_before"], row["mate_after"]
    had_mate = mate_before is not None and mate_before > 0
    kept_mate = row["eval_after"] >= MATE_CP

    if is_blunder and mate_after is not None and mate_after < 0 and not (mate_before is not None and mate_before < 0):
        return "allowed_mate", f"allows mate in {-mate_after}"
    if had_mate and not kept_mate and (is_blunder or mate_before <= QUICK_MATE):
        return "missed_mate", f"missed mate in {mate_before} ({row['best_move_san']})"
    if not is_blunder:
        return None

    before = chess.Board(row["fen"], chess960=bool(row.get("chess960")))
    try:
        played = before.parse_uci(row["uci"])
    except ValueError:
        return None
    after = before.copy(stack=False)
    after.push(played)

    reply = parse_line(after, row["refutation_line"])
    punished = _tactic(after, reply)
    if punished and before.is_capture(played) and reply[0].to_square == played.to_square:
        # They took back on the square where I had just captured: only a real loss
        # if I gave up more there than I took.
        taken = before.piece_type_at(played.to_square) or chess.PAWN  # empty square: en passant
        if material_won(after, reply) - VALUES[taken] < MIN_MATERIAL:
            punished = None
    if punished:
        kind, text = punished
        return {"capture": "hung_piece", "fork": "allowed_fork", "pin": "allowed_pin"}[kind], text

    best_line = parse_line(before, row["best_line"])
    if best_line and best_line[0] != played:
        missed = _tactic(before, best_line)
        if missed:
            kind, text = missed
            return {"capture": "missed_capture", "fork": "missed_fork", "pin": "missed_pin"}[kind], text
    return None


def lost_endgames(rows: list[dict]) -> list[Finding]:
    """One finding per lost game that was still drawn or better at move 40 or later."""
    last_ok: dict[str, dict] = {}
    for row in rows:
        if row["my_result"] == "loss" and row["move_number"] >= ENDGAME_MOVE and row["eval_before"] >= HOLDABLE_CP:
            last_ok[row["game_id"]] = row  # rows are in move order, so this keeps the latest
    findings = []
    for row in last_ok.values():
        state = "won" if row["eval_before"] >= WON_CP else "drawn"
        detail = f"still {state} ({row['eval_before'] / 100:+.1f}) at move {row['move_number']}, game lost"
        findings.append(_finding("lost_endgame", detail, row))
    return findings


def _finding(motif: str, detail: str, row: dict) -> Finding:
    return Finding(
        motif,
        detail,
        row["game_id"],
        row["url"],
        row["move_number"],
        row["color"],
        row["san"],
        row["win_drop"],
        row.get("ply", 0),
    )


def find_patterns(rows: list[dict], include_mistakes: bool = False) -> tuple[list[Finding], int, int]:
    """Return (findings, number of blunders, blunders with a tactical motif)."""
    findings, blunders, matched = [], 0, 0
    for row in rows:
        counted = row["classification"] == "Blunder" or (include_mistakes and row["classification"] == "Mistake")
        blunders += counted
        tagged = tag_move({**row, "force": counted})
        if tagged:
            findings.append(_finding(tagged[0], tagged[1], row))
            matched += counted
    return findings + lost_endgames(rows), blunders, matched


def rank(findings: list[Finding]) -> list[tuple[str, list[Finding]]]:
    """Motifs with their findings, most frequent first (ties: costliest first)."""
    groups: dict[str, list[Finding]] = {}
    for finding in findings:
        groups.setdefault(finding.motif, []).append(finding)
    for group in groups.values():
        group.sort(key=lambda f: f.win_drop, reverse=True)
    return sorted(
        groups.items(), key=lambda kv: (len(kv[1]), sum(f.win_drop for f in kv[1]) / len(kv[1])), reverse=True
    )


# --------------------------------------------------------------------- CLI


def load_rows(db: Path | str, last: int | None = None) -> list[dict]:
    """My moves, oldest game first; `last` keeps only that many of the most recently played games."""
    conn = sqlite3.connect(f"file:{Path(db).as_posix()}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        rows = conn.execute(
            "SELECT m.*, g.url, g.chess960, g.my_result, g.played_at FROM moves m JOIN games g ON g.id = m.game_id"
            " WHERE m.mine = 1 AND g.id IN (SELECT id FROM games ORDER BY played_at DESC, id LIMIT ?)"
            " ORDER BY g.played_at, m.game_id, m.ply",
            (-1 if last is None else max(0, last),),  # LIMIT -1 is "no limit" in SQLite
        ).fetchall()
    finally:
        conn.close()
    return [dict(row) for row in rows]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Recurring tactical motifs in my blunders.")
    parser.add_argument("--db", type=Path, default=Path("data/analysis.db"))
    parser.add_argument("--top", type=int, default=5, help="how many motifs to list")
    parser.add_argument("--examples", type=int, default=3, help="example games per motif")
    parser.add_argument("--include-mistakes", action="store_true", help="look at mistakes as well as blunders")
    parser.add_argument("--last", type=int, metavar="N", help="look at my N most recent games only")
    args = parser.parse_args(argv)
    if args.last is not None and args.last < 1:
        parser.error("--last must be at least 1")

    if not args.db.exists():
        console.print(f"[red]{args.db} not found.[/red] Run analyze.py first.")
        return 2
    rows = load_rows(args.db, args.last)
    findings, blunders, matched = find_patterns(rows, args.include_mistakes)
    ranked = rank(findings)
    if not ranked:
        console.print(f"No recurring motifs found in {blunders} blunder(s).")
        return 0

    table = Table(
        title=f"Your top {min(args.top, len(ranked))} recurring mistakes", title_justify="left", title_style="bold"
    )
    table.add_column("#", justify="right")
    table.add_column("mistake")
    table.add_column("times", justify="right")
    table.add_column("avg win% lost", justify="right")
    table.add_column("examples", overflow="fold")
    for i, (motif, group) in enumerate(ranked[: args.top], 1):
        examples = "\n".join(f"{f.url or f.game_id}  {f.move_label}: {f.detail}" for f in group[: args.examples])
        average = sum(f.win_drop for f in group) / len(group)
        table.add_row(str(i), MOTIFS[motif], str(len(group)), f"{average:.1f}", examples)
    console.print(table)
    what = "blunders and mistakes" if args.include_mistakes else "blunders"
    console.print(
        f"{matched} of {blunders} {what} matched a tactical motif; the other {blunders - matched} fit none of them.\n"
        f"Missed mates in {QUICK_MATE} or fewer are listed even when the move was not classed as a blunder."
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
