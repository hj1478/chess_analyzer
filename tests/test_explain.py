"""Explanations: the facts given to Claude, which answers are kept, and what the site shows."""

import json
from types import SimpleNamespace as Box

import pytest

import build_site
import explain

BLUNDER = {
    "fen": "rnb1kbnr/pppp1ppp/8/3q4/8/8/PPPP1PPP/RNBQKBNR w KQkq - 0 1", "uci": "d1h5", "san": "Qh5", "mine": 1,
    "classification": "Blunder", "eval_before": 0, "eval_after": -900, "mate_before": None, "mate_after": None,
    "best_line": "d1e2 d5e6 b1c3", "best_move_san": "Qe2+", "refutation_line": "d5h5", "win_before": 50.0, "win_after": 5.0,
}


def test_facts_name_every_piece_taken():
    item = explain.of_move(BLUNDER)
    assert "Qxh5 (Black's queen takes the queen on h5)" in item["facts"]
    assert "The player is White" in item["facts"] and "queen d5" in item["facts"]
    assert item["moves"] == ["Qh5", "Qxh5", "Qe2+", "Qe6", "Nc3"]


@pytest.mark.parametrize("why, kept", [
    ("Your queen goes to h5, where Qxh5 simply takes her.", True),
    ("Qe2 was better: after Qe6 you develop with Nc3.", True),
    ("After this Nf6 also attacks the queen.", False),  # nobody gave that move
    ("Your opponent castles with O-O and is safe.", False),
    ("", False),
])
def test_answers_with_other_moves_are_thrown_away(why, kept):
    moves = explain.of_move(BLUNDER)["moves"]
    assert (explain.checked(json.dumps({"why": why, "tip": "Look first."}), moves) is not None) == kept


def test_broken_answers_are_thrown_away():
    assert explain.checked('{"why": "cut o', []) is None
    assert explain.checked('{"why": "x"}', []) is None
    assert explain.checked('{"why": null, "tip": "x"}', []) is None


def test_the_site_shows_claude_or_the_short_words():
    key = explain.move_key(BLUNDER)
    assert build_site.why(BLUNDER, {}) == "The problem is the reply: Qxh5 wins the queen."
    assert build_site.why(BLUNDER, {key: {}}) == build_site.why(BLUNDER, {})  # asked for, but not usable
    assert build_site.why(BLUNDER, {key: {"why": "a < b", "tip": "Look."}}) == "a &lt; b <i>Look.</i>"
    assert build_site.why({**BLUNDER, "mine": 0}, {}) == ""


class Client:
    """Answers like the Message Batches API; `ready` says whether the batch has finished."""

    def __init__(self, ready=True, text=None):
        self.asked, self.ready = [], ready
        self.text = text or json.dumps({"why": "It loses the queen.", "tip": "Look first."})
        self.messages = Box(batches=self)

    def create(self, requests):
        self.asked.append(requests)
        return Box(id="batch_1")

    def retrieve(self, _):
        return Box(processing_status="ended" if self.ready else "in_progress")

    def results(self, _):
        for request in self.asked[0]:
            message = Box(usage=Box(input_tokens=1000, output_tokens=100), stop_reason="end_turn",
                          content=[Box(type="thinking"), Box(type="text", text=self.text)])
            yield Box(custom_id=request["custom_id"], result=Box(type="succeeded", message=message))


@pytest.fixture
def run(monkeypatch, tmp_path):
    import anthropic

    monkeypatch.setattr(explain, "FOLDER", tmp_path)
    monkeypatch.setattr(explain, "wanted", lambda _: [{"key": f"m-{i}", "facts": "", "moves": []} for i in range(5)])
    monkeypatch.setattr(explain.saved, "__defaults__", (tmp_path,))
    monkeypatch.setattr(explain.keep, "__defaults__", (tmp_path,))
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test")

    def go(client, *args):
        monkeypatch.setattr(anthropic, "Anthropic", lambda: client)
        return explain.main(list(args))
    return go


def test_each_one_is_asked_for_once_and_the_limit_holds(run):
    first, second, third = Client(), Client(), Client()
    run(first, "--limit", "3")
    run(second, "--limit", "3")
    run(third)
    assert [[r["custom_id"] for r in c.asked[0]] for c in (first, second)] == [["m-0", "m-1", "m-2"], ["m-3", "m-4"]]
    assert third.asked == []
    assert explain.saved()["m-4"] == {"why": "It loses the queen.", "tip": "Look first."}


def test_a_slow_batch_is_collected_by_the_next_run_and_not_paid_twice(run, tmp_path):
    client = Client(ready=False)
    run(client, "--wait", "0")
    assert (tmp_path / "pending.json").exists() and not explain.saved()
    client.ready = True
    run(client)
    assert len(client.asked) == 1 and len(explain.saved()) == 5 and not (tmp_path / "pending.json").exists()


def test_unusable_answers_are_not_asked_for_again(run):
    run(Client(text='{"why": "Play Nf6.", "tip": ""}'))
    again = Client()
    run(again)
    assert again.asked == [] and explain.saved()["m-0"] == {}


def test_nothing_happens_without_a_key(run, monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY")
    client = Client()
    assert run(client) == 0 and client.asked == []
