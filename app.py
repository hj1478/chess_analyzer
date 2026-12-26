"""Browse analysed games and statistics.

    streamlit run app.py

Reads data/analysis.db (written by analyze.py). The "Re-analyze" button uses
the engine settings in config.toml. build_site.py calls the functions here to
write the pages of the GitHub Pages site, so wording and charts are the same in both.
"""

from __future__ import annotations

import html
import math
import re
import sqlite3
from datetime import datetime
from pathlib import Path

import altair as alt
import chess
import chess.engine
import pandas as pd
import streamlit as st

import analyze
import board as chessboard
import lessons
import patterns
import report

DB = Path("data/analysis.db")
CONFIG = Path("config.toml")
SMALL_SAMPLE = 30  # below this many games, statistics are flagged as noisy
PRESETS = (10, 25, 50, 100, 200)  # "most recent N games" choices offered in the sidebar

# Move classes, best to worst: (fill, text colour on that fill, annotation glyph).
# The glyph means the error classes never rely on colour alone.
CLASSES = {
    "Best": ("#0aac23", "#ffffff", ""),
    "Excellent": ("#00b894", "#0b0b0b", ""),
    "Good": ("#9c9c9c", "#0b0b0b", ""),
    "Inaccuracy": ("#fbb315", "#0b0b0b", "?!"),
    "Mistake": ("#f18a59", "#0b0b0b", "?"),
    "Blunder": ("#dc3c3d", "#ffffff", "??"),
}
ERRORS = ["Inaccuracy", "Mistake", "Blunder"]
RESULT_WORD = {"win": "Win", "draw": "Draw", "loss": "Loss"}

MOTIF_HELP = {
    "hung_piece": "You left a piece where it could simply be taken.",
    "missed_mate": "You had a forced checkmate and played something else.",
    "allowed_mate": "Your move let the opponent force checkmate.",
    "allowed_fork": "Your move let one enemy piece attack two of yours at once.",
    "allowed_pin": "Your move let a piece get pinned in front of something more valuable.",
    "missed_capture": "The opponent left a piece hanging and you did not take it.",
    "missed_fork": "You could have attacked two pieces at once and won material.",
    "missed_pin": "You could have pinned a piece and won material.",
    "lost_endgame": "Games you lost after being level or better at move 40 or later.",
}
MOTIF_TIP = {
    "hung_piece": "Before every move, ask: after this, can any of my pieces be taken for free?",
    "missed_mate": "When the enemy king is exposed, look at every check before anything else.",
    "allowed_mate": "Before every move, look at every check your opponent would have next.",
    "allowed_fork": "Watch for knight and pawn moves that hit two of your pieces, and for checks that also attack one.",
    "allowed_pin": "Avoid leaving a piece in front of your king or queen on an open line.",
    "missed_capture": "Each turn, check what your opponent's last move left undefended.",
    "missed_fork": "Look for moves that attack two things at once, starting with checks.",
    "missed_pin": "Look for enemy pieces lined up in front of their king or queen.",
    "lost_endgame": "Practise basic endgames: bring your king forward and push passed pawns.",
}
# Said about a move tried on a practice position, by lessons.check_guess's answer.
GUESS_WORDS = {
    "best": "Yes, {move} is the engine's choice too.",
    "mate": "{move} is checkmate. That wins on the spot.",
    "played": "{move} is what you played in the game. Try again.",
    "other": "{move} is not the engine's first choice. It may still be playable. Try another, or show the answer.",
}
# Said about my own moves tried from a position of a game.
TRY_WORDS = {
    "mate": "**That is checkmate.**",
    "draw": "**That is a draw.**",
    "line": "This is the engine's best line. The blue arrow shows how it goes on.",
    "line_end": "This is the engine's best line, and its analysis ends here.",
    "off": "The engine has not looked at this line, so there is no evaluation. Its choice at the start was **{best}**.",
    "unknown": "The engine has not looked at this line, so there is no evaluation.",
}
BOARD_HINT = "Drag a piece, or click it and then a square, to try your own moves for either side."
# What a blunder cost, from the fall in the engine's evaluation (centipawns, capped at +/-10 pawns a side).
COSTS = ["A pawn or two", "A knight or bishop", "A rook", "A queen or the game"]
COST_BINS = [0, 200, 400, 700, float("inf")]
CLOCK_WORDS = {
    "<10s": "under 10 sec",
    "10-30s": "10-30 sec",
    "30-60s": "30-60 sec",
    "1-3min": "1-3 min",
    "3min+": "over 3 min",
}
MATE_SCORE = 9000  # evaluations at or beyond this are forced mates

st.set_page_config(page_title="Chess analyzer", page_icon="♟️", layout="wide")
DARK = getattr(getattr(st.context, "theme", None), "type", "light") == "dark"
SURFACE = "#0e1117" if DARK else "#ffffff"
INK = "#efefef" if DARK else "#191919"
INK_2 = "#9c9c9c" if DARK else "#666666"
GRID = "#303030" if DARK else "#e7e7e7"
TINT = "#14263a" if DARK else "#eef5fd"  # background of the answer boxes
SERIES = ["#338ced", "#e76624", "#00a888"] if DARK else ["#257de0", "#f47230", "#00b894"]
TREND = SERIES[:2]  # the moving average, and the trendline through it
BOARD_COLORS = {
    "square light": "#e9edf0",
    "square dark": "#8fa5b3",
    "square light lastmove": "#f3e58a",
    "square dark lastmove": "#c9bb5a",
    "margin": SURFACE,
    "coord": INK_2,
}

try:
    CFG = analyze.load_config(CONFIG) if CONFIG.exists() else analyze.Config()
except Exception:  # a broken config must not take the viewer down
    CFG = analyze.Config()
T = CFG.thresholds

STYLE = f"""
    .block-container {{ padding-top: 2.2rem; }}
    .ca-chip {{ display:inline-flex; align-items:center; gap:6px; margin:0 12px 4px 0; white-space:nowrap;
               font-size:0.88rem; color:{INK}; }}
    .ca-dot {{ display:inline-block; width:10px; height:10px; border-radius:50%; flex:none; }}
    .ca-answer {{ border-left:4px solid {SERIES[0]}; background:{TINT}; color:{INK}; padding:10px 14px;
                 border-radius:0 6px 6px 0; margin:2px 0 14px; font-size:1.02rem; line-height:1.5; }}
    .ca-muted {{ color:{INK_2}; font-size:0.85rem; }}
    .ca-moves {{ columns: 150px auto; column-gap: 18px; font-size:0.92rem; color:{INK}; }}
    .ca-moves div {{ break-inside: avoid; display:flex; gap:4px; padding:1px 0; }}
    .ca-moves .n {{ color:{INK_2}; width:2.2em; text-align:right; flex:none; }}
    .ca-moves .m {{ flex:1; padding:1px 6px; border-radius:4px; white-space:nowrap; }}
    .ca-moves .mine {{ font-weight:600; }}
    .ca-moves .now {{ background:{GRID}; outline:1px solid {INK_2}; }}
"""
st.markdown(f"<style>{STYLE}</style>", unsafe_allow_html=True)


# -------------------------------------------------------------------- data


@st.cache_data(show_spinner=False)
def load_games(stamp: float) -> pd.DataFrame:
    with sqlite3.connect(DB) as conn:
        return pd.read_sql_query(
            "SELECT id, url, white, black, my_color, opponent, my_rating, opponent_rating, result, my_result,"
            " played_at, time_control, time_class, eco, opening, chess960, plies, accuracy, opponent_accuracy,"
            " engine, depth, time_limit, (SELECT COUNT(*) FROM moves WHERE game_id = games.id AND mine = 1"
            " AND classification = 'Blunder') AS blunders FROM games ORDER BY played_at DESC, id",
            conn,
        )


@st.cache_data(show_spinner=False)
def load_moves(game_id: str, stamp: float) -> list[dict]:
    with sqlite3.connect(DB) as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute("SELECT * FROM moves WHERE game_id = ? ORDER BY ply", (game_id,)).fetchall()
    return [dict(row) for row in rows]


@st.cache_data(show_spinner="Crunching the numbers...")
def load_stats(stamp: float, last: int | None) -> dict:
    """Everything the statistics tab shows, for my `last` most recent games (None = all)."""
    games, moves = report.load(DB, last)
    findings, blunders, matched = patterns.find_patterns(patterns.load_rows(DB, last))
    motifs = [
        {
            "motif": motif,
            "count": len(group),
            "examples": [{"url": f.url, "move": f.move_label, "detail": f.detail} for f in group[:3]],
        }
        for motif, group in patterns.rank(findings)
    ]
    quality = moves["classification"].value_counts().reindex(list(CLASSES), fill_value=0)

    def results(keys: list[str], top: int | None = None) -> pd.DataFrame:
        out = games.groupby(keys).agg(
            games=("id", "size"), won=("my_result", lambda r: int((r == "win").sum())), accuracy=("accuracy", "mean")
        )
        out["won_pct"] = 100 * out["won"] / out["games"]
        return out.reset_index().sort_values("games", ascending=False, kind="stable", ignore_index=True).head(top)

    by_type = results(["time_class", "time_control"])
    by_type["time_control"] = by_type["time_class"] + ", " + by_type["time_control"].map(nice_time_control)
    openings = results(["opening"], top=10)

    blunder_moves = moves[moves["blunder"]]
    cost = pd.cut(blunder_moves["eval_drop"].clip(lower=0), COST_BINS, labels=COSTS, right=False)
    costs = cost.value_counts().reindex(COSTS, fill_value=0).rename_axis("cost").reset_index(name="blunders")
    costs["cost"] = costs["cost"].astype(str)

    with sqlite3.connect(DB) as conn:
        opponent_blunders = conn.execute(
            f"SELECT COUNT(*) FROM moves WHERE mine = 0 AND classification = 'Blunder'"
            f" AND game_id IN ({report.RECENT_GAMES})",
            (-1 if last is None else last,),
        ).fetchone()[0]
    return {
        "opponent_blunders": opponent_blunders,
        "by_type": by_type,
        "by_colour": results(["my_color"]),
        "openings": openings,
        "costs": costs,
        "tables": report.build(DB, last),
        "motifs": motifs,
        "blunders": blunders,
        "matched": matched,
        "quality": {name: int(count) for name, count in quality.items()},
    }


@st.cache_data(show_spinner="Preparing your lessons...")
def load_lessons(stamp: float, last: int | None) -> tuple[list, list]:
    """(tactical lessons, repeated opening slips) from my `last` most recent games (None = all)."""
    rows = patterns.load_rows(DB, last)
    ids = list(dict.fromkeys(row["game_id"] for row in rows))  # oldest game first
    sans: dict[str, list[str]] = {}
    with sqlite3.connect(DB) as conn:
        for game_id, san in conn.execute(
            f"SELECT game_id, san FROM moves WHERE game_id IN ({report.RECENT_GAMES}) ORDER BY game_id, ply",
            (-1 if last is None else last,),
        ):
            sans.setdefault(game_id, []).append(san)
    return lessons.tactical_lessons(rows, ids), lessons.opening_slips(rows, sans)


def reanalyze(game: pd.Series, depth: int) -> None:
    """Analyse one game again at `depth` and replace its rows."""
    with sqlite3.connect(DB) as conn:
        pgn = conn.execute("SELECT pgn FROM games WHERE id = ?", (game["id"],)).fetchone()[0]
    me = game["white"] if game["my_color"] == "white" else game["black"]
    engine = analyze.open_engine(CFG)
    try:
        row, moves = analyze.analyze_game(engine, pgn, me, chess.engine.Limit(depth=depth), T)
    finally:
        engine.quit()
    conn = analyze.connect(DB)
    try:
        analyze.save_game(conn, row, moves)
    finally:
        conn.close()


# ----------------------------------------------------------- small helpers


def nice_date(value: str | None, year: bool = True) -> str:
    try:
        day = datetime.strptime((value or "")[:10], "%Y-%m-%d")
    except ValueError:
        return "unknown date"
    return f"{day.day} {day.strftime('%b %Y' if year else '%b')}"


def date_span(first: str | None, last: str | None) -> str:
    start, end = nice_date(first), nice_date(last)
    return start if start == end else f"{start} to {end}"


def nice_month(value: str) -> str:
    try:
        return datetime.strptime(value, "%Y-%m").strftime("%b %Y")
    except ValueError:
        return value


def nice_time_control(tc: str | None) -> str:
    """'600' -> '10 min', '180+2' -> '3 min + 2s', '1/86400' -> '1 day per move'."""
    if not tc or tc == "unknown":
        return "unknown"
    if "/" in tc:
        days = int(tc.split("/")[1]) / 86400
        return f"{days:g} day{'s' if days != 1 else ''} per move"
    base_time, _, inc = tc.partition("+")
    if not base_time.isdigit():
        return tc
    minutes = int(base_time) / 60
    text = f"{minutes:g} min" if minutes >= 1 else f"{base_time}s"
    return f"{text} + {inc}s" if inc else text


def move_label(row: dict) -> str:
    return f"{row['move_number']}{'.' if row['color'] == 'white' else '...'} {row['san']}"


def eval_label(cp: int, mate: int | None) -> str:
    if mate is not None:
        return ("-" if cp < 0 else "+") + f"M{abs(mate)}" if mate else "mate"
    return f"{cp / 100:+.1f}"


def dot(color: str) -> str:
    return f'<span class="ca-dot" style="background:{color}"></span>'


def chip(name: str, count: int | None = None) -> str:
    glyph = CLASSES[name][2]
    number = "" if count is None else f" <b>{count}</b>"
    return f'<span class="ca-chip">{dot(CLASSES[name][0])}{name}{" " + glyph if glyph else ""}{number}</span>'


def segmented_bar(parts: list[tuple[str, float, str, str]]) -> str:
    """One whole split into parts: (name, value, fill, text colour). Shares are printed where they fit."""
    total = sum(value for _, value, _, _ in parts) or 1
    blocks, legend = [], []
    for name, value, fill, ink in parts:
        share = 100 * value / total
        if value:
            label = f"{share:.0f}%" if share >= 6 else ""
            blocks.append(
                f'<div title="{name}: {value:,.0f} moves ({share:.1f}%)" style="flex:{value} 1 0;background:{fill};'
                f"color:{ink};height:28px;border-radius:4px;font-size:0.8rem;line-height:28px;padding-left:6px;"
                f'overflow:hidden">{label}</div>'
            )
        legend.append(f'<span class="ca-chip">{dot(fill)}{name} <span class="ca-muted">{value:,.0f}</span></span>')
    summary = ", ".join(f"{name} {value:,.0f}" for name, value, _, _ in parts)
    return (
        f'<div role="img" aria-label="{summary}" style="display:flex;gap:2px;margin:4px 0 8px">{"".join(blocks)}</div>'
        f"<div>{''.join(legend)}</div>"
    )


# ------------------------------------------------------------------ charts


def base(chart: alt.Chart, height: int | alt.Step = 240) -> alt.Chart:
    return (
        chart.properties(height=height)
        .configure(background=SURFACE)
        .configure_view(stroke=None)
        .configure_axis(
            gridColor=GRID,
            domainColor=GRID,
            tickColor=GRID,
            labelColor=INK_2,
            titleColor=INK_2,
            labelFontSize=12,
            titleFontSize=12,
            titleFontWeight="normal",
        )
        .configure_legend(labelColor=INK_2, titleColor=INK_2, labelFontSize=12)
    )


def tooltips(data: pd.DataFrame, names: dict[str, str]) -> list[alt.Tooltip]:
    tips = []
    for column, title in names.items():
        if pd.api.types.is_float_dtype(data[column]):
            tips.append(alt.Tooltip(f"{column}:Q", title=title, format=".1f"))
        elif pd.api.types.is_numeric_dtype(data[column]):
            tips.append(alt.Tooltip(f"{column}:Q", title=title))
        else:
            tips.append(alt.Tooltip(f"{column}:N", title=title))
    return tips


def bar_chart(
    data: pd.DataFrame,
    category: str,
    value: str,
    value_title: str,
    order: list[str],
    names: dict[str, str],
    fmt: str = ".1f",
) -> alt.Chart:
    """One measure across a few categories: one hue, value at the bar end."""
    y = alt.Y(
        f"{category}:N",
        sort=order,
        title=None,
        axis=alt.Axis(grid=False, labelFontSize=13, labelColor=INK, labelLimit=220),
    )
    x = alt.X(f"{value}:Q", title=value_title, axis=alt.Axis(grid=True, tickCount=5))
    bars = (
        alt.Chart(data)
        .mark_bar(size=20, color=SERIES[0], cornerRadiusEnd=4)
        .encode(x=x, y=y, tooltip=tooltips(data, names))
    )
    labels = (
        alt.Chart(data)
        .mark_text(align="left", dx=6, color=INK, fontSize=13)
        .encode(x=x, y=y, text=alt.Text(f"{value}:Q", format=fmt))
    )
    return base(bars + labels, height=alt.Step(36))


def trend_chart(values: list[float], dates: list[str], title: str, fmt: str = ".0f") -> alt.Chart:
    """A moving average and the straight trendline through every game, oldest to newest."""
    window = lessons.average_window(len(values))
    line = lessons.trend(values)
    names = [f"average of {window} games", "trendline"]
    data = pd.DataFrame(
        {
            "game": range(1, len(values) + 1),
            "average": lessons.moving_average(values, window),
            "date": [nice_date(d) for d in dates],
        }
    ).dropna(subset=["average"])
    ends = pd.DataFrame({"game": [1, len(values)], "value": [line.start, line.end]})
    low = min(data["average"].min(), line.start, line.end)
    high = max(data["average"].max(), line.start, line.end)
    pad = max((high - low) * 0.15, 0.2)
    x = alt.X("game:Q", title="your games, oldest to newest", axis=alt.Axis(grid=False, tickCount=6))
    scale = alt.Scale(domain=[max(0, low - pad), high + pad], nice=True, zero=False)
    color = alt.Color(
        "series:N",
        scale=alt.Scale(domain=names, range=TREND),
        title=None,
        legend=alt.Legend(orient="top", symbolStrokeWidth=3),
    )
    y = alt.Y("average:Q", title=title, scale=scale, axis=alt.Axis(tickCount=5))
    tip = [
        alt.Tooltip("date:N", title="up to"),
        alt.Tooltip("average:Q", title=names[0], format=".1f"),
        alt.Tooltip("game:Q", title="game"),
    ]
    average = alt.Chart(data.assign(series=names[0]))
    straight = alt.Chart(ends.assign(series=names[1]))
    y_end = alt.Y("value:Q", scale=scale)
    chart = alt.layer(
        average.mark_line(strokeWidth=1.5, opacity=0.75).encode(x=x, y=y, color=color),
        straight.mark_line(strokeWidth=3).encode(x=x, y=y_end, color=color),
        straight.transform_filter("datum.game == 1")
        .mark_text(dy=-12, align="left", fontSize=13, fontWeight="bold", color=INK)
        .encode(x=x, y=y_end, text=alt.Text("value:Q", format=fmt)),
        straight.transform_filter("datum.game > 1")
        .mark_text(dy=-12, align="right", fontSize=13, fontWeight="bold", color=INK)
        .encode(x=x, y=y_end, text=alt.Text("value:Q", format=fmt)),
        average.mark_point(size=80, opacity=0).encode(x=x, y=y, tooltip=tip),
    )
    return base(chart, height=250)


def rating_chart(games: pd.DataFrame) -> alt.Chart:
    """My chess.com rating after each game, one line per game type. `games` is oldest first."""
    kinds = [kind for kind in ("blitz", "rapid", "bullet") if kind in set(games["time_class"])]
    data = games.assign(day=pd.to_datetime(games["played_at"]))
    chart = (
        alt.Chart(data)
        .mark_line(strokeWidth=2)
        .encode(
            x=alt.X("day:T", title=None, axis=alt.Axis(grid=False, format="%-d %b", tickCount=6)),
            y=alt.Y("my_rating:Q", title="rating", scale=alt.Scale(zero=False, nice=True), axis=alt.Axis(tickCount=5)),
            color=alt.Color(
                "time_class:N",
                scale=alt.Scale(domain=kinds, range=SERIES[: len(kinds)]),
                title=None,
                legend=alt.Legend(orient="top", symbolStrokeWidth=3),
            ),
            tooltip=[
                alt.Tooltip("day:T", title="date", format="%-d %b %Y"),
                alt.Tooltip("time_class:N", title="type"),
                alt.Tooltip("my_rating:Q", title="rating"),
            ],
        )
    )
    return base(chart, height=250)


def win_chart(moves: list[dict], ply: int) -> alt.Chart:
    """My win chance after every move, with my errors marked."""
    points = [{"x": 0.0, "win": moves[0]["win_before"], "move": "the start", "quality": None}]
    for row in moves:
        error = row["classification"] if row["mine"] and row["classification"] in ERRORS else None
        points.append({"x": row["ply"] / 2, "win": row["win_after"], "move": move_label(row), "quality": error})
    data = pd.DataFrame(points)
    x = alt.X(
        "x:Q",
        title="move",
        axis=alt.Axis(grid=False, tickMinStep=1),
        scale=alt.Scale(domain=[0, max(1, len(moves) / 2)], nice=False),
    )
    y = alt.Y(
        "win:Q",
        title="your chance of winning %",
        scale=alt.Scale(domain=[0, 100]),
        axis=alt.Axis(values=[0, 25, 50, 75, 100]),
    )
    tip = [alt.Tooltip("move:N", title="after"), alt.Tooltip("win:Q", title="your chance of winning %", format=".0f")]
    line = alt.Chart(data)
    errors = (
        alt.Chart(data[data["quality"].notna()])
        .mark_point(size=90, filled=True, opacity=1, stroke=SURFACE, strokeWidth=1.5)
        .encode(
            x=x,
            y=y,
            color=alt.Color(
                "quality:N",
                scale=alt.Scale(domain=ERRORS, range=[CLASSES[e][0] for e in ERRORS]),
                title="Your errors",
                legend=alt.Legend(orient="top", symbolSize=110, labelFontSize=13, labelColor=INK),
            ),
            shape=alt.Shape(
                "quality:N",
                scale=alt.Scale(domain=ERRORS, range=["circle", "triangle-up", "diamond"]),
                title="Your errors",
            ),
            tooltip=tip + [alt.Tooltip("quality:N", title="your move was")],
        )
    )
    chart = alt.layer(
        alt.Chart(pd.DataFrame({"y": [50]})).mark_rule(color=INK_2, strokeWidth=1, opacity=0.6).encode(y="y:Q"),
        line.mark_area(color=SERIES[0], opacity=0.1).encode(x=x, y=y),
        line.mark_line(color=SERIES[0], strokeWidth=2).encode(x=x, y=y),
        line.mark_point(size=60, opacity=0).encode(x=x, y=y, tooltip=tip),
        alt.Chart(pd.DataFrame({"x": [ply / 2]})).mark_rule(color=INK, strokeWidth=1.5).encode(x="x:Q"),
        errors,
    )
    return base(chart, height=320)


# ------------------------------------------------------------ game viewer


def position(moves: list[dict], ply: int, chess960: bool) -> tuple[chess.Board, dict]:
    """Board after `ply` moves and what the engine said about that position."""
    if not moves:
        return chess.Board(), {"eval": 0, "mate": None, "line": None}
    if ply < len(moves):
        row = moves[ply]
        board = chess.Board(row["fen"], chess960=chess960)
        return board, {"eval": row["eval_before"], "mate": row["mate_before"], "line": row["best_line"]}
    row = moves[-1]
    board = chess.Board(row["fen"], chess960=chess960)
    board.push_uci(row["uci"])
    return board, {"eval": row["eval_after"], "mate": row["mate_after"], "line": row["refutation_line"]}


def eval_bar(cp: int | None, my_color: str) -> dict:
    """The bar beside the board: my share at the bottom, in my colour. Grey when there is no evaluation."""
    if cp is None:
        return {"title": "No evaluation for this position", "parts": [(1, "#d9d9d9")]}
    mine = analyze.win_prob(cp)
    my_fill, their_fill = ("#f4f4f4", "#3a3a3a") if my_color == "white" else ("#3a3a3a", "#f4f4f4")
    return {
        "title": f"Your chance of winning {mine:.0f}%",
        "parts": [(round(100 - mine, 2), their_fill), (round(mine, 2), my_fill)],
    }


def eval_words(cp: int, mate: int | None) -> str:
    return (
        f'<div class="ca-muted">Engine evaluation <b style="color:{INK}">{eval_label(cp, mate)}</b> from your side · '
        f'your chance of winning <b style="color:{INK}">{analyze.win_prob(cp):.0f}%</b></div>'
    )


# Trying my own moves: st.session_state.tried holds the moves (UCI) made on the board from the game's current position.


def try_move(uci: str, ply: int, game_move: str | None) -> None:
    """A move was made on the board: follow the game if it is the game's move, else start or extend my own line."""
    if not st.session_state.tried and uci == game_move:
        go_to(ply + 1)
    else:
        st.session_state.tried = [*st.session_state.tried, uci]


def take_back() -> None:
    st.session_state.tried = st.session_state.tried[:-1]


def stop_trying() -> None:
    st.session_state.tried = []


def tried_panel(start: chess.Board, now: chess.Board, tried: list[chess.Move], engine_line: list[str]) -> None:
    """What is known about the moves I am trying."""
    st.markdown(f"**You are trying:** {start.variation_san(tried)}")
    following = [move.uci() for move in tried] == engine_line[: len(tried)]
    if now.is_checkmate():
        words = TRY_WORDS["mate"]
    elif now.is_stalemate() or now.is_insufficient_material():
        words = TRY_WORDS["draw"]
    elif following:
        words = TRY_WORDS["line" if len(tried) < len(engine_line) else "line_end"]
    elif engine_line:
        words = TRY_WORDS["off"].format(best=start.san(chess.Move.from_uci(engine_line[0])))
    else:
        words = TRY_WORDS["unknown"]
    st.markdown(words)
    back, leave = st.columns(2)
    back.button("Take back", icon=":material/undo:", on_click=take_back, width="stretch")
    leave.button("Back to the game", icon=":material/close:", on_click=stop_trying, width="stretch", type="primary")


def move_list(moves: list[dict], ply: int) -> str:
    by_turn: dict[int, dict[str, dict]] = {}
    for row in moves:
        by_turn.setdefault(row["move_number"], {})[row["color"]] = row
    lines = []
    for number, pair in by_turn.items():
        cells = ""
        for colour in ("white", "black"):
            row = pair.get(colour)
            if row is None:
                cells += '<span class="m"></span>'
                continue
            name = row["classification"]
            classes = "m" + (" mine" if row["mine"] else "") + (" now" if row["ply"] == ply else "")
            cells += (
                f'<span class="{classes}" title="{name}, {row["win_drop"]:.0f} points of win chance lost">'
                f"{dot(CLASSES[name][0])} {html.escape(row['san'])}{CLASSES[name][2]}</span>"
            )
        lines.append(f'<div><span class="n">{number}.</span>{cells}</div>')
    legend = "".join(chip(name) for name in CLASSES)
    return (
        f'<div class="ca-moves">{"".join(lines)}</div>'
        f'<div class="ca-muted" style="margin-top:10px">{legend}<br>Your moves are in bold.</div>'
    )


def go_to(ply: int) -> None:
    st.session_state.ply = ply
    stop_trying()


def search_limit(game: pd.Series) -> str:
    return f"depth {int(game['depth'])}" if pd.notna(game["depth"]) else f"{game['time_limit']}s per position"


def describe(row: dict, verb: str) -> str:
    """One sentence about a played move. Win chances are stored from your side."""
    name = row["classification"]
    who = "You" if row["mine"] else "Your opponent"
    text = f"{who} {verb} **{move_label(row)}{CLASSES[name][2]}** · {name}"
    if name != "Best" and row["best_move_san"]:
        before, after = row["win_before"], row["win_after"]
        moved = "fell" if after < before else "rose"
        text += (
            f" · your chance of winning {moved} from {before:.0f}% to {after:.0f}%; "
            f"the engine preferred **{row['best_move_san']}**"
        )
    return text


def game_header(game: pd.Series, moves: list[dict]) -> None:
    result = RESULT_WORD.get(game["my_result"], game["result"])
    rating = f" ({int(game['opponent_rating'])})" if pd.notna(game["opponent_rating"]) else ""
    st.subheader(f"{result} vs {game['opponent']}{rating}")
    opening = " ".join(str(part) for part in (game["eco"], game["opening"]) if part and part != "unknown")
    st.caption(
        f"{nice_date(game['played_at'])} · {game['time_class'] or 'unknown'}, {nice_time_control(game['time_control'])}"
        f" · you played {game['my_color']} · {opening or 'unknown opening'}"
    )
    mine_col, theirs_col, quality_col = st.columns([1.2, 1.4, 5], vertical_alignment="center")
    if pd.notna(game["accuracy"]):
        mine_col.metric("Your accuracy", f"{game['accuracy']:.0f}%")
    if pd.notna(game["opponent_accuracy"]):
        theirs_col.metric("Opponent's accuracy", f"{game['opponent_accuracy']:.0f}%")
    counts = "".join(chip(name, sum(1 for m in moves if m["mine"] and m["classification"] == name)) for name in CLASSES)
    quality_col.markdown(
        f'<div class="ca-muted" style="margin-bottom:4px">Your moves in this game</div>{counts}', unsafe_allow_html=True
    )


def game_verdict(game: pd.Series, moves: list[dict], games: pd.DataFrame) -> None:
    """How this game's accuracy compares with my usual, what cost the most, and what to learn from it."""
    if pd.isna(game["accuracy"]):
        return
    others = list(games.loc[games["id"] != game["id"], "accuracy"].dropna())
    if len(others) >= 10:
        beats = lessons.better_than(game["accuracy"], others)
        usual = sum(others) / len(others)
        verdict = (
            "One of your best games"
            if beats >= 80
            else "Better than usual for you"
            if beats >= 60
            else "A typical game for you"
            if beats > 40
            else "Weaker than usual for you"
            if beats > 20
            else "One of your weaker games"
        )
        answer(
            f"**{verdict}.** Your accuracy was {game['accuracy']:.0f}; your average is {usual:.0f}. "
            f"You played more accurately here than in {beats:.0f}% of your other games."
        )
    costly_moves(game, moves)


def costly_moves(game: pd.Series, moves: list[dict]) -> None:
    """The moves that cost me most in this game, and the lesson in them."""
    costly = sorted((m for m in moves if m["mine"] and m["win_drop"] >= T.mistake), key=lambda m: -m["win_drop"])[:3]
    if not costly:
        st.markdown("You made no mistakes or blunders in this game.")
        return
    with st.container(border=True):
        st.markdown("**What cost you most**")
        themes = []
        for row in costly:
            tagged = patterns.tag_move({**row, "chess960": game["chess960"], "force": True})
            if tagged and tagged[0] not in themes:
                themes.append(tagged[0])
            text, button = st.columns([5, 1], vertical_alignment="center")
            reason = f" ({patterns.MOTIFS[tagged[0]].lower()}: {tagged[1]})" if tagged else ""
            text.markdown(
                f"**{move_label(row)}{CLASSES[row['classification']][2]}** took your chance of winning from "
                f"{row['win_before']:.0f}% to {row['win_after']:.0f}%{reason}. Better was **{row['best_move_san']}**."
            )
            button.button("Show me", key=f"show_{game['id']}_{row['ply']}", on_click=go_to, args=(row["ply"] - 1,))
        if themes:
            st.markdown(f"**Lesson from this game:** {MOTIF_TIP[themes[0]]}")


@st.fragment  # so stepping through a game does not redraw the other tabs
def game_tab(game: pd.Series, moves: list[dict], games: pd.DataFrame) -> None:
    last = len(moves)
    if st.session_state.get("game_id") != game["id"]:
        st.session_state.game_id = game["id"]
        st.session_state.ply = 0
        st.session_state.tried = []
    st.session_state.ply = min(st.session_state.get("ply", 0), last)
    ply = st.session_state.ply

    game_header(game, moves)
    game_verdict(game, moves, games)

    board, engine_view = position(moves, ply, bool(game["chess960"]))
    played = moves[ply - 1] if ply else None
    upcoming = moves[ply] if ply < last else None

    engine_line = engine_view["line"].split() if engine_view["line"] else []
    shown, tried = board.copy(stack=False), []
    for uci in st.session_state.tried:
        try:
            tried.append(shown.push_uci(uci))
        except ValueError:  # not legal here: keep what was
            break
    st.session_state.tried = [move.uci() for move in tried]
    on_line = st.session_state.tried == engine_line[: len(tried)]  # also true before anything is tried
    arrow = engine_line[len(tried)] if on_line and len(tried) < len(engine_line) else None

    # Jumps land on the position *before* the error, where the arrow shows the better move.
    my_errors = [m["ply"] - 1 for m in moves if m["mine"] and m["classification"] in ("Mistake", "Blunder")]
    previous_error = max((p for p in my_errors if p < ply), default=None)
    next_error = min((p for p in my_errors if p > ply), default=None)

    board_col, side_col = st.columns([6, 5], gap="large")
    with board_col:
        chessboard.play_board(
            shown,
            key="board_game",
            on_move=lambda uci: try_move(uci, ply, upcoming["uci"] if upcoming else None),
            white_below=game["my_color"] == "white",
            colors=BOARD_COLORS,
            size=530,
            label="chess board",
            arrow=(arrow, SERIES[0] + "d0") if arrow else None,
            lastmove=tried[-1] if tried else chess.Move.from_uci(played["uci"]) if played else None,
            bar=eval_bar(engine_view["eval"] if on_line else None, game["my_color"]),
        )
        if on_line:
            st.markdown(eval_words(engine_view["eval"], engine_view["mate"]), unsafe_allow_html=True)
        st.caption(BOARD_HINT)
        first, prev, nxt, end = st.columns(4)
        first.button(
            "First", icon=":material/first_page:", on_click=go_to, args=(0,), disabled=ply == 0, width="stretch"
        )
        prev.button(
            "Prev", icon=":material/chevron_left:", on_click=go_to, args=(ply - 1,), disabled=ply == 0, width="stretch"
        )
        nxt.button(
            "Next",
            icon=":material/chevron_right:",
            on_click=go_to,
            args=(ply + 1,),
            disabled=ply == last,
            width="stretch",
            type="primary",
        )
        end.button(
            "Last", icon=":material/last_page:", on_click=go_to, args=(last,), disabled=ply == last, width="stretch"
        )
        back, forward = st.columns(2)
        back.button(
            "Your previous error",
            icon=":material/undo:",
            on_click=go_to,
            args=(previous_error,),
            disabled=previous_error is None,
            width="stretch",
        )
        forward.button(
            "Your next error",
            icon=":material/redo:",
            on_click=go_to,
            args=(next_error,),
            disabled=next_error is None,
            width="stretch",
        )
        st.caption("The error buttons stop one move before a mistake or blunder, so the arrow shows the better move.")
        if last:
            st.slider("Move", 0, last, key="ply", label_visibility="collapsed", on_change=stop_trying)

    with side_col:
        if tried:
            with st.container(border=True):
                tried_panel(board, shown, tried, engine_line)
        with st.container(border=True):
            st.markdown(describe(played, "played") if played else "**Start position**")
            if upcoming:
                st.markdown(describe(upcoming, "then played"))
            elif board.is_game_over():
                st.markdown("Game over.")
            if engine_view["line"]:
                line = [chess.Move.from_uci(uci) for uci in engine_view["line"].split()]
                try:
                    text = board.variation_san(line)
                except ValueError:
                    text = engine_view["line"]
                st.markdown(
                    '<div class="ca-muted">Engine\'s best line from here (its first move is the blue arrow)</div>',
                    unsafe_allow_html=True,
                )
                st.code(text, language=None, wrap_lines=True)
        st.markdown(move_list(moves, ply), unsafe_allow_html=True)

    if moves:
        st.markdown("#### How the game went")
        st.caption(
            "Your chance of winning after each move. Above the middle line you are better. "
            "The vertical line is the position on the board."
        )
        st.altair_chart(win_chart(moves, ply), width="stretch")

    limit = search_limit(game)
    if game["url"]:
        st.link_button("Open this game on chess.com", game["url"], icon=":material/open_in_new:")
    st.divider()
    depth_col, button_col, _ = st.columns([2, 3, 7], vertical_alignment="bottom")
    current = int(game["depth"]) if pd.notna(game["depth"]) else analyze.DEFAULT_DEPTH
    depth = depth_col.number_input("Depth", min_value=1, max_value=40, value=min(current + 4, 40), step=1)
    if button_col.button(f"Re-analyze at depth {depth}"):
        try:
            with st.spinner(f"Analysing {len(moves) + 1} positions at depth {depth}..."):
                reanalyze(game, int(depth))
        except Exception as exc:  # engine missing, bad config, ...
            st.error(f"Re-analysis failed: {exc}")
        else:
            st.cache_data.clear()
            st.rerun()
    st.caption(f"Current analysis: {game['engine']}, {limit}.")


# ------------------------------------------------------------------ tables

PERCENT_BAR = {"min_value": 0, "max_value": 100}
COLUMNS = {
    "time_control": st.column_config.TextColumn("Game type"),
    "my_color": st.column_config.TextColumn("You played"),
    "month": st.column_config.TextColumn("Month"),
    "opening": st.column_config.TextColumn("Opening", width="large"),
    "phase": st.column_config.TextColumn("Part of the game"),
    "clock_left": st.column_config.TextColumn("Time left on your clock"),
    "cost": st.column_config.TextColumn("What the blunder cost"),
    "games": st.column_config.NumberColumn("Games", format="%d"),
    "won": st.column_config.NumberColumn("Won", format="%d"),
    "won_pct": st.column_config.ProgressColumn("Games won", format="%.0f%%", **PERCENT_BAR),
    "accuracy": st.column_config.ProgressColumn(
        "Accuracy",
        format="%.0f",
        help="0-100: how close your moves were to the engine's best moves. Higher is better.",
        **PERCENT_BAR,
    ),
    "moves": st.column_config.NumberColumn("Your moves", format="%d"),
    "blunders": st.column_config.NumberColumn("Blunders", format="%d"),
    "mistakes": st.column_config.NumberColumn("Mistakes", format="%d"),
    "inaccuracies": st.column_config.NumberColumn("Inaccuracies", format="%d"),
    "blunder_rate_pct": st.column_config.NumberColumn("Blunders in every 100 moves", format="%.1f"),
    "blunders_per_game": st.column_config.NumberColumn("Blunders per game", format="%.1f"),
}


def table(data: pd.DataFrame, columns: list[str]) -> None:
    shown = data[columns]
    st.dataframe(shown, hide_index=True, width="stretch", column_config={name: COLUMNS[name] for name in columns})


# ------------------------------------------------------------------- stats


def answer(text: str) -> None:
    """The one-sentence answer under a section's question (accepts **bold**)."""
    body = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", text)
    st.markdown(f'<div class="ca-answer">{body}</div>', unsafe_allow_html=True)


def one_in(rate_pct: float) -> str:
    """7.2 (per 100 moves) -> 'one move in 14'."""
    if pd.isna(rate_pct) or rate_pct <= 0:
        return "almost never"
    return f"one move in {max(1, round(100 / rate_pct))}"


def times(count: int) -> str:
    return {1: "once", 2: "twice"}.get(count, f"{count:,} times")


def how_often(count: int, games: int) -> str:
    """How often something that happened `count` times in `games` games comes up."""
    if count >= games:
        return f"about {count / games:.1f} times a game"
    every = round(games / count)
    return {1: "almost once a game", 2: "about every other game"}.get(every, f"about once every {every} games")


def clear_gap(a_hits: float, a_n: int, b_hits: float, b_n: int) -> bool:
    """Is the gap between two win rates bigger than chance alone usually gives (about 95%)?"""
    if min(a_n, b_n) < 10:
        return False
    pa, pb = a_hits / a_n, b_hits / b_n
    error = math.sqrt(pa * (1 - pa) / a_n + pb * (1 - pb) / b_n)
    return error > 0 and abs(pa - pb) > 2 * error


def standing(cp: float) -> str:
    """An evaluation from your side, in words."""
    if cp >= MATE_SCORE:
        return "Forced mate for you"
    if cp <= -MATE_SCORE:
        return "Getting mated"
    win = analyze.win_prob(cp)
    return (
        "Winning"
        if win >= 80
        else "Better"
        if win >= 60
        else "Level"
        if win > 40
        else "Worse"
        if win > 20
        else "Losing"
    )


def rushed_blunders(clock: pd.DataFrame) -> dict | None:
    """Blunders with under 30 seconds left, with over 3 minutes left, and in total."""
    if clock["moves"].sum() == 0:
        return None
    by_bucket = clock.set_index("clock_left")["blunders"]
    return {
        "low": int(by_bucket.get("<10s", 0) + by_bucket.get("10-30s", 0)),
        "high": int(by_bucket.get("3min+", 0)),
        "all": int(by_bucket.sum()),
    }


def phase_answer(phases: pd.DataFrame) -> str | None:
    played = phases[phases["moves"] >= 30].set_index("phase")
    if len(played) < 2 or not played["blunders"].sum():
        return None
    worst, best = played["blunder_rate_pct"].idxmax(), played["blunder_rate_pct"].idxmin()
    return (
        f"You blunder most in the **{worst}**: {one_in(played.loc[worst, 'blunder_rate_pct'])} there is a blunder, "
        f"against {one_in(played.loc[best, 'blunder_rate_pct'])} in the {best}."
    )


def clock_answer(clock: pd.DataFrame) -> str | None:
    rushed = rushed_blunders(clock)
    if not rushed or not rushed["all"]:
        return None
    share, calm = 100 * rushed["low"] / rushed["all"], 100 * rushed["high"] / rushed["all"]
    if not rushed["low"]:
        return (
            f"**No.** None of your {rushed['all']:,} blunders came with under 30 seconds left; "
            f"{calm:.0f}% came when you still had more than 3 minutes."
        )
    verdict, only = ("Mostly no", "Only ") if share < 15 else ("Partly", "") if share < 35 else ("Yes", "")
    return (
        f"**{verdict}.** {only}{rushed['low']} of your {rushed['all']:,} blunders ({share:.0f}%) came with under "
        f"30 seconds left; {calm:.0f}% came when you still had more than 3 minutes."
    )


RATING_STEP = 50  # rating points that count as a real move; smaller swings are everyday noise


def rating_moves(games: pd.DataFrame) -> list[tuple[str, float, float]]:
    """(game type, rating at the start, rating now) for every type with enough games. `games` is oldest first."""
    out = []
    for kind, group in games.dropna(subset=["my_rating"]).groupby("time_class", sort=False):
        change = lessons.rating_change(list(group["my_rating"]))
        if change:
            out.append((kind, *change))
    return out


def progress_answer(games: pd.DataFrame) -> str | None:
    """Am I improving? Ratings first, because accuracy alone ignores how strong the opponents were."""
    games = games.dropna(subset=["accuracy"]).sort_values("played_at")
    line = lessons.trend(list(games["accuracy"]))
    moves = rating_moves(games)
    if line is None:
        return None
    gained = [m for m in moves if m[2] - m[1] >= RATING_STEP]
    lost = [m for m in moves if m[1] - m[2] >= RATING_STEP]
    listed = " and ".join(f"{kind} from about {a:.0f} to {b:.0f}" for kind, a, b in gained or lost)
    if not line.clear:
        accuracy = f"your accuracy has held steady at about {games['accuracy'].mean():.0f}"
    else:
        accuracy = f"your accuracy has gone {'up' if line.per_100 > 0 else 'down'}, from about {line.start:.0f} to {line.end:.0f}"
    foes = lessons.rating_change(list(games["opponent_rating"].dropna()), max(10, len(games) // 10))
    tougher = foes is not None and foes[1] - foes[0] >= RATING_STEP
    against = f" Your opponents went from about {foes[0]:.0f} to {foes[1]:.0f} in rating" if tougher else ""
    if gained and not lost:
        text = f"**Yes, by rating:** {listed}. Meanwhile {accuracy}."
        if tougher and (not line.clear or line.per_100 < 0):
            return text + against + ", and better opponents make accurate play harder, so read the two together."
        return text + (against + "." if against else "")
    if lost and not gained:
        return f"**Not lately:** your rating fell in {listed}. Meanwhile {accuracy}." + (
            against + "." if against else ""
        )
    if gained and lost:
        fell = " and ".join(kind for kind, _, _ in lost)
        return f"**Mixed:** your rating rose in {listed}, but fell in {fell}. Meanwhile {accuracy}."
    if line.clear:
        verdict = "Yes" if line.per_100 > 0 else "Not lately"
        return f"**{verdict}:** {accuracy}, more than chance usually gives." + (
            " Your rating has not moved much." if moves else ""
        )
    return f"**No clear change:** {accuracy}" + (", and your rating has not moved much either." if moves else ".")


def suits_answer(by_type: pd.DataFrame, by_colour: pd.DataFrame) -> str:
    parts = []
    colours = by_colour.set_index("my_color")
    if {"white", "black"} <= set(colours.index) and colours["games"].min() >= 10:
        white, black = colours.loc["white"], colours.loc["black"]
        if clear_gap(white["won"], white["games"], black["won"], black["games"]):
            better, worse = (white, black) if white["won_pct"] > black["won_pct"] else (black, white)
            parts.append(
                f"You do better with **{better.name}**: you win {better['won_pct']:.0f}% of those games, "
                f"against {worse['won_pct']:.0f}% with {worse.name}."
            )
        else:
            parts.append(
                f"**Colour makes no real difference**: you win {white['won_pct']:.0f}% with white and "
                f"{black['won_pct']:.0f}% with black, a gap small enough to be chance."
            )
    types = by_type[by_type["games"] >= 20]
    if len(types) >= 2:
        first, second = types.iloc[0], types.iloc[1]  # the two most played
        if clear_gap(first["won"], first["games"], second["won"], second["games"]):
            better, worse = (first, second) if first["won_pct"] > second["won_pct"] else (second, first)
            parts.append(
                f"You do better in **{better['time_control']}** ({better['won_pct']:.0f}% won) than in "
                f"{worse['time_control']} ({worse['won_pct']:.0f}%)."
            )
        else:
            parts.append(
                f"Your results in {first['time_control']} ({first['won_pct']:.0f}% won) and {second['time_control']} "
                f"({second['won_pct']:.0f}%) are too close to call."
            )
    return " ".join(parts)


def openings_answer(openings: pd.DataFrame) -> str | None:
    common = openings[openings["games"] >= 10]
    if len(common) < 2:
        return None
    best, worst = common.loc[common["won_pct"].idxmax()], common.loc[common["won_pct"].idxmin()]
    if best["opening"] == worst["opening"]:
        return None
    return (
        f"Best results: **{best['opening']}** (won {best['won']:.0f} of {best['games']:.0f}). "
        f"Worst: **{worst['opening']}** (won {worst['won']:.0f} of {worst['games']:.0f}). "
        "With this few games each, treat it as a hint, not a verdict."
    )


def short_version(stats: dict, games: pd.DataFrame, wins: int, scored: int) -> list[str]:
    """The whole page in a few plain sentences."""
    tables, out = stats["tables"], []
    mine, theirs = games["accuracy"].mean(), games["opponent_accuracy"].mean()
    if scored and pd.notna(mine) and pd.notna(theirs):
        gap = mine - theirs
        versus = (
            "about as accurately as"
            if abs(gap) < 1.5
            else "more accurately than"
            if gap > 0
            else "less accurately than"
        )
        out.append(
            f"You win **{100 * wins / scored:.0f}%** of your games and play {versus} your opponents "
            f"(accuracy {mine:.0f} against {theirs:.0f})."
        )
    if stats["motifs"]:
        top = stats["motifs"][0]
        out.append(
            f"Your most common error is **{patterns.MOTIFS[top['motif']].lower()}**: {times(top['count'])}, "
            f"{how_often(top['count'], len(games))}. {MOTIF_TIP[top['motif']]}"
        )
    for question, sentence in (
        ("", phase_answer(tables["phases"])),
        ("Is the clock to blame? ", clock_answer(tables["time_trouble_seconds"])),
        ("Are you improving? ", progress_answer(games)),
    ):
        if sentence:
            out.append(question + sentence)
    return out


def stats_tab(stats: dict, games: pd.DataFrame, total: int) -> None:
    tables = stats["tables"]
    if len(games) < total:
        note = f"These statistics cover only your **{len(games):,} most recent games** out of {total:,}."
        if len(games) < SMALL_SAMPLE:
            note += f" With fewer than {SMALL_SAMPLE} games the numbers swing a lot, so read them as a snapshot."
        st.info(note + " Change this under *Games to analyse* in the sidebar.", icon=":material/filter_alt:")
    blunders = int(tables["by_color"]["blunders"].sum())
    results = games["my_result"].value_counts()
    wins, draws, losses = (int(results.get(k, 0)) for k in ("win", "draw", "loss"))
    scored = wins + draws + losses

    def tile(column, label: str, value: str, note: str) -> None:
        column.metric(label, value, note, delta_color="off", delta_arrow="off", border=True)

    dates = sorted(d for d in games["played_at"].dropna() if d)
    opponents = games["opponent_accuracy"].mean()
    tiles = st.columns(4)
    tile(tiles[0], "Games", f"{len(games):,}", date_span(dates[0], dates[-1]) if dates else "")
    tile(
        tiles[1],
        "Games won",
        f"{100 * wins / scored:.0f}%" if scored else "-",
        f"{wins} won · {draws} drawn · {losses} lost",
    )
    tile(
        tiles[2],
        "Accuracy (out of 100)",
        f"{games['accuracy'].mean():.0f}",
        f"your opponents: {opponents:.0f}" if pd.notna(opponents) else "",
    )
    tile(
        tiles[3],
        "Blunders per game",
        f"{blunders / len(games):.1f}",
        f"your opponents: {stats['opponent_blunders'] / len(games):.1f}",
    )
    st.caption(
        "**Accuracy** is a 0-100 score for how close your moves were to a chess engine's best moves; 100 would be a "
        f"perfect game. A **blunder** is a move that cuts your chance of winning by {T.blunder:g} or more, for example "
        f"from 60% to {60 - T.blunder:g}%."
    )

    points = short_version(stats, games, wins, scored)
    if points:
        with st.container(border=True):
            st.markdown("#### The short version")
            st.markdown("\n".join(f"{i}. {point}" for i, point in enumerate(points, 1)))

    # ---- recurring mistakes
    st.subheader("What mistakes do you keep making?")
    motifs = stats["motifs"][:5]
    if motifs:
        share = 100 * stats["matched"] / max(stats["blunders"], 1)
        st.caption(
            f"Your blunders, sorted into common patterns. About {share:.0f}% of them fit a pattern below; "
            "the rest are quieter errors this check cannot name. Practise them in the *Your lessons* tab."
        )
        most = motifs[0]["count"]
        for rank, item in enumerate(motifs, 1):
            links = " · ".join(f"[{e['move']}]({e['url']})" if e["url"] else e["move"] for e in item["examples"])
            with st.container(border=True):
                st.markdown(
                    f'<div style="display:flex;align-items:baseline;gap:10px;flex-wrap:wrap">'
                    f'<b style="font-size:1.05rem;color:{INK}">{rank}. {patterns.MOTIFS[item["motif"]]}</b>'
                    f'<span class="ca-muted">{times(item["count"])}, {how_often(item["count"], len(games))}</span></div>'
                    f'<div style="background:{GRID};border-radius:4px;height:8px;margin:8px 0 2px">'
                    f'<div style="width:{100 * item["count"] / most:.1f}%;background:{SERIES[0]};height:8px;'
                    'border-radius:4px"></div></div>',
                    unsafe_allow_html=True,
                )
                st.markdown(
                    f"{MOTIF_HELP[item['motif']]}  \n**How to fix it:** {MOTIF_TIP[item['motif']]}  \n"
                    f"<span class='ca-muted'>Examples from your games:</span> {links}",
                    unsafe_allow_html=True,
                )
    else:
        st.info("No recurring patterns found in these games.")

    # ---- move quality
    st.subheader("How good are your moves?")
    quality = stats["quality"]
    graded = sum(quality.values())
    if graded:
        fine = 100 * (quality["Best"] + quality["Excellent"] + quality["Good"]) / graded
        serious = 100 * (quality["Mistake"] + quality["Blunder"]) / graded
        answer(
            f"**{fine:.0f}% of your moves are fine.** About {one_in(serious)} is a mistake or a blunder, "
            f"and {one_in(100 * quality['Blunder'] / graded)} is a blunder."
        )
        st.markdown(
            segmented_bar([(name, quality[name], fill, ink) for name, (fill, ink, _) in CLASSES.items()]),
            unsafe_allow_html=True,
        )
        with st.expander("What do the grades mean?"):
            st.markdown(
                "Each move is graded by how much it cut your chance of winning, compared with the engine's best move.\n\n"
                "| Grade | What it means |\n|---|---|\n"
                "| **Best** | The engine's own choice, or just as good. |\n"
                f"| **Excellent** | Almost as good: costs less than {T.good:g} points of win chance. |\n"
                f"| **Good** | A small cost, under {T.inaccuracy:g} points. |\n"
                f"| **Inaccuracy ?!** | A slip: {T.inaccuracy:g} to {T.mistake:g} points, e.g. from 60% to 53%. |\n"
                f"| **Mistake ?** | A clear error: {T.mistake:g} to {T.blunder:g} points, e.g. from 60% to 47%. |\n"
                f"| **Blunder ??** | A move that can decide the game: {T.blunder:g} points or more, "
                f"e.g. from 60% to {60 - T.blunder:g}% or lower. |"
            )

    # ---- when and how much
    st.subheader("When do you blunder, and what does it cost?")
    phases = tables["phases"]
    costs = stats["costs"]
    text = phase_answer(phases) or ""
    if costs["blunders"].sum():
        common = costs.loc[costs["blunders"].idxmax()]
        text += (
            f" A typical blunder costs you **{common['cost'].lower()}** "
            f"({100 * common['blunders'] / costs['blunders'].sum():.0f}% of them)."
        )
    if text:
        answer(text.strip())
    left, right = st.columns(2)
    left.markdown("**How often, by part of the game**")
    left.altair_chart(
        bar_chart(
            phases[phases["moves"] > 0],
            "phase",
            "blunder_rate_pct",
            "blunders in every 100 of your moves",
            report.PHASES,
            {
                "phase": "part of the game",
                "blunder_rate_pct": "blunders per 100 moves",
                "blunders": "blunders",
                "moves": "your moves",
            },
        ),
        width="stretch",
    )
    left.caption(
        "Opening = the first 12 moves. Endgame = few pieces left (six or fewer, not counting kings and pawns). "
        "Middlegame = everything in between."
    )
    right.markdown("**What your blunders cost**")
    right.altair_chart(
        bar_chart(
            costs, "cost", "blunders", "number of blunders", COSTS, {"cost": "cost", "blunders": "blunders"}, ".0f"
        ),
        width="stretch",
    )
    right.caption(
        "Measured by how far the engine's evaluation fell. A pawn is 1, a knight or bishop 3, a rook 5, a queen 9."
    )
    with st.expander("Show the numbers"):
        table(phases, ["phase", "moves", "blunders", "blunder_rate_pct", "mistakes", "inaccuracies"])

    # ---- clock
    st.subheader("Is the clock to blame?")
    clock = tables["time_trouble_seconds"]
    clock = clock[clock["moves"] > 0].assign(clock_left=lambda d: d["clock_left"].map(CLOCK_WORDS))
    if clock.empty:
        st.info("No games with a clock in this selection.")
    else:
        text = clock_answer(tables["time_trouble_seconds"])
        if text:
            answer(text)
        st.altair_chart(
            bar_chart(
                clock,
                "clock_left",
                "blunder_rate_pct",
                "blunders in every 100 of your moves, by time left on your clock",
                list(CLOCK_WORDS.values()),
                {
                    "clock_left": "time left",
                    "blunder_rate_pct": "blunders per 100 moves",
                    "blunders": "blunders",
                    "moves": "your moves",
                },
            ),
            width="stretch",
        )
        st.caption("Bars built from only a few moves (hover to see how many) are less reliable.")
        with st.expander("Show the numbers"):
            table(clock, ["clock_left", "moves", "blunders", "blunder_rate_pct"])

    # ---- what suits you
    st.subheader("What suits you?")
    by_type, by_colour = stats["by_type"], stats["by_colour"]
    text = suits_answer(by_type, by_colour)
    if text:
        answer(text)
    left, right = st.columns(2)
    with left:
        table(by_type, ["time_control", "games", "won_pct", "accuracy"])
    with right:
        table(by_colour, ["my_color", "games", "won_pct", "accuracy"])

    st.subheader("Which openings work for you?")
    openings = stats["openings"]
    text = openings_answer(openings)
    if text:
        answer(text)
    st.caption("Your ten most played openings, as named by chess.com. They include games with both colours.")
    table(openings, ["opening", "games", "won_pct", "accuracy"])

    # ---- worst moves
    st.subheader("Your 20 costliest moves")
    st.caption("The single moves that threw away the most. Open a game to see the position on chess.com.")
    worst = tables["worst_moves"]
    sides = ["." if fen.split()[1] == "w" else "..." for fen in worst["fen"]]
    before, after = worst["eval_before"].map(analyze.win_prob), worst["eval_after"].map(analyze.win_prob)
    shown = pd.DataFrame(
        {
            "Game": worst["game_url"],
            "You played": [f"{n}{side} {san}" for n, side, san in zip(worst["move_number"], sides, worst["my_move"])],
            "Better was": worst["best_move"],
            "Before your move": worst["eval_before"].map(standing),
            "After it": worst["eval_after"].map(standing),
            "Your chance of winning": [f"{b:.0f}% → {a:.0f}%" for b, a in zip(before, after)],
        }
    )
    st.dataframe(
        shown,
        hide_index=True,
        width="stretch",
        height=38 + 35 * len(shown),
        column_config={"Game": st.column_config.LinkColumn("Game", display_text="Open", width="small")},
    )

    with st.expander("What do these words mean?"):
        st.markdown(
            "- **Chance of winning** (win chance): the engine's evaluation turned into a percentage. 50% is a level "
            "game; being a knight or bishop up is about 75%.\n"
            "- **Accuracy**: a 0-100 score for a whole game, based on how much win chance your moves gave away "
            "(Lichess's formula). It is not the share of best moves.\n"
            f"- **Blunder**: a move that cuts your win chance by {T.blunder:g} points or more. "
            f"**Mistake**: {T.mistake:g} or more. **Inaccuracy**: {T.inaccuracy:g} or more. "
            "These cut-offs can be changed in config.toml.\n"
            "- **Engine**: Stockfish, a chess program far stronger than any human, used here as the judge.\n"
            "- **Too close to call / chance**: with a limited number of games, small gaps appear by luck. "
            "The page only calls a difference real when it is about twice as large as luck usually produces.\n"
            "- Missing a checkmate while still winning easily barely changes your win chance, so it may not be "
            "graded as a blunder."
        )


# ---------------------------------------------------------------- progress


@st.fragment
def progress_tab(games: pd.DataFrame) -> None:
    st.subheader("Are you improving?")
    games = games.dropna(subset=["accuracy", "played_at"]).sort_values("played_at")  # oldest first
    kinds = [kind for kind, n in games["time_class"].value_counts().items() if n >= lessons.MIN_TREND_GAMES]
    if len(kinds) > 1:
        picked = st.segmented_control("Game type", ["All", *kinds], default="All", key="trend_kind") or "All"
        if picked != "All":
            games = games[games["time_class"] == picked]
    accuracy = list(games["accuracy"])
    line = lessons.trend(accuracy)
    if line is None:
        st.info(f"A trendline needs at least {lessons.MIN_TREND_GAMES} games. Include more games in the sidebar.")
    else:
        answer(progress_answer(games))
        dates = list(games["played_at"])
        errors = [float(n) for n in games["blunders"]]
        left, right = st.columns(2)
        with left:
            st.markdown("**Accuracy** (higher is better)")
            st.altair_chart(trend_chart(accuracy, dates, "accuracy"), width="stretch")
            st.caption(trend_words(line, "accuracy", "points", higher_is_better=True))
        with right:
            st.markdown("**Blunders per game** (lower is better)")
            st.altair_chart(trend_chart(errors, dates, "blunders per game", ".1f"), width="stretch")
            st.caption(trend_words(lessons.trend(errors), "blunders per game", "", higher_is_better=False))
        rated = games.dropna(subset=["my_rating"])
        rated = rated[rated.groupby("time_class")["id"].transform("size") >= lessons.MIN_TREND_GAMES]
        if not rated.empty:
            st.markdown("**Your chess.com rating** (higher is better)")
            st.altair_chart(rating_chart(rated), width="stretch")
        st.caption(
            "The trendline is the straight line that best fits every single game. The thinner line averages your most "
            "recent games at each point, so you can see good and bad spells."
        )

    st.subheader("How accurate are your games?")
    bands = pd.DataFrame(lessons.accuracy_bands([(a, r == "win") for a, r in zip(accuracy, games["my_result"])]))
    bands = bands[bands["games"] > 0]
    if bands.empty:
        return
    solid = bands[bands["games"] >= 10]
    if len(solid) >= 2:
        low, high = solid.iloc[0], solid.iloc[-1]
        answer(
            f"Your average is **{games['accuracy'].mean():.0f}**. You won {high['won_pct']:.0f}% of your games with "
            f"accuracy {high['band']}, but only {low['won_pct']:.0f}% of those {'' if low['band'].startswith('under') else 'at '}"
            f"{low['band']}."
        )
    left, right = st.columns(2)
    order = list(bands["band"])
    names = {"band": "accuracy", "games": "games", "won": "won", "won_pct": "games won %"}
    left.markdown("**How many games you play at each accuracy**")
    left.altair_chart(bar_chart(bands, "band", "games", "number of games", order, names, ".0f"), width="stretch")
    right.markdown("**How often you win at each accuracy**")
    right.altair_chart(bar_chart(bands, "band", "won_pct", "% of games won", order, names, ".0f"), width="stretch")
    st.caption(
        "Accuracy also depends on your opponent: weak replies make good moves easier to find, so part of this link "
        "comes from easier games."
    )
    with st.expander("Show the numbers by month"):
        months = (
            games.assign(month=games["played_at"].str[:7])
            .groupby("month")
            .agg(games=("id", "size"), accuracy=("accuracy", "mean"), blunders_per_game=("blunders", "mean"))
            .reset_index()
        )
        table(months.assign(month=months["month"].map(nice_month)), ["month", "games", "accuracy", "blunders_per_game"])


def trend_words(line: lessons.Trend, what: str, unit: str, higher_is_better: bool) -> str:
    """One sentence saying what a trendline shows."""
    if not line.clear:
        return f"No clear trend in {what}: the slope is small enough to be chance."
    good = (line.per_100 > 0) == higher_is_better
    amount = f"{abs(line.per_100):.1f} {unit}".strip() if unit else f"{abs(line.per_100):.2f}"
    return (
        f"{'Getting better' if good else 'Getting worse'}: {'up' if line.per_100 > 0 else 'down'} about {amount} "
        "for every 100 games."
    )


# ----------------------------------------------------------------- lessons


def turn_page(key: str, step: int, total: int) -> None:
    st.session_state[key] = (st.session_state.get(key, 0) + step) % total


def solution(ex: lessons.Exercise, choices: dict[str, str], arrow: bool) -> list[str]:
    """The answer to a practice position, and what happened in the game."""
    happened = f"In the game you played **{ex.move_label} {ex.played}**"
    if ex.win_before - ex.win_after >= 1:
        happened += f", and your chance of winning went from {ex.win_before:.0f}% to {ex.win_after:.0f}%"
    if ex.detail:
        happened += f": {ex.detail}"
    return [f"**Best: {ex.best}**{' (blue arrow)' if arrow else ''}. {choices.get(ex.best, '')}.", happened + "."]


def source_link(ex: lessons.Exercise) -> str:
    source = f"From your game on {nice_date(ex.played_at)}"
    return f"[{source}]({ex.url})" if ex.url else source


def practice(key: str, items: list[tuple[str, lessons.Exercise]]) -> None:
    """One position at a time from my own games: pick a move, then see the answer."""
    page = f"practice_{key}"
    index = min(st.session_state.get(page, 0), len(items) - 1)
    intro, ex = items[index]
    choices = lessons.legal_choices(ex.fen, ex.chess960)
    guess_key = f"guess_{key}_{ex.fen}"
    start = chess.Board(ex.fen, chess960=ex.chess960)
    board_col, side_col = st.columns([5, 6], gap="large")
    with side_col:
        st.markdown(f"**Position {index + 1} of {len(items)}: you are {ex.color}, and it is your move**")
        st.markdown(intro)
        st.markdown("**Make your move on the board**, or choose it here:")
        guess = st.selectbox(
            "What would you play?",
            list(choices),
            index=None,
            format_func=lambda san: f"{choices[san]} ({san})",
            placeholder="Choose a move",
            label_visibility="collapsed",
            key=guess_key,
        )
        verdict = lessons.check_guess(ex, guess) if guess else None
        if verdict:
            say, icon = {
                "best": (st.success, "check_circle"),
                "mate": (st.success, "check_circle"),
                "played": (st.warning, "replay"),
                "other": (st.info, "help"),
            }[verdict]
            say(GUESS_WORDS[verdict].format(move=guess), icon=f":material/{icon}:")
        shown = st.toggle("Show the answer", key=f"answer_{key}_{ex.fen}") or verdict in ("best", "mate")
        if shown:
            for line in solution(ex, choices, arrow=verdict not in ("best", "mate")):
                st.markdown(line)
        st.caption(source_link(ex))
        if len(items) > 1:
            back, forward = st.columns(2)
            back.button(
                "Previous position", key=f"back_{key}", on_click=turn_page, args=(page, -1, len(items)), width="stretch"
            )
            forward.button(
                "Next position",
                key=f"next_{key}",
                on_click=turn_page,
                args=(page, 1, len(items)),
                width="stretch",
                type="primary",
            )
    solved = verdict in ("best", "mate")
    position_now, tried = start.copy(stack=False), start.parse_san(guess) if guess else None
    if solved:
        position_now.push(tried)

    def guessed(uci: str) -> None:
        st.session_state[guess_key] = start.san(chess.Move.from_uci(uci))

    with board_col:
        chessboard.play_board(
            position_now,
            key=f"board_{key}",
            on_move=guessed,
            white_below=ex.color == "white",
            colors=BOARD_COLORS,
            size=440,
            label="practice position",
            arrow=(ex.best_uci, SERIES[0] + "d0") if shown and not solved else None,
            lastmove=tried if solved else None,
            # A wrong try goes back to the start, with its two squares marked.
            fill={tried.from_square: "#f18a5999", tried.to_square: "#f18a5999"} if tried and not solved else None,
            playable=not solved,
        )


def tactical_lesson(lesson: lessons.Lesson, games: int) -> None:
    often = f"This happened **{times(lesson.count)}** in {games:,} games, {how_often(lesson.count, games)}."
    if lesson.trend and lesson.trend.clear:
        often += f" It is happening **{'more' if lesson.trend.per_100 > 0 else 'less'} often** as you play more games."
    elif lesson.trend:
        often += " It is not clearly getting more or less common."
    answer(often)
    st.markdown(lesson.text.idea)
    st.markdown("**Your routine**\n" + "\n".join(f"{i}. {step}" for i, step in enumerate(lesson.text.steps, 1)))
    if lesson.note:
        st.markdown(lesson.note)
    if lesson.recent >= 4 and games > lesson.recent_games:
        goal = math.floor(lesson.recent * 0.75)
        st.markdown(
            f"**Your target:** {lesson.recent} times in your last {lesson.recent_games} games. "
            f"Aim for {goal} or fewer in the next {lesson.recent_games}."
        )
    if lesson.exercises:
        st.markdown("#### Practise on your own games")
        practice(
            lesson.motif,
            [
                (
                    "You had a forced checkmate here and missed it. Can you find it?"
                    if lesson.motif == "missed_mate"
                    else "Your move here was a blunder. Can you find a better one?",
                    ex,
                )
                for ex in lesson.exercises
            ],
        )


def opening_lesson(slips: list[lessons.OpeningSlip]) -> None:
    worst = slips[0]
    answer(
        f"You keep making the same early mistakes. The costliest: after <i>{worst.line}</i> you have played "
        f"**{worst.exercise.played}** {times(worst.times)}, losing about {worst.average_cost:.0f} points of winning "
        f"chance each time."
    )
    st.markdown(
        "These are positions you reach again and again, so learning one better move for each pays off quickly. "
        "Learn the move, then play it the next time the position comes up."
    )
    st.markdown("#### Practise on your own games")
    practice(
        "opening",
        [
            (
                f"The game so far: *{slip.line}*. You have had this position {times(slip.seen)} and made the same "
                f"mistake {times(slip.times)}. What is better?",
                slip.exercise,
            )
            for slip in slips
        ],
    )
    with st.expander("Show all of them with the answers"):
        shown = pd.DataFrame(
            {
                "After": [s.line for s in slips],
                "You played": [s.exercise.played for s in slips],
                "Better is": [s.exercise.best for s in slips],
                "Times": [s.times for s in slips],
                "Out of": [s.seen for s in slips],
                "Last time": [nice_date(s.last_played) for s in slips],
            }
        )
        st.dataframe(
            shown,
            hide_index=True,
            width="stretch",
            column_config={
                "After": st.column_config.TextColumn("After", width="large"),
                "Out of": st.column_config.NumberColumn("Out of", help="How often you have had this position."),
            },
        )


@st.fragment
def lessons_tab(plan: list[lessons.Lesson], slips: list[lessons.OpeningSlip], games: int) -> None:
    st.subheader("Your lessons")
    entries = {f"{i}. {lesson.text.title}": lesson for i, lesson in enumerate(plan, 1)}
    if slips:
        entries[f"{len(entries) + 1}. Fix your repeat opening mistakes"] = None
    if not entries:
        st.info("No mistake repeats often enough in these games to make a lesson. Include more games in the sidebar.")
        return
    st.caption(
        "Built from the mistakes in your own games. The first ones have cost you the most, so start with lesson 1 "
        "and work on one at a time."
    )
    names = list(entries)
    picked = st.pills("Lesson", names, default=names[0], label_visibility="collapsed") or names[0]
    st.markdown(f"### {picked}")
    if entries[picked] is None:
        opening_lesson(slips)
    else:
        tactical_lesson(entries[picked], games)


# -------------------------------------------------------------------- page


def main() -> None:
    st.title("Chess analyzer")
    if not DB.exists():
        st.error(f"{DB} not found. Run `python fetch.py <username>` and `python analyze.py` first.")
        st.stop()
    stamp = DB.stat().st_mtime
    everything = load_games(stamp)  # newest first
    if everything.empty:
        st.error(f"{DB} has no analysed games yet. Run `python analyze.py`.")
        st.stop()
    total = len(everything)

    with st.sidebar:
        st.header("Games to analyse")
        choices = {f"All {total:,} games": None}
        choices.update({f"Your last {n}": n for n in PRESETS if n < total})
        choices["Another number..."] = 0
        picked = choices[st.selectbox("How many", list(choices), help="Counted back from your most recent game.")]
        if picked == 0:
            picked = int(
                st.number_input("Most recent games", min_value=1, max_value=total, value=min(20, total), step=1)
            )
        last = None if picked is None or picked >= total else picked
        games = everything if last is None else everything.head(last)
        span = date_span(games["played_at"].iloc[-1], games["played_at"].iloc[0])
        st.caption(f"Played {span}. Every tab uses only these games.")

    def label(i: int) -> str:
        g = games.loc[i]
        accuracy = f" · {g['accuracy']:.0f}%" if pd.notna(g["accuracy"]) else ""
        outcome = RESULT_WORD.get(g["my_result"], g["result"])
        return f"{nice_date(g['played_at'], year=False)} · {outcome} vs {g['opponent']}{accuracy}"

    with st.sidebar:
        st.divider()
        st.header("Pick a game")
        outcome = st.segmented_control("Result", ["All", "Won", "Drew", "Lost"], default="All") or "All"
        shown = games
        if outcome != "All":
            shown = shown[shown["my_result"] == {"Won": "win", "Drew": "draw", "Lost": "loss"}[outcome]]
        kinds = sorted(games["time_class"].dropna().unique())
        if len(kinds) > 1:
            kind = st.selectbox("Type", ["All", *kinds])
            if kind != "All":
                shown = shown[shown["time_class"] == kind]
        if st.toggle("Worst accuracy first", help="Otherwise newest first."):
            shown = shown.sort_values("accuracy", na_position="last")
        if shown.empty:
            st.info("No games match these filters; showing all games.")
            shown = games
        index = st.selectbox("Game", shown.index, format_func=label, help="Type to search by opponent or date.")
        st.caption(f"{len(shown):,} of {len(games):,} games. The percentage is your accuracy.")
    game = games.loc[index]

    game_view, progress_view, lessons_view, stats_view = st.tabs(
        ["Game review", "Your progress", "Your lessons", "Your statistics"]
    )
    with game_view:
        game_tab(game, load_moves(game["id"], stamp), games)
    with progress_view:
        progress_tab(games)
    with lessons_view:
        lessons_tab(*load_lessons(stamp, last), len(games))
    with stats_view:
        stats_tab(load_stats(stamp, last), games, total)


if __name__ == "__main__":
    main()
