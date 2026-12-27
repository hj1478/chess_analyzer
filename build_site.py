#!/usr/bin/env python3
"""Build the static site for GitHub Pages in docs/.

    python build_site.py              # then commit docs/ and push

Everything is worked out here, by the same functions app.py uses, and saved as
finished pages, so a visitor's browser only has to show them. web/ holds the
page's own files. Everything in docs/ is public once pushed. Re-run after
analysing new games.
"""

from __future__ import annotations

import argparse
import hashlib
import html
import json
import logging
import multiprocessing as mp
import re
import shutil
import sys
from pathlib import Path

import chess
import chess.svg

# app.py is used here without Streamlit's server, which it would otherwise warn about on every call.
logging.disable(logging.WARNING)

import app  # noqa: E402
import board as chessboard  # noqa: E402
import explain  # noqa: E402
import lessons  # noqa: E402
import patterns  # noqa: E402
from page import Page, markdown, rounded  # noqa: E402

# The site's look: black on white, grey for whatever is being compared with. Colour is left for grades and results.
app.SERIES = ["#1a1a1a", "#949290", "#17996b"]
app.TREND = ["#949290", "#1a1a1a"]
app.BOARD_COLORS = {
    "square light": "#efeeec",
    "square dark": "#b5b2ae",
    "square light lastmove": "#efe3a0",
    "square dark lastmove": "#d3c273",
    "margin": "#ffffff",
    "coord": "#8a8784",
}
ARROW = "#257de0"  # the texts call it the blue arrow

MODULES = ["board", "chess", "engine", "common", "human", "bot", "overview", "puzzles", "openings"]  # what site.js is made of
WEB = Path(__file__).resolve().parent / "web"
EVERY = 100  # up to this many recent games, every number is available...
STEP = 10  # ...and above it, every tenth
PLY = -1234  # stands for "the position on the board" in the win chart


def sizes(total: int) -> list[int]:
    """The "most recent N games" choices to build; the last one is all of them."""
    return [*range(1, min(EVERY, total - 1) + 1), *range(EVERY + STEP, total, STEP), total]


def dumps(data: object) -> str:
    return json.dumps(data, ensure_ascii=False, separators=(",", ":"))


def tag_once() -> None:
    """Every selection looks at the same blunders, so remember what each one was."""
    tag, seen = patterns.tag_move, {}

    def remembered(row: dict):
        key = (row["game_id"], row["ply"], row.get("force", False))
        if key not in seen:
            seen[key] = tag(row)
        return seen[key]

    patterns.tag_move = remembered


def write_with(page: Page, function, *args) -> Page:
    """Run one of app.py's drawing functions, writing to `page` instead of Streamlit."""
    real = app.st, app.practice
    app.st, app.practice = page, lambda key, items: practice(page, items, mate=key == "missed_mate")
    try:
        getattr(function, "__wrapped__", function)(*args)
    finally:
        app.st, app.practice = real
    return page


def practice(page: Page, items: list[tuple[str, lessons.Exercise]], mate: bool) -> None:
    """`mate`: there is a forced checkmate to find in these positions."""
    page.add(f'<div class="practice" data-practice="{len(page.practice)}"></div>')
    positions = []
    for intro, ex in items:
        choices = lessons.legal_choices(ex.fen, ex.chess960)
        positions.append(
            {
                "intro": markdown(intro),
                "fen": ex.fen,
                "color": ex.color,
                "best": ex.best_uci,
                "played": ex.played_uci,
                "before": round(ex.win_before, 2),  # my chance of winning with the best move...
                "after": round(ex.win_after, 2),  # ...and after the one I played
                "mate": mate,
                "solved": [markdown(line) for line in app.solution(ex, choices, arrow=False)],
                "answer": [markdown(line) for line in app.solution(ex, choices, arrow=True)],
                "source": markdown(app.source_link(ex)),
            }
        )
    page.practice.append(positions)


# ------------------------------------------------------------ selections


def choices_of(name: str, function, *args) -> list[dict]:
    """One saved page for each option of the tab's control."""
    first = write_with(Page(), function, *args)
    out = [first.result()]
    for i in range(1, len(first.options.get(name, []))):
        out.append(write_with(Page({name: i}), function, *args).result())
    return out


def selection(last: int, total: int) -> str:
    """The progress, lessons and statistics tabs for my `last` most recent games."""
    limit = None if last == total else last
    games = app.load_games.__wrapped__(0).head(last)
    plan, slips = app.load_lessons.__wrapped__(0, limit)
    stats = app.load_stats.__wrapped__(0, limit)
    return dumps(
        {
            "progress": choices_of("kind", app.progress_tab, games),
            "lessons": choices_of("lesson", app.lessons_tab, plan, slips, last),
            "top": plan[0].text.title if plan else None,
            "stats": [write_with(Page(), app.stats_tab, stats, games, total).result()],
        }
    )


def save_selection(job: tuple[int, int, Path]) -> None:
    last, total, out = job
    (out / f"{last}.json").write_text(selection(last, total), encoding="utf-8")


# ---------------------------------------------------------- explanations


def words(answer: dict | None, otherwise: str = "") -> str:
    """An explanation as HTML: Claude's if there is one, else the short one from the engine's lines."""
    if not answer or "why" not in answer:
        return html.escape(otherwise)
    tip = f" <i>{html.escape(answer['tip'])}</i>" if answer["tip"] else ""
    return html.escape(answer["why"]) + tip


def why(row: dict, written: dict) -> str:
    """What was wrong with one of my moves; nothing if it was fine."""
    if not row["mine"] or not explain.needs_words(row):
        return ""
    return words(written.get(explain.move_key(row)), explain.plain(row))


# ----------------------------------------------------------------- games


def game_key(game) -> str:
    """A file name that survives chess.com changing a game's link."""
    text = f"{game['white']}|{game['black']}|{game['played_at']}"
    return hashlib.sha1(text.encode()).hexdigest()[:12]


def game_page(game, written: dict) -> dict:
    """One game: its texts, its moves and the engine's view of every position."""
    moves = app.load_moves.__wrapped__(game["id"], 0)
    is960 = bool(game["chess960"])
    if is960:
        raise SystemExit(
            f"{game['url']} is a Chess960 game, which the site's board cannot play. Leave it out of the data."
        )
    head = write_with(Page(), app.game_header, game, moves)
    costly = write_with(Page(), app.costly_moves, game, moves) if app.pd.notna(game["accuracy"]) else None
    positions = []
    for ply in range(len(moves) + 1):
        board, view = app.position(moves, ply, is960)
        line = view["line"].split() if view["line"] else []
        try:
            words = board.variation_san([chess.Move.from_uci(uci) for uci in line])
        except ValueError:
            words = " ".join(line)
        positions.append(
            {
                "eval": app.eval_label(view["eval"], view["mate"]),
                "win": round(app.analyze.win_prob(view["eval"]), 2),
                "line": line,
                "words": words,
            }
        )
    return {
        "start": moves[0]["fen"] if moves else chess.STARTING_FEN,
        "color": game["my_color"],
        "url": game["url"],
        "head": head.html(),
        "costly": costly.html() if costly else "",
        "foot": f"Analysed with {game['engine']}, {app.search_limit(game)}.",
        "list": app.move_list(moves, -1),
        "positions": positions,
        "first_win": round(moves[0]["win_before"], 2) if moves else 50,
        "moves": [
            {
                "uci": row["uci"],
                "label": app.move_label(row),
                "said": markdown(app.describe(row, "{verb}"), inline=True),
                "win": round(row["win_after"], 2),
                "error": row["classification"] if row["mine"] and row["classification"] in app.ERRORS else None,
                "serious": bool(row["mine"] and row["classification"] in ("Mistake", "Blunder")),
                **({"why": text} if (text := why(row, written)) else {}),
            }
            for row in moves
        ],
    }


def win_chart(moves: list[dict]) -> dict:
    """app.py's win chart with its data taken out: site.js fills in the game being shown."""
    spec = rounded(app.win_chart(moves, PLY).to_dict())
    spec["width"] = "container"
    names = {}
    for name, rows in spec["datasets"].items():
        keys = set(rows[0]) if rows else {"quality"}
        names[name] = "level" if keys == {"y"} else "now" if keys == {"x"} else None
        if names[name] is None:
            names[name] = "points" if rows and rows[0]["move"] == "the start" else "errors"
    if sorted(names.values()) != ["errors", "level", "now", "points"]:
        raise SystemExit("The win chart has changed: build_site.win_chart no longer recognises its data.")
    text = dumps(
        {**spec, "datasets": {names[k]: v if names[k] == "level" else [] for k, v in spec["datasets"].items()}}
    )
    for old, new in names.items():
        text = text.replace(json.dumps(old), json.dumps(new))
    end = rounded(max(1, len(moves) / 2))
    text, found = re.subn(rf'"domain":\[0,{re.escape(dumps(end))}\]', '"domain":"GAME"', text)
    if not found:
        raise SystemExit("The win chart has changed: build_site.win_chart cannot find its horizontal scale.")
    return json.loads(text)


# --------------------------------------------------------------- puzzles

LONGEST_MATE = 5  # forced checkmates up to this many moves are played out to the end


def own_puzzle(row: dict, written: dict) -> dict | None:
    """The puzzle in one of my moves: a blunder or a missed quick checkmate, else None."""
    mate = row["mate_before"] if row["mate_before"] and 0 < row["mate_before"] <= LONGEST_MATE else None
    missed_mate = mate is not None and not (row["mate_after"] is not None and row["mate_after"] >= 0)
    line = (row["best_line"] or "").split()
    if (row["classification"] != "Blunder" and not missed_mate) or not line or line[0] == row["uci"]:
        return None
    tagged = patterns.tag_move({**row, "force": True})
    whole_mate = 2 * mate - 1 if mate else 0
    return {
        "ply": row["ply"],
        "fen": row["fen"],
        "line": line[:whole_mate] if mate and len(line) >= whole_mate else line[:1],
        "mate": mate,
        "played": app.move_label(row),
        "best": row["best_move_san"],
        "win": [round(row["win_before"], 1), round(row["win_after"], 1)],
        "motif": tagged[0] if tagged else None,
        "why": why(row, written),
    }


def my_puzzles(games, written: dict) -> dict:
    """The puzzles in my own games, newest game first."""
    place = {game_id: i for i, game_id in enumerate(games["id"])}
    came_from = {}  # the move that led to each position
    for game_id, i in place.items():
        for row in app.load_moves.__wrapped__(game_id, 0):
            came_from[i, row["ply"] + 1] = row["uci"]
    puzzles = []
    for row in patterns.load_rows(app.DB):
        if puzzle := own_puzzle(row, written):
            game = place[row["game_id"]]
            puzzles.append({"game": game, "prev": came_from.get((game, row["ply"])), **puzzle})
    puzzles.sort(key=lambda p: (p["game"], p["ply"]))
    found = {p["motif"] for p in puzzles}
    return {"motifs": {m: name for m, name in patterns.MOTIFS.items() if m in found}, "puzzles": puzzles}


# -------------------------------------------------------------- openings


def opening_positions() -> dict[str, int]:
    """Where each position of web/openings/tree.json is in it. The file itself only says which moves lead where."""
    tree = json.loads((WEB / "openings" / "tree.json").read_text(encoding="utf-8"))
    boards, place, found = [(0, chess.Board())], {chess.Board().epd(): 0}, {0}
    while boards:
        i, board = boards.pop()
        for uci, to, *_ in tree[i][3]:
            if to >= 0 and to not in found:
                after = board.copy(stack=False)
                after.push_uci(uci)
                place[after.epd()] = to
                found.add(to)
                boards.append((to, after))
    return place


def my_openings(games) -> list[list[int]]:
    """For each of my games, newest first: the known opening positions it went through, in order."""
    place, out = opening_positions(), []
    for game_id in games["id"]:
        moves = app.load_moves.__wrapped__(game_id, 0)[1:40]
        out.append([place[epd] for row in moves if (epd := chess.Board(row["fen"]).epd()) in place])
    return out


# ------------------------------------------------------------------ page


def newest_player(games) -> str:
    game = games.iloc[0]
    return game["white"] if game["my_color"] == "white" else game["black"]


def board_parts() -> dict:
    """python-chess's drawing taken apart: the pieces, and an empty board from either side."""
    everything = chess.Board("kqrbnp2/KQRBNP2/8/8/8/8/8/8 w - - 0 1")
    defs = re.search(r"<defs>(.*?)</defs>", chess.svg.board(everything), re.S)[1]
    empty = {
        side: re.sub(
            r"<desc>.*?</desc>|<defs>.*?</defs>|<defs ?/>",
            "",
            chess.svg.board(None, orientation=side == "white", colors=app.BOARD_COLORS),
            flags=re.S,
        )
        for side in ("white", "black")
    }
    return {
        "pieces": defs,
        "empty": empty,
        "last": [app.BOARD_COLORS["square light lastmove"], app.BOARD_COLORS["square dark lastmove"]],
    }


def styles() -> str:
    """app.py's own style sheet (it writes one when imported), the board's and the site's."""
    return "\n".join([app.STYLE, chessboard.CSS, (WEB / "site.css").read_text(encoding="utf-8")])


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build the GitHub Pages site in docs/.")
    parser.add_argument("--out", type=Path, default=Path("docs"))
    parser.add_argument("--workers", type=int, default=mp.cpu_count())
    args = parser.parse_args(argv)
    if not app.DB.exists():
        parser.error(f"{app.DB} not found. Run fetch.py and analyze.py first.")

    games = app.load_games.__wrapped__(0)
    total = len(games)
    if not total:
        parser.error(f"{app.DB} has no analysed games yet.")
    out = args.out
    if out.exists():
        shutil.rmtree(out)
    for folder in ("last", "games"):
        (out / folder).mkdir(parents=True)
    (out / ".nojekyll").touch()

    counts = sizes(total)
    jobs = [(n, total, out / "last") for n in reversed(counts)]  # biggest first, so the workers finish together
    with mp.Pool(args.workers, initializer=tag_once) as pool:
        for _ in pool.imap_unordered(save_selection, jobs):
            pass

    written = explain.saved()
    listing, spans, newest, longest = [], {}, None, []
    for i, game in games.iterrows():
        page, key = game_page(game, written), game_key(game)
        (out / "games" / f"{key}.json").write_text(dumps(page), encoding="utf-8")
        newest = newest or page
        listing.append(
            {
                "key": key,
                "date": app.nice_date(game["played_at"], year=False),
                "result": game["my_result"],
                "word": app.RESULT_WORD.get(game["my_result"], game["result"]),
                "opponent": game["opponent"],
                "accuracy": None if app.pd.isna(game["accuracy"]) else round(game["accuracy"], 4),
                "type": game["time_class"],
                "day": (game["played_at"] or "")[:10],
                "theirs": None if app.pd.isna(game["opponent_accuracy"]) else round(game["opponent_accuracy"], 1),
                "blunders": int(game["blunders"]),
                "rating": None if app.pd.isna(game["my_rating"]) else int(game["my_rating"]),
                "strength": None if app.pd.isna(game["opponent_rating"]) else int(game["opponent_rating"]),
                "opening": game["opening"] or "",
            }
        )
        if not longest:
            longest = app.load_moves.__wrapped__(game["id"], 0)
    for n in counts:
        spans[n] = app.date_span(games["played_at"].iloc[n - 1], games["played_at"].iloc[0])

    (out / "board.js").write_text(chessboard.JS, encoding="utf-8")
    for file in WEB.glob("*.js"):
        shutil.copy(file, out / file.name)
    for folder in ("engine", "fonts", "puzzles", "openings"):
        shutil.copytree(WEB / folder, out / folder)
    for level in ("easy", "medium", "hard", "expert"):
        file = out / "puzzles" / f"{level}.json"
        puzzles = json.loads(file.read_text(encoding="utf-8"))
        for puzzle in puzzles:
            if text := words(written.get(explain.puzzle_key(puzzle))):
                puzzle["why"] = text
        file.write_text(dumps(puzzles), encoding="utf-8")
    mine = my_puzzles(games, written)
    (out / "puzzles" / "mine.json").write_text(dumps(mine), encoding="utf-8")
    (out / "openings" / "mine.json").write_text(dumps(my_openings(games)), encoding="utf-8")
    digest = hashlib.sha1()
    for file in sorted(out.rglob("*.js*")):
        digest.update(file.read_bytes())
    version = digest.hexdigest()[:10]  # in every address, so a new build is never mixed with a cached old one

    data = {
        "version": version,
        "me": newest_player(games),
        "puzzles": {
            "mine": len(mine["puzzles"]),
            "motifs": mine["motifs"],
            "themes": json.loads((WEB / "puzzles" / "themes.json").read_text(encoding="utf-8")),
        },
        "games": listing,
        "spans": spans,
        "presets": [n for n in app.PRESETS if n < total],
        "every": EVERY,
        "step": STEP,
        "close": app.T.inaccuracy,  # a guess that costs less than this is about as good
        "newest": newest,
        "board": board_parts(),
        "winChart": win_chart(longest),
        "words": {
            "guess": app.GUESS_WORDS,
            "try": {k: markdown(v) for k, v in app.TRY_WORDS.items()},
            "hint": app.BOARD_HINT,
        },
        "colors": {"arrow": ARROW, "mine": "#f4f4f4", "theirs": "#3a3a3a"},
    }
    text = (WEB / "index.html").read_text(encoding="utf-8")
    for name, value in {
        "%STYLE%": styles(),
        "%VERSION%": version,
        "%PIECES%": data["board"].pop("pieces"),
        "%TOTAL%": f"{total:,}",
        "%ME%": html.escape(data["me"]),
        "%INITIAL%": html.escape(data["me"][0].upper()),
        "%IMPORTS%": ", ".join(f'"{name}": "./{name}.js?v={version}"' for name in MODULES),
        "%PRELOADS%": "\n".join(f'<link rel="modulepreload" href="./{name}.js?v={version}">' for name in MODULES),
        "%HINT%": html.escape(app.BOARD_HINT),
        "%DATA%": dumps(data).replace("<", "\\u003c"),  # so no text in it can end the script element
    }.items():
        text = text.replace(name, value)
    (out / "index.html").write_text(text, encoding="utf-8")

    size = sum(f.stat().st_size for f in out.rglob("*") if f.is_file())
    print(f"{total} game(s), {len(counts)} selections from {app.DB}")
    print(f"Built {out}/ ({size / 1e6:.1f} MB). Commit and push it to publish.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
