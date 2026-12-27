#!/usr/bin/env python3
"""Have Claude explain my mistakes and the puzzles, in easy words.

    python explain.py                  # write up to 200 new explanations
    python explain.py --dry-run        # only show what would be asked, and of how many

Needs an Anthropic API key in ANTHROPIC_API_KEY; the daily job takes it from the
repository's secrets. Without one nothing happens, and the site keeps to the short
explanations worked out from the engine's lines (`plain`).

Claude is not asked to find anything out: it gets the engine's moves and what they
win, and puts them into words. An answer that names any other move is thrown away.
Explanations are saved in explanations/*.jsonl, so each one is paid for once.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import time
from pathlib import Path

import chess

import patterns

FOLDER = Path(__file__).resolve().parent / "explanations"
PUZZLES = Path(__file__).resolve().parent / "web" / "puzzles"
MODEL = "claude-opus-5-6"
PRICES = {  # dollars per million tokens in and out; batches cost half
    "claude-opus-5-6": (4, 20),
    "claude-sonnet-5-6": (2, 10),
    "claude-haiku-5-5": (0.1, 0.5),
}
RECENT = 100  # my mistakes in this many of the newest games come before everything else
LINE = 6  # moves of each engine line to show Claude

SYSTEM = """You explain chess moves to a club beginner rated about 700. You are given a position and what a strong \
engine found in it. Put that into words the player can learn from.

Write two parts:
- "why": two or three short sentences. For a mistake: what goes wrong after the move that was played, and what the \
better move does instead. For a puzzle: why the answer works.
- "tip": one short sentence with a habit or question that would help find this next time.

Rules:
- Use only the facts given. Every move you name must be one of the given moves, written exactly as given. Do not \
work out other lines, and do not claim a threat, fork, pin or trap that the given moves do not show.
- If the lines show no clear reason, say plainly what the engine preferred and what changes in the position.
- Speak to the player as "you". Use easy words and explain any chess term beyond check, checkmate, pin and fork.
- Name pieces and squares ("your knight on f6"). No evaluations in numbers, no praise, no markdown."""

SCHEMA = {
    "type": "object",
    "properties": {"why": {"type": "string"}, "tip": {"type": "string"}},
    "required": ["why", "tip"],
    "additionalProperties": False,
}


# ------------------------------------------------------------ the facts


def move_key(row: dict) -> str:
    """The same move in the same position is explained once, whichever game it was in."""
    return "m-" + hashlib.sha1(f"{row['fen']}|{row['uci']}".encode()).hexdigest()[:16]


def puzzle_key(puzzle: dict) -> str:
    return "p-" + puzzle["id"]


def spell(board: chess.Board, line: list[chess.Move]) -> tuple[str, list[str]]:
    """A line in words: 'Qxg5 (Black's queen takes the knight on g5), ...', and its moves."""
    scratch, words, sans = board.copy(stack=False), [], []
    for move in line[:LINE]:
        san, side = scratch.san(move), "White" if scratch.turn else "Black"
        piece, taken = chess.piece_name(scratch.piece_type_at(move.from_square)), scratch.piece_type_at(move.to_square)
        if scratch.is_en_passant(move):
            taken = chess.PAWN
        does = f"takes the {chess.piece_name(taken)} on" if taken else "goes to"
        text = f"{side}'s {piece} {does} {chess.square_name(move.to_square)}"
        if scratch.is_castling(move):
            text = f"{side} castles"
        if move.promotion:
            text += f" and becomes a {chess.piece_name(move.promotion)}"
        scratch.push(move)
        text += ", checkmate" if scratch.is_checkmate() else ", check" if scratch.is_check() else ""
        words.append(f"{san} ({text})")
        sans.append(san)
    return "; ".join(words), sans


def pieces(board: chess.Board) -> str:
    out = []
    for color, name in ((chess.WHITE, "White"), (chess.BLACK, "Black")):
        mine = [
            f"{chess.piece_name(kind)} {chess.square_name(square)}"
            for kind in range(chess.KING, 0, -1)
            for square in board.pieces(kind, color)
        ]
        out.append(f"{name}: {', '.join(mine)}")
    return "\n".join(out)


def of_move(row: dict) -> dict:
    """What to tell Claude about one of my moves, and the moves its answer may name."""
    before = chess.Board(row["fen"])
    played = chess.Move.from_uci(row["uci"])
    after = before.copy(stack=False)
    after.push(played)
    best, best_sans = spell(before, patterns.parse_line(before, row["best_line"]))
    reply, reply_sans = spell(after, patterns.parse_line(after, row["refutation_line"]))
    did, did_sans = spell(before, [played])
    me = "White" if before.turn else "Black"
    tag = patterns.tag_move({**row, "force": True})
    facts = [
        f"Task: explain a mistake. The player is {me}, to move.",
        pieces(before),
        f"The player played: {did}",
        f"The best replies after it: {reply or 'none: the game is over'}",
        f"The engine preferred: {best}",
        f"Chance of winning for the player: {row['win_before']:.0f}% before the move, {row['win_after']:.0f}% after it.",
    ]
    if tag:
        facts.append(f"What a program recognised: {patterns.MOTIFS[tag[0]]} ({tag[1]}).")
    return {"key": move_key(row), "facts": "\n".join(facts), "moves": did_sans + reply_sans + best_sans}


def of_puzzle(puzzle: dict, themes: list[str]) -> dict:
    board = chess.Board(puzzle["fen"])
    words, sans = spell(board, patterns.parse_line(board, " ".join(puzzle["line"])))
    me = "White" if board.turn else "Black"
    facts = [
        f"Task: explain the answer to a puzzle. The player is {me}, to move.",
        pieces(board),
        f"The answer, with the opponent's replies: {words}",
        f"Themes: {', '.join(themes[i] for i in puzzle['themes']) or 'none given'}",
    ]
    return {"key": puzzle_key(puzzle), "facts": "\n".join(facts), "moves": sans}


def wanted(db: Path) -> list[dict]:
    """Everything worth explaining, the most useful first."""
    rows = patterns.load_rows(db)
    order = list(dict.fromkeys(row["game_id"] for row in reversed(rows)))
    recent = set(order[:RECENT])
    mine = [r for r in reversed(rows) if needs_words(r)]
    themes = json.loads((PUZZLES / "themes.json").read_text(encoding="utf-8"))
    general = {
        level: [of_puzzle(p, themes) for p in json.loads((PUZZLES / f"{level}.json").read_text(encoding="utf-8"))]
        for level in ("easy", "medium", "hard", "expert")
    }
    new = [of_move(r) for r in mine if r["game_id"] in recent]
    old = [of_move(r) for r in mine if r["game_id"] not in recent]
    everything = [*new, *general["easy"], *general["medium"], *old, *general["hard"], *general["expert"]]
    return list({item["key"]: item for item in everything}.values())


def needs_words(row: dict) -> bool:
    if row["classification"] in ("Blunder", "Mistake"):
        return True
    return patterns.tag_move(row) is not None  # a quick checkmate that was missed in a won position


# ------------------------------------------------------- without Claude


def plain(row: dict) -> str:
    """A short explanation of my mistake from the engine's lines alone."""
    tag = patterns.tag_move({**row, "force": True})
    if tag:
        kind, detail = tag
        if kind == "allowed_mate":
            return f"It lets your opponent force checkmate in {-row['mate_after']}."
        if kind == "missed_mate":
            return f"You could have forced checkmate in {row['mate_before']}, starting with {row['best_move_san']}."
        return f"{'You missed this' if kind.startswith('missed') else 'The problem is the reply'}: {detail}."
    after = chess.Board(row["fen"])
    after.push_uci(row["uci"])
    reply = patterns.parse_line(after, row["refutation_line"])
    return f"Your opponent's best reply is {after.san(reply[0])}." if reply else ""


# ---------------------------------------------------------- the answers

NAMED = re.compile(r"\b(?:[KQRBN][a-h]?[1-8]?x?[a-h][1-8]|[a-h]x[a-h][1-8](?:=[QRBN])?|[a-h][18]=[QRBN])|\bO-O(?:-O)?")


def checked(text: str, moves: list[str]) -> dict | None:
    """The explanation in an answer, or None if it is not usable."""
    try:
        answer = json.loads(text)
        why, tip = answer["why"].strip(), answer["tip"].strip()
    except (ValueError, KeyError, AttributeError, TypeError):
        return None
    allowed = {san.rstrip("+#") for san in moves}
    if not why or len(why) > 700 or len(tip) > 250 or set(NAMED.findall(why + " " + tip)) - allowed:
        return None
    return {"why": why, "tip": tip}


def saved(folder: Path = FOLDER) -> dict[str, dict]:
    """key -> {why, tip}; an empty one was asked for and not usable, so it is not paid for again."""
    out = {}
    for path in sorted(folder.glob("*.jsonl")):
        for line in path.read_text(encoding="utf-8").splitlines():
            entry = json.loads(line)
            out[entry.pop("key")] = entry
    return out


def keep(answers: dict[str, dict | None], folder: Path = FOLDER) -> None:
    folder.mkdir(exist_ok=True)
    for start, name in (("m-", "moves"), ("p-", "puzzles")):
        lines = [json.dumps({"key": k, **(a or {})}, ensure_ascii=False) for k, a in answers.items() if k.startswith(start)]
        if lines:
            with (folder / f"{name}.jsonl").open("a", encoding="utf-8") as out:
                out.write("\n".join(lines) + "\n")


# ------------------------------------------------------------------ API


def request(item: dict, model: str) -> dict:
    return {
        "custom_id": item["key"],
        "params": {
            "model": model,
            "max_tokens": 4000,  # its thinking counts too
            "system": SYSTEM,
            "messages": [{"role": "user", "content": item["facts"]}],
            "output_config": {"effort": "medium", "format": {"type": "json_schema", "schema": SCHEMA}},
        },
    }


def collect(client, batch_id: str, items: dict[str, dict], model: str) -> dict[str, dict | None]:
    """The usable answers of a finished batch. Requests that failed are left out, so they are asked again."""
    answers, used = {}, [0, 0]
    failed: dict[str, int] = {}
    for result in client.messages.batches.results(batch_id):
        if result.result.type != "succeeded":
            reason = result.result.type
            if reason == "errored":
                reason = result.result.error.error.message
            failed[reason] = failed.get(reason, 0) + 1
            continue
        message = result.result.message
        used[0] += message.usage.input_tokens
        used[1] += message.usage.output_tokens
        text = next((b.text for b in reversed(message.content) if b.type == "text"), "")
        good = message.stop_reason == "end_turn" and result.custom_id in items
        answers[result.custom_id] = checked(text, items[result.custom_id]["moves"]) if good else None
    usable = sum(a is not None for a in answers.values())
    cost = sum(n * price / 2 / 1e6 for n, price in zip(used, PRICES.get(model, (0, 0))))
    print(f"{usable} of {len(answers)} explanations are usable. Tokens: {used[0]:,} in, {used[1]:,} out, about ${cost:.2f}.")
    for reason, count in failed.items():
        print(f"{count} failed: {reason}", file=sys.stderr)
    if failed and not answers:
        raise SystemExit("No request succeeded.")
    return answers


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Have Claude explain my mistakes and the puzzles.")
    parser.add_argument("--db", type=Path, default=Path("data/analysis.db"))
    parser.add_argument("--limit", type=int, default=200, help="at most this many new explanations (default: 200)")
    parser.add_argument("--model", default=MODEL)
    parser.add_argument("--wait", type=float, default=90, help="minutes to wait for the answers (default: 90)")
    parser.add_argument("--dry-run", action="store_true", help="ask nothing, only show what would be asked")
    args = parser.parse_args(argv)

    if not args.dry_run and not os.environ.get("ANTHROPIC_API_KEY"):
        print("There is no ANTHROPIC_API_KEY, so no explanations were written.")
        return 0
    items = {item["key"]: item for item in wanted(args.db)}
    done = saved()
    todo = [item for key, item in items.items() if key not in done]
    print(f"{len(items):,} moves and puzzles to explain, {len(todo):,} still without words.")
    if args.dry_run:
        for item in todo[:2]:
            print(f"\n{item['facts']}")
        return 0

    import anthropic

    client = anthropic.Anthropic()
    pending = FOLDER / "pending.json"  # a batch that took longer than the last run waited
    try:
        if pending.exists():
            asked = json.loads(pending.read_text(encoding="utf-8"))
        elif todo and args.limit > 0:
            batch = client.messages.batches.create(requests=[request(item, args.model) for item in todo[: args.limit]])
            asked = {"id": batch.id, "model": args.model}
            FOLDER.mkdir(exist_ok=True)
            pending.write_text(json.dumps(asked) + "\n", encoding="utf-8")
        else:
            return 0
        end = time.monotonic() + 60 * args.wait
        while client.messages.batches.retrieve(asked["id"]).processing_status != "ended":
            if time.monotonic() > end:
                print("The answers are not ready yet. The next run will collect them.")
                return 0
            time.sleep(20)
        answers = collect(client, asked["id"], items, asked["model"])
    except anthropic.AuthenticationError:
        raise SystemExit("Anthropic does not accept the API key. Check the secret ANTHROPIC_API_KEY.")
    except anthropic.NotFoundError as error:
        if pending.exists():
            pending.unlink()  # so the next run starts afresh
        raise SystemExit(f"Anthropic does not know this model or batch: {error.message}")
    except anthropic.APIStatusError as error:  # no credit left, for example
        raise SystemExit(f"Anthropic refused the request: {error.message}")
    except anthropic.APIConnectionError:
        raise SystemExit("Anthropic could not be reached.")
    keep({key: answer for key, answer in answers.items() if key not in done})
    pending.unlink()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
