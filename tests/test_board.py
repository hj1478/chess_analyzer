"""The board's script finds squares and pieces by how python-chess writes its SVG, so notice if that changes."""

import re

import chess
import chess.svg
import pytest


@pytest.mark.parametrize("orientation", [chess.WHITE, chess.BLACK])
def test_svg_has_what_the_script_looks_for(orientation):
    position = chess.Board()
    svg = chess.svg.board(position, orientation=orientation, arrows=[chess.svg.Arrow(chess.E2, chess.E4)])

    squares = {}
    for rect in re.findall(r'<rect [^>]*class="square[^>]*>', svg):
        name = re.search(r'class="[^"]*\b([a-h][1-8])\b', rect)[1]
        squares[name] = re.search(r'x="([\d.]+)" y="([\d.]+)"', rect).groups()
    assert len(squares) == 64

    at = {xy: name for name, xy in squares.items()}
    pieces = {at[xy] for xy in re.findall(r"<use [^>]*translate\(([\d.]+), ?([\d.]+)\)", svg)}
    assert pieces == {chess.square_name(square) for square in position.piece_map()}
    assert len(re.findall(r'class="arrow"', svg)) == 2
