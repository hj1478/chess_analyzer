"""The easier bot levels choose like people: they take what is free, and do not give pieces away for nothing."""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

WEB = Path(__file__).resolve().parent.parent / "web"
CODE = """
import { Chess } from "%(web)s/chess.js";
import { chances } from "%(web)s/human.js";
const { fen, scores, last, care } = JSON.parse(process.argv[1]), chess = new Chess(fen);
const lines = Object.entries(scores).map(([moves, value]) => ({ cp: value, mate: null, line: moves.split(" ") }));
const likely = chances(chess, lines, last, care);
if (chess.fen() !== fen) throw new Error("the position was changed");
console.log(JSON.stringify(Object.fromEntries(lines.map(({ line }, i) => [line[0], likely[i]]))));
"""


def likely(fen, scores, last=None, care=0.9):
    if not shutil.which("node"):
        pytest.skip("node not found")
    asked = json.dumps({"fen": fen, "scores": scores, "last": last, "care": care})
    run = subprocess.run(["node", "--input-type=module", "-e", CODE % {"web": WEB.as_uri()}, asked], capture_output=True, text=True, check=False)
    assert run.returncode == 0, run.stderr
    return json.loads(run.stdout)


QUEENS = "3qk3/3p4/8/8/8/3P4/3Q4/4K3 w - - 0 1"


@pytest.mark.parametrize("care", [0.05, 0.35, 0.9, 1.25])
def test_the_queen_is_not_given_away_for_nothing(care):
    # Qc3 is fine; Qa5 and Qg5 put the queen where the other queen simply takes her.
    chance = likely(QUEENS, {"d2c3 e8f8": 0, "d2a5 d8a5": -900, "d2g5 d8g5": -900}, care=care)
    assert sum(chance.values()) == pytest.approx(1)
    assert chance["d2c3"] > 0.9


def test_a_poisoned_pawn_tempts_and_care_helps():
    # Taking on d5 loses the queen to the pawn on e6; Qd2 is quiet and best.
    fen = "4k3/8/4p3/3p4/8/8/3Q4/4K3 w - - 0 1"
    scores = {"d2e2 e8e7": 500, "d2d5 e6d5": -300, "d2d4 e8e7": 480}
    careless, careful = (likely(fen, scores, care=care)["d2d5"] for care in (0.05, 1.25))
    assert careful < careless < 0.5


def test_taking_back_is_the_first_thing_people_see():
    fen = "4k3/8/8/3n4/4P3/8/8/4K3 w - - 0 1"
    scores = {"e4d5 e8e7": 200, "e1e2 d5f4": -250, "e4e5 d5f4": -250}
    assert likely(fen, scores, last="f6d5")["e4d5"] > 0.9
