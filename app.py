"""Browse analysed games and statistics.

    streamlit run app.py

Reads data/analysis.db (written by analyze.py). The "Re-analyze" button uses
the engine settings in config.toml. build_site.py packages this same file to
run in the browser on GitHub Pages, where that button is hidden.
"""

from __future__ import annotations

import base64
import html
import sqlite3
import sys
from datetime import datetime
from pathlib import Path

import altair as alt
import chess
import chess.engine
import chess.svg
import pandas as pd
import streamlit as st

import analyze
import patterns
import report

DB = Path("data/analysis.db")
CONFIG = Path("config.toml")
SMALL_SAMPLE = 30  # below this many games, statistics are flagged as noisy
PRESETS = (10, 25, 50, 100, 200)  # "most recent N games" choices offered in the sidebar
IN_BROWSER = sys.platform == "emscripten"  # the static site (stlite): no engine available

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
SWING_WORDS = {
    "<100": "under 1",
    "100-199": "1-2",
    "200-299": "2-3",
    "300-499": "3-5",
    "500-999": "5-10",
    "1000+": "10+",
}

st.set_page_config(page_title="Chess analyzer", page_icon="♟️", layout="wide")
DARK = getattr(getattr(st.context, "theme", None), "type", "light") == "dark"
SURFACE = "#0e1117" if DARK else "#ffffff"
INK = "#efefef" if DARK else "#191919"
INK_2 = "#9c9c9c" if DARK else "#666666"
GRID = "#303030" if DARK else "#e7e7e7"
SERIES = ["#338ced", "#e76624", "#00a888"] if DARK else ["#257de0", "#f47230", "#00b894"]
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

st.markdown(
    f"""<style>
    .block-container {{ padding-top: 2.2rem; }}
    .ca-chip {{ display:inline-flex; align-items:center; gap:6px; margin:0 12px 4px 0; white-space:nowrap;
               font-size:0.88rem; color:{INK}; }}
    .ca-dot {{ display:inline-block; width:10px; height:10px; border-radius:50%; flex:none; }}
    .ca-muted {{ color:{INK_2}; font-size:0.85rem; }}
    .ca-moves {{ columns: 150px auto; column-gap: 18px; font-size:0.92rem; color:{INK}; }}
    .ca-moves div {{ break-inside: avoid; display:flex; gap:4px; padding:1px 0; }}
    .ca-moves .n {{ color:{INK_2}; width:2.2em; text-align:right; flex:none; }}
    .ca-moves .m {{ flex:1; padding:1px 6px; border-radius:4px; white-space:nowrap; }}
    .ca-moves .mine {{ font-weight:600; }}
    .ca-moves .now {{ background:{GRID}; outline:1px solid {INK_2}; }}
    </style>""",
    unsafe_allow_html=True,
)


# -------------------------------------------------------------------- data


@st.cache_data(show_spinner=False)
def load_games(stamp: float) -> pd.DataFrame:
    with sqlite3.connect(DB) as conn:
        return pd.read_sql_query(
            "SELECT id, url, white, black, my_color, opponent, my_rating, opponent_rating, result, my_result,"
            " played_at, time_control, time_class, eco, opening, chess960, plies, accuracy, opponent_accuracy,"
            " engine, depth, time_limit FROM games ORDER BY played_at DESC, id",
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
    played = pd.to_datetime(games["played_at"], errors="coerce")
    week = (played - pd.to_timedelta(played.dt.weekday, unit="D")).dt.strftime("%Y-%m-%d")
    games["week"] = week.fillna("unknown")
    moves = moves.merge(games[["id", "week"]], left_on="game_id", right_on="id", how="left").drop(columns="id")
    weekly = report.summary(games[games["week"] != "unknown"], moves, ["week"]).sort_values("week", ignore_index=True)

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
    with sqlite3.connect(DB) as conn:
        opponent_blunders = conn.execute(
            f"SELECT COUNT(*) FROM moves WHERE mine = 0 AND classification = 'Blunder'"
            f" AND game_id IN ({report.RECENT_GAMES})",
            (-1 if last is None else last,),
        ).fetchone()[0]
    return {
        "opponent_blunders": opponent_blunders,
        "tables": report.build(DB, last),
        "weekly": weekly,
        "motifs": motifs,
        "blunders": blunders,
        "matched": matched,
        "quality": {name: int(count) for name, count in quality.items()},
    }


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


def nice_week(value: str) -> str:
    return nice_date(value, year=False)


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
    data: pd.DataFrame, category: str, value: str, value_title: str, order: list[str], names: dict[str, str]
) -> alt.Chart:
    """One measure across a few categories: one hue, value at the bar end."""
    y = alt.Y(f"{category}:N", sort=order, title=None, axis=alt.Axis(grid=False, labelFontSize=13, labelColor=INK))
    x = alt.X(f"{value}:Q", title=value_title, axis=alt.Axis(grid=True, tickCount=5))
    bars = (
        alt.Chart(data)
        .mark_bar(size=20, color=SERIES[0], cornerRadiusEnd=4)
        .encode(x=x, y=y, tooltip=tooltips(data, names))
    )
    labels = (
        alt.Chart(data)
        .mark_text(align="left", dx=6, color=INK, fontSize=13)
        .encode(x=x, y=y, text=alt.Text(f"{value}:Q", format=".1f"))
    )
    return base(bars + labels, height=alt.Step(36))


def trend_chart(data: pd.DataFrame, period: str, value: str, title: str, zero: bool) -> alt.Chart:
    low, high = float(data[value].min()), float(data[value].max())
    domain = [0, max(high * 1.15, 1)] if zero else [max(0, low - 5), min(100, high + 5)]
    data = data.assign(label=data[period].map(nice_week if period == "week" else nice_month))
    x = alt.X(
        "label:O", sort=list(data["label"]), title=None, axis=alt.Axis(labelAngle=0, grid=False, labelOverlap=True)
    )
    y = alt.Y(f"{value}:Q", title=title, scale=alt.Scale(domain=domain, nice=True), axis=alt.Axis(tickCount=5))
    tip = [
        alt.Tooltip("label:O", title=f"{period} of" if period == "week" else period),
        alt.Tooltip(f"{value}:Q", format=".1f", title=title),
        alt.Tooltip("games:Q", title="games"),
    ]
    line = alt.Chart(data).mark_line(strokeWidth=2, color=SERIES[0]).encode(x=x, y=y)
    points = (
        alt.Chart(data)
        .mark_point(size=90, filled=True, opacity=1, color=SERIES[0], stroke=SURFACE, strokeWidth=2)
        .encode(x=x, y=y, tooltip=tip)
    )
    return base(line + points, height=220)


def swing_chart(swings: pd.DataFrame) -> alt.Chart:
    long = swings.melt(id_vars="eval_swing_cp", value_vars=report.PHASES, var_name="phase", value_name="blunders")
    long["size"] = long["eval_swing_cp"].map(SWING_WORDS)
    long["order"] = long["phase"].map({p: i for i, p in enumerate(report.PHASES)})
    chart = (
        alt.Chart(long)
        .mark_bar(size=24, stroke=SURFACE, strokeWidth=2)
        .encode(
            x=alt.X(
                "size:N",
                sort=list(SWING_WORDS.values()),
                title="pawns' worth of advantage thrown away",
                axis=alt.Axis(labelAngle=0, grid=False),
            ),
            y=alt.Y("blunders:Q", title="blunders", axis=alt.Axis(tickMinStep=1)),
            color=alt.Color(
                "phase:N",
                sort=report.PHASES,
                scale=alt.Scale(domain=report.PHASES, range=SERIES),
                title=None,
                legend=alt.Legend(orient="top"),
            ),
            order=alt.Order("order:Q"),
            tooltip=[alt.Tooltip("phase:N"), alt.Tooltip("size:N", title="pawns lost"), alt.Tooltip("blunders:Q")],
        )
    )
    return base(chart)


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
        title="my win chance %",
        scale=alt.Scale(domain=[0, 100]),
        axis=alt.Axis(values=[0, 25, 50, 75, 100]),
    )
    tip = [alt.Tooltip("move:N", title="after"), alt.Tooltip("win:Q", title="my win chance %", format=".0f")]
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
                title="My errors",
                legend=alt.Legend(orient="top", symbolSize=110, labelFontSize=13, labelColor=INK),
            ),
            shape=alt.Shape(
                "quality:N",
                scale=alt.Scale(domain=ERRORS, range=["circle", "triangle-up", "diamond"]),
                title="My errors",
            ),
            tooltip=tip + [alt.Tooltip("quality:N", title="my move was")],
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


def board_html(svg: str, cp: int, mate: int | None, my_color: str) -> str:
    """Eval bar (my share at the bottom, in my colour) beside the board."""
    mine = analyze.win_prob(cp)
    my_fill, their_fill = ("#f4f4f4", "#3a3a3a") if my_color == "white" else ("#3a3a3a", "#f4f4f4")
    image = base64.b64encode(svg.encode()).decode()
    return (
        '<div style="display:flex;gap:8px;max-width:560px;align-items:stretch">'
        f'<div title="My win chance {mine:.0f}%" style="width:20px;flex:none;border:1px solid {GRID};'
        'border-radius:6px;overflow:hidden;display:flex;flex-direction:column">'
        f'<div style="flex:{100 - mine:.2f};background:{their_fill}"></div>'
        f'<div style="flex:{mine:.2f};background:{my_fill}"></div></div>'
        f'<img src="data:image/svg+xml;base64,{image}" alt="chess board" style="flex:1;min-width:0;width:100%"></div>'
        f'<div class="ca-muted" style="margin:6px 0 10px">Engine evaluation <b style="color:{INK}">'
        f'{eval_label(cp, mate)}</b> from my side · my win chance <b style="color:{INK}">{mine:.0f}%</b></div>'
    )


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
        f'<div class="ca-muted" style="margin-top:10px">{legend}<br>My moves are in bold.</div>'
    )


def go_to(ply: int) -> None:
    st.session_state.ply = ply


def describe(row: dict, verb: str) -> str:
    """One sentence about a played move."""
    name = row["classification"]
    who = "I" if row["mine"] else "My opponent"
    text = f"{who} {verb} **{move_label(row)}{CLASSES[name][2]}** · {name}"
    if name != "Best" and row["best_move_san"]:
        text += (
            f" · gave up {row['win_drop']:.0f} points of win chance; the engine preferred **{row['best_move_san']}**"
        )
    return text


def game_tab(game: pd.Series, moves: list[dict]) -> None:
    last = len(moves)
    if st.session_state.get("game_id") != game["id"]:
        st.session_state.game_id = game["id"]
        st.session_state.ply = 0
    st.session_state.ply = min(st.session_state.get("ply", 0), last)
    ply = st.session_state.ply

    result = RESULT_WORD.get(game["my_result"], game["result"])
    rating = f" ({int(game['opponent_rating'])})" if pd.notna(game["opponent_rating"]) else ""
    st.subheader(f"{result} vs {game['opponent']}{rating}")
    opening = " ".join(str(part) for part in (game["eco"], game["opening"]) if part and part != "unknown")
    st.caption(
        f"{nice_date(game['played_at'])} · {game['time_class'] or 'unknown'}, {nice_time_control(game['time_control'])}"
        f" · I played {game['my_color']} · {opening or 'unknown opening'}"
    )
    mine_col, theirs_col, quality_col = st.columns([1.2, 1.4, 5], vertical_alignment="center")
    if pd.notna(game["accuracy"]):
        mine_col.metric("My accuracy", f"{game['accuracy']:.0f}%")
    if pd.notna(game["opponent_accuracy"]):
        theirs_col.metric("Opponent's accuracy", f"{game['opponent_accuracy']:.0f}%")
    counts = "".join(chip(name, sum(1 for m in moves if m["mine"] and m["classification"] == name)) for name in CLASSES)
    quality_col.markdown(
        f'<div class="ca-muted" style="margin-bottom:4px">My moves in this game</div>{counts}', unsafe_allow_html=True
    )

    board, engine_view = position(moves, ply, bool(game["chess960"]))
    played = moves[ply - 1] if ply else None
    upcoming = moves[ply] if ply < last else None

    arrows = []
    if engine_view["line"]:
        best = chess.Move.from_uci(engine_view["line"].split()[0])
        arrows.append(chess.svg.Arrow(best.from_square, best.to_square, color=SERIES[0] + "d0"))
    svg = chess.svg.board(
        board,
        orientation=chess.WHITE if game["my_color"] == "white" else chess.BLACK,
        lastmove=chess.Move.from_uci(played["uci"]) if played else None,
        arrows=arrows,
        colors=BOARD_COLORS,
        size=560,
    )

    # Jumps land on the position *before* the error, where the arrow shows the better move.
    my_errors = [m["ply"] - 1 for m in moves if m["mine"] and m["classification"] in ("Mistake", "Blunder")]
    previous_error = max((p for p in my_errors if p < ply), default=None)
    next_error = min((p for p in my_errors if p > ply), default=None)

    board_col, side_col = st.columns([6, 5], gap="large")
    with board_col:
        st.markdown(board_html(svg, engine_view["eval"], engine_view["mate"], game["my_color"]), unsafe_allow_html=True)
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
            "My previous error",
            icon=":material/undo:",
            on_click=go_to,
            args=(previous_error,),
            disabled=previous_error is None,
            width="stretch",
        )
        forward.button(
            "My next error",
            icon=":material/redo:",
            on_click=go_to,
            args=(next_error,),
            disabled=next_error is None,
            width="stretch",
        )
        st.caption("The error buttons stop one move before a mistake or blunder, so the arrow shows the better move.")
        if last:
            st.slider("Move", 0, last, key="ply", label_visibility="collapsed")

    with side_col:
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
            "My win chance after each move. Above the middle line I am better. "
            "The vertical line is the position on the board."
        )
        st.altair_chart(win_chart(moves, ply), width="stretch")

    limit = f"depth {int(game['depth'])}" if pd.notna(game["depth"]) else f"{game['time_limit']}s per position"
    if game["url"]:
        st.link_button("Open this game on chess.com", game["url"], icon=":material/open_in_new:")
    if IN_BROWSER:
        st.caption(
            f"Analysed with {game['engine']}, {limit}. Re-analysis needs Stockfish, so it only works when run locally."
        )
        return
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
    "time_class": st.column_config.TextColumn("Type"),
    "time_control": st.column_config.TextColumn("Time control"),
    "my_color": st.column_config.TextColumn("I played"),
    "month": st.column_config.TextColumn("Month"),
    "eco": st.column_config.TextColumn("ECO", width="small"),
    "opening": st.column_config.TextColumn("Opening", width="large"),
    "phase": st.column_config.TextColumn("Phase"),
    "clock_left": st.column_config.TextColumn("Clock left"),
    "games": st.column_config.NumberColumn("Games", format="%d"),
    "score_pct": st.column_config.ProgressColumn(
        "Score", format="%.0f%%", help="Wins count 1, draws ½. 50% means as many wins as losses.", **PERCENT_BAR
    ),
    "accuracy": st.column_config.ProgressColumn(
        "Accuracy",
        format="%.1f%%",
        help="0-100: how close my moves were to the engine's. Higher is better.",
        **PERCENT_BAR,
    ),
    "moves": st.column_config.NumberColumn("My moves", format="%d"),
    "blunders": st.column_config.NumberColumn("Blunders", format="%d"),
    "mistakes": st.column_config.NumberColumn("Mistakes", format="%d"),
    "inaccuracies": st.column_config.NumberColumn("Inaccuracies", format="%d"),
    "blunder_rate_pct": st.column_config.NumberColumn("Blunders per 100 moves", format="%.1f"),
    "blunders_per_game": st.column_config.NumberColumn("Blunders per game", format="%.1f"),
    "share_of_blunders_pct": st.column_config.NumberColumn("Share of all blunders", format="%.0f%%"),
}


def table(data: pd.DataFrame, columns: list[str]) -> None:
    shown = data[columns]
    st.dataframe(shown, hide_index=True, width="stretch", column_config={name: COLUMNS[name] for name in columns})


# ------------------------------------------------------------------- stats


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


def takeaways(stats: dict, games: pd.DataFrame) -> list[str]:
    """A few plain sentences about what the numbers say."""
    tables, out = stats["tables"], []

    if stats["motifs"]:
        top = stats["motifs"][0]
        out.append(
            f"**{patterns.MOTIFS[top['motif']]}** is your most common tactical error: {top['count']} times in "
            f"{len(games)} games. {MOTIF_HELP[top['motif']]}"
        )

    phases = tables["phases"].set_index("phase")
    played = phases[phases["moves"] >= 30]
    if len(played) >= 2 and played["blunders"].sum():
        worst, best = played["blunder_rate_pct"].idxmax(), played["blunder_rate_pct"].idxmin()
        out.append(
            f"Most of your blunders come in the **{worst}**: {played.loc[worst, 'blunder_rate_pct']:.0f} in every "
            f"100 moves, against {played.loc[best, 'blunder_rate_pct']:.0f} in the {best}."
        )

    rushed = rushed_blunders(tables["time_trouble_seconds"])
    if rushed and rushed["all"]:
        share = 100 * rushed["low"] / rushed["all"]
        calm = 100 * rushed["high"] / rushed["all"]
        verdict = "Time trouble is not your main problem" if share < 15 else "Time trouble costs you games"
        out.append(
            f"**{verdict}**: {share:.0f}% of your blunders came with under 30 seconds on the clock, and "
            f"{calm:.0f}% with more than 3 minutes left."
        )

    colours = tables["by_color"].set_index("my_color")
    if {"white", "black"} <= set(colours.index):
        gap = colours.loc["white", "accuracy"] - colours.loc["black", "accuracy"]
        if abs(gap) >= 2:
            better, worse = ("white", "black") if gap > 0 else ("black", "white")
            out.append(
                f"You play more accurately as **{better}** ({colours.loc[better, 'accuracy']:.0f}%) than as {worse} "
                f"({colours.loc[worse, 'accuracy']:.0f}%)."
            )

    months = tables["by_month"]
    months = months[(months["games"] >= 10) & (months["month"] != "unknown")]
    if len(months) >= 2:
        first, latest = months.iloc[0], months.iloc[-1]
        change = latest["accuracy"] - first["accuracy"]
        span = f"{first['accuracy']:.1f}% in {nice_month(first['month'])}, {latest['accuracy']:.1f}% in {nice_month(latest['month'])}"
        if abs(change) >= 1:
            out.append(f"Your accuracy is **{'up' if change > 0 else 'down'} {abs(change):.1f} points**: {span}.")
        else:
            out.append(f"Your accuracy is **flat**: {span}.")
    return out


def stats_tab(stats: dict, games: pd.DataFrame, total: int) -> None:
    tables = stats["tables"]
    if len(games) < total:
        note = f"These statistics cover only my **{len(games):,} most recent games** out of {total:,}."
        if len(games) < SMALL_SAMPLE:
            note += f" With fewer than {SMALL_SAMPLE} games the numbers swing a lot, so read them as a snapshot."
        st.info(note + " Change this under *Games to analyse* in the sidebar.", icon=":material/filter_alt:")
    blunders = int(tables["by_color"]["blunders"].sum())
    results = games["my_result"].value_counts()
    wins, draws, losses = (int(results.get(k, 0)) for k in ("win", "draw", "loss"))
    scored = wins + draws + losses

    def tile(column, label: str, value: str, note: str, help: str | None = None) -> None:
        column.metric(label, value, note, delta_color="off", delta_arrow="off", border=True, help=help)

    dates = sorted(d for d in games["played_at"].dropna() if d)
    opponents = games["opponent_accuracy"].mean()
    tiles = st.columns(4)
    tile(
        tiles[0],
        "Games analysed",
        f"{len(games):,}",
        date_span(dates[0], dates[-1]) if dates else "",
    )
    tile(
        tiles[1],
        "Games won",
        f"{100 * wins / scored:.0f}%" if scored else "-",
        f"{wins} won · {draws} drawn · {losses} lost",
    )
    tile(
        tiles[2],
        "Average accuracy",
        f"{games['accuracy'].mean():.1f}%",
        f"my opponents: {opponents:.1f}%" if pd.notna(opponents) else "",
        help="0-100: how close the moves were to the engine's choices. 100 would be a perfect game.",
    )
    tile(
        tiles[3],
        "Blunders per game",
        f"{blunders / len(games):.1f}",
        f"my opponents: {stats['opponent_blunders'] / len(games):.1f}",
        help=f"A blunder is a move that throws away {T.blunder:g} or more points of win chance.",
    )

    points = takeaways(stats, games)
    if points:
        with st.container(border=True):
            st.markdown("#### What stands out")
            st.markdown("\n".join(f"- {point}" for point in points))

    st.subheader("Your recurring mistakes")
    if stats["motifs"]:
        st.caption(
            f"Tactical themes found in your blunders, most frequent first. {stats['matched']} of {stats['blunders']} "
            "blunders fit one of these themes; the rest are positional or too deep for this check."
        )
        for rank, item in enumerate(stats["motifs"][:5], 1):
            with st.container(border=True):
                head, examples = st.columns([2, 3])
                head.markdown(f"**{rank}. {patterns.MOTIFS[item['motif']]}**  \n{MOTIF_HELP[item['motif']]}")
                head.markdown(
                    f"<span style='font-size:1.6rem;font-weight:600;color:{INK}'>{item['count']}</span> "
                    "<span class='ca-muted'>times</span>",
                    unsafe_allow_html=True,
                )
                links = [
                    f"- [{e['move']}]({e['url']}): {e['detail']}" if e["url"] else f"- {e['move']}: {e['detail']}"
                    for e in item["examples"]
                ]
                examples.markdown("Costliest examples\n" + "\n".join(links))
    else:
        st.info("No recurring tactical themes found yet.")

    st.subheader("How good are my moves?")
    st.caption(
        "Every move I played, graded by how much win chance it gave away: Best none, "
        f"Excellent under {T.good:g} points, Good under {T.inaccuracy:g}, Inaccuracy {T.inaccuracy:g}+, "
        f"Mistake {T.mistake:g}+, Blunder {T.blunder:g}+."
    )
    st.markdown(
        segmented_bar([(name, stats["quality"][name], fill, ink) for name, (fill, ink, _) in CLASSES.items()]),
        unsafe_allow_html=True,
    )

    st.subheader("Am I improving?")
    weekly, months = stats["weekly"], tables["by_month"]
    use_weeks = 3 <= len(weekly) <= 30
    trend, period = (weekly, "week") if use_weeks else (months, "month")
    if len(trend) >= 2:
        st.caption(
            ("Each point is one week, labelled by its Monday." if use_weeks else "Each point is one month.")
            + " Hover a point for the number of games behind it; periods with few games jump around."
        )
        left, right = st.columns(2)
        left.altair_chart(
            trend_chart(trend, period, "accuracy", "accuracy % (higher is better)", zero=False), width="stretch"
        )
        right.altair_chart(
            trend_chart(trend, period, "blunders_per_game", "blunders per game (lower is better)", zero=True),
            width="stretch",
        )
    else:
        st.caption("These games do not span enough weeks to draw a trend; include more games to see one.")
    with st.expander("Numbers by month", expanded=len(trend) < 2):
        table(
            months.assign(month=months["month"].map(nice_month)),
            ["month", "games", "score_pct", "accuracy", "blunders_per_game", "blunder_rate_pct"],
        )

    st.subheader("Time control and colour")
    left, right = st.columns(2)
    with left:
        by_tc = tables["by_time_control"]
        kind = by_tc["time_class"] + ", " + by_tc["time_control"].map(nice_time_control)
        table(by_tc.assign(time_control=kind), ["time_control", "games", "score_pct", "accuracy"])
    with right:
        table(tables["by_color"], ["my_color", "games", "score_pct", "accuracy"])

    st.subheader("My most played openings")
    st.caption("Opening names come from chess.com. Score: wins count 1, draws ½.")
    table(tables["openings"], ["eco", "opening", "games", "score_pct", "accuracy"])

    st.subheader("Where in the game do I blunder?")
    st.caption(
        "Opening = moves 1-12. Endgame = later positions with six or fewer pieces, not counting kings and pawns. "
        "Middlegame = the rest."
    )
    left, right = st.columns(2)
    phases = tables["phases"]
    names = {
        "phase": "phase",
        "blunder_rate_pct": "blunders per 100 moves",
        "blunders": "blunders",
        "moves": "my moves",
    }
    left.markdown("**How often**")
    left.altair_chart(
        bar_chart(phases, "phase", "blunder_rate_pct", "blunders per 100 moves", report.PHASES, names), width="stretch"
    )
    right.markdown("**How big**")
    right.altair_chart(swing_chart(tables["eval_swings"]), width="stretch")
    with st.expander("Numbers by phase"):
        table(
            phases,
            ["phase", "moves", "blunders", "blunder_rate_pct", "share_of_blunders_pct", "mistakes", "inaccuracies"],
        )

    st.subheader("Do I blunder when short of time?")
    clock = tables["time_trouble_seconds"]
    correlation = tables["time_trouble_correlation"].iloc[0]
    if clock["moves"].sum() == 0:
        st.info("No clocked (non-daily) games analysed yet.")
    else:
        st.caption(
            "My moves in live games, grouped by the time left on my clock after the move. "
            "Rows with few moves are less reliable."
        )
        left, right = st.columns([3, 2])
        names = {
            "clock_left": "clock left",
            "blunder_rate_pct": "blunders per 100 moves",
            "blunders": "blunders",
            "moves": "my moves",
        }
        left.altair_chart(
            bar_chart(
                clock[clock["moves"] > 0],
                "clock_left",
                "blunder_rate_pct",
                "blunders per 100 moves",
                report.CLOCK_SECONDS_LABELS,
                names,
            ),
            width="stretch",
        )
        with right:
            rushed = rushed_blunders(clock)
            r = correlation["r_clock_share_vs_blunder"]
            st.metric(
                "Blunders made with under 30 seconds left",
                f"{rushed['low']} of {rushed['all']:,}",
                f"{100 * rushed['low'] / max(rushed['all'], 1):.0f}% of my blunders",
                delta_color="off",
                delta_arrow="off",
                border=True,
                help=None
                if pd.isna(r)
                else f"Correlation between clock left and blundering: r = {r:+.2f} over "
                f"{int(correlation['moves_with_clock']):,} moves (0 = no link, negative = more blunders with less time).",
            )
            table(clock[clock["moves"] > 0], ["clock_left", "moves", "blunders", "blunder_rate_pct"])

    st.subheader("My 20 worst moves")
    st.caption(
        "Ranked by win chance thrown away in one move. Evaluations are in pawns from my side: +1.0 means I am a pawn up."
    )
    worst = tables["worst_moves"]
    sides = ["." if fen.split()[1] == "w" else "..." for fen in worst["fen"]]
    shown = pd.DataFrame(
        {
            "Game": worst["game_url"],
            "I played": [f"{n}{side} {san}" for n, side, san in zip(worst["move_number"], sides, worst["my_move"])],
            "Best was": worst["best_move"],
            "Before": worst["eval_before"].clip(-1000, 1000) / 100,
            "After": worst["eval_after"].clip(-1000, 1000) / 100,
            "Win chance lost": worst["win_drop"],
        }
    )
    st.dataframe(
        shown,
        hide_index=True,
        width="stretch",
        height=38 + 35 * len(shown),
        column_config={
            "Game": st.column_config.LinkColumn("Game", display_text="Open"),
            "Before": st.column_config.NumberColumn(
                "Eval before", format="%+.1f", help="Capped at +/-10; forced mates show as +/-10."
            ),
            "After": st.column_config.NumberColumn("Eval after", format="%+.1f"),
            "Win chance lost": st.column_config.ProgressColumn("Win chance lost", format="%.0f points", **PERCENT_BAR),
        },
    )

    with st.expander("How to read these numbers"):
        st.markdown(
            "- **Win chance** turns the engine's evaluation into a 0-100% chance of winning (Lichess's formula). "
            "Level is 50%; being a clean piece up is about 75%.\n"
            f"- **Move grades** measure how much win chance one move gave away: Inaccuracy {T.inaccuracy:g}+ points, "
            f"Mistake {T.mistake:g}+, Blunder {T.blunder:g}+. Change these in config.toml.\n"
            "- **Accuracy** (0-100) summarises a whole game from those losses, using Lichess's formula. "
            "Higher is better; it is not the share of best moves.\n"
            "- **Score** counts a win as 1 and a draw as ½, so 50% means as many wins as losses.\n"
            "- A missed mate while still winning easily costs almost no win chance, so it may not be graded as a blunder."
        )


# -------------------------------------------------------------------- page


def main() -> None:
    st.title("Chess analyzer")
    if not DB.exists():
        if IN_BROWSER:
            st.info("No analysed games have been published here yet.")
        else:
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
        choices.update({f"My last {n}": n for n in PRESETS if n < total})
        choices["Another number..."] = 0
        picked = choices[st.selectbox("How many", list(choices), help="Counted back from my most recent game.")]
        if picked == 0:
            picked = int(
                st.number_input("Most recent games", min_value=1, max_value=total, value=min(20, total), step=1)
            )
        last = None if picked is None or picked >= total else picked
        games = everything if last is None else everything.head(last)
        span = date_span(games["played_at"].iloc[-1], games["played_at"].iloc[0])
        st.caption(f"Played {span}. Both tabs use only these games.")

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
        st.caption(f"{len(shown):,} of {len(games):,} games. The percentage is my accuracy.")
    game = games.loc[index]

    game_view, stats_view = st.tabs(["Game review", "My statistics"])
    with game_view:
        game_tab(game, load_moves(game["id"], stamp))
    with stats_view:
        stats_tab(load_stats(stamp, last), games, total)


main()
