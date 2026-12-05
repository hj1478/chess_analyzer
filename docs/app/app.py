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
from pathlib import Path

import altair as alt
import chess
import chess.engine
import chess.svg
import pandas as pd
import streamlit as st

import analyze
import report

DB = Path("data/analysis.db")
CONFIG = Path("config.toml")
BOARD_SIZE = 480
IN_BROWSER = sys.platform == "emscripten"  # the static site (stlite): no engine available

# Classification marks: a colour dot plus the usual annotation glyph, so the
# three error classes never rely on colour alone.
CLASS_COLOR = {
    "Best": "#0aac23",
    "Excellent": "#00b894",
    "Good": "#9c9c9c",
    "Inaccuracy": "#fbb315",
    "Mistake": "#f18a59",
    "Blunder": "#dc3c3d",
}
CLASS_GLYPH = {"Inaccuracy": "?!", "Mistake": "?", "Blunder": "??"}

st.set_page_config(page_title="Chess analyzer", layout="wide")
DARK = getattr(getattr(st.context, "theme", None), "type", "light") == "dark"
SURFACE = "#191919" if DARK else "#ffffff"
INK = "#efefef" if DARK else "#191919"
INK_2 = "#9c9c9c" if DARK else "#666666"
GRID = "#303030" if DARK else "#e7e7e7"
SERIES = ["#338ced", "#e76624", "#00a888"] if DARK else ["#257de0", "#f47230", "#00b894"]


# -------------------------------------------------------------------- data


@st.cache_data(show_spinner=False)
def load_games(stamp: float) -> pd.DataFrame:
    with sqlite3.connect(DB) as conn:
        return pd.read_sql_query(
            "SELECT id, url, white, black, my_color, result, my_result, played_at, time_control, time_class,"
            " eco, opening, chess960, plies, accuracy, opponent_accuracy, engine, depth, time_limit"
            " FROM games ORDER BY played_at DESC, id",
            conn,
        )


@st.cache_data(show_spinner=False)
def load_moves(game_id: str, stamp: float) -> list[dict]:
    with sqlite3.connect(DB) as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute("SELECT * FROM moves WHERE game_id = ? ORDER BY ply", (game_id,)).fetchall()
    return [dict(row) for row in rows]


@st.cache_data(show_spinner=False)
def load_report(stamp: float) -> dict[str, pd.DataFrame]:
    return report.build(DB)


def reanalyze(game: pd.Series, depth: int) -> None:
    """Analyse one game again at `depth` and replace its rows."""
    cfg = analyze.load_config(CONFIG) if CONFIG.exists() else analyze.Config()
    with sqlite3.connect(DB) as conn:
        pgn = conn.execute("SELECT pgn FROM games WHERE id = ?", (game["id"],)).fetchone()[0]
    me = game["white"] if game["my_color"] == "white" else game["black"]
    engine = analyze.open_engine(cfg)
    try:
        row, moves = analyze.analyze_game(engine, pgn, me, chess.engine.Limit(depth=depth))
    finally:
        engine.quit()
    conn = analyze.connect(DB)
    try:
        analyze.save_game(conn, row, moves)
    finally:
        conn.close()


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


def eval_label(cp: int, mate: int | None) -> str:
    if mate is not None:
        return ("-" if cp < 0 else "+") + f"M{abs(mate)}" if mate else "mate"
    return f"{cp / 100:+.1f}"


def svg_image(svg: str, width: int) -> str:
    data = base64.b64encode(svg.encode()).decode()
    return f'<img src="data:image/svg+xml;base64,{data}" width="{width}" alt="chess board">'


def eval_bar(cp: int, mate: int | None, my_color: str) -> str:
    """Vertical bar: my share (bottom, in my colour) is my win probability."""
    mine = analyze.win_prob(cp)
    my_fill, their_fill = ("#f4f4f4", "#3a3a3a") if my_color == "white" else ("#3a3a3a", "#f4f4f4")
    return (
        f'<div title="My win probability {mine:.0f}%" style="width:28px;height:{BOARD_SIZE}px;'
        f"border:1px solid {GRID};border-radius:4px;overflow:hidden;display:flex;flex-direction:column\">"
        f'<div style="flex:{100 - mine:.2f};background:{their_fill}"></div>'
        f'<div style="flex:{mine:.2f};background:{my_fill}"></div></div>'
        f'<div style="width:30px;text-align:center;color:{INK};font-size:0.8rem;margin-top:4px">'
        f"{eval_label(cp, mate)}</div>"
    )


def move_cell(row: dict | None, current: bool) -> str:
    if row is None:
        return '<td style="border:none"></td>'
    label = row["classification"]
    dot = f'<span style="display:inline-block;width:9px;height:9px;border-radius:50%;background:{CLASS_COLOR[label]};margin-right:6px"></span>'
    text = html.escape(row["san"]) + CLASS_GLYPH.get(label, "")
    weight = "600" if row["mine"] else "400"
    background = f"background:{GRID};" if current else ""
    return (
        f'<td title="{label}, {row["win_drop"]:.1f} win% lost" style="padding:2px 10px 2px 6px;border:none;border-radius:4px;'
        f'{background}font-weight:{weight};white-space:nowrap">{dot}{text}</td>'
    )


def move_list(moves: list[dict], ply: int) -> str:
    by_turn: dict[int, dict[str, dict]] = {}
    for row in moves:
        by_turn.setdefault(row["move_number"], {})[row["color"]] = row
    lines = []
    for number, pair in by_turn.items():
        cells = "".join(move_cell(pair.get(c), bool(pair.get(c)) and pair[c]["ply"] == ply) for c in ("white", "black"))
        lines.append(
            f'<tr style="border:none"><td style="color:{INK_2};padding:2px 8px 2px 0;text-align:right;border:none">'
            f"{number}.</td>{cells}</tr>"
        )
    legend = " ".join(
        f'<span style="white-space:nowrap;margin-right:10px"><span style="display:inline-block;width:9px;height:9px;'
        f'border-radius:50%;background:{color};margin-right:4px"></span>{name}{" " + CLASS_GLYPH[name] if name in CLASS_GLYPH else ""}</span>'
        for name, color in CLASS_COLOR.items()
    )
    return (
        f'<div style="max-height:{BOARD_SIZE - 150}px;overflow-y:auto;color:{INK};font-size:0.92rem">'
        f'<table style="border-collapse:separate;border-spacing:0 1px;border:none">{"".join(lines)}</table></div>'
        f'<div style="color:{INK_2};font-size:0.78rem;margin-top:8px">{legend}<br>My moves are in bold.</div>'
    )


def step(delta: int, last: int) -> None:
    st.session_state.ply = min(max(st.session_state.ply + delta, 0), last)


def game_tab(game: pd.Series, moves: list[dict]) -> None:
    last = len(moves)
    if st.session_state.get("game_id") != game["id"]:
        st.session_state.game_id = game["id"]
        st.session_state.ply = 0
    st.session_state.ply = min(st.session_state.get("ply", 0), last)
    ply = st.session_state.ply

    chess960 = bool(game["chess960"])
    board, engine_view = position(moves, ply, chess960)
    played = moves[ply - 1] if ply else None

    arrows = []
    if engine_view["line"]:
        best = chess.Move.from_uci(engine_view["line"].split()[0])
        arrows.append(chess.svg.Arrow(best.from_square, best.to_square, color=SERIES[0] + "cc"))
    svg = chess.svg.board(
        board,
        orientation=chess.WHITE if game["my_color"] == "white" else chess.BLACK,
        lastmove=chess.Move.from_uci(played["uci"]) if played else None,
        arrows=arrows,
        size=BOARD_SIZE,
    )

    bar_col, board_col, side_col = st.columns([0.6, 7, 6], gap="small")
    with bar_col:
        st.markdown(eval_bar(engine_view["eval"], engine_view["mate"], game["my_color"]), unsafe_allow_html=True)
    with board_col:
        st.markdown(svg_image(svg, BOARD_SIZE), unsafe_allow_html=True)
        first, prev, nxt, end = st.columns(4)
        first.button("First", on_click=step, args=(-last, last), disabled=ply == 0, width="stretch")
        prev.button("Prev", on_click=step, args=(-1, last), disabled=ply == 0, width="stretch")
        nxt.button("Next", on_click=step, args=(1, last), disabled=ply == last, width="stretch")
        end.button("Last", on_click=step, args=(last, last), disabled=ply == last, width="stretch")
        if last:
            st.slider("Move", 0, last, key="ply", label_visibility="collapsed")

    with side_col:
        if played:
            number = f"{played['move_number']}{'.' if played['color'] == 'white' else '...'}"
            who = "My move" if played["mine"] else "Opponent's move"
            note = f"**{number} {played['san']}** · {who} · {played['classification']}"
            if played["classification"] != "Best" and played["best_move_san"]:
                note += f" ({played['win_drop']:.1f} win% lost; best was {played['best_move_san']})"
            st.markdown(note)
        else:
            st.markdown("**Start position**")

        if engine_view["line"]:
            line = [chess.Move.from_uci(uci) for uci in engine_view["line"].split()]
            try:
                text = board.variation_san(line)
            except ValueError:
                text = engine_view["line"]
            st.markdown(
                f"Engine's best line ({eval_label(engine_view['eval'], engine_view['mate'])} for me, arrow on the board):"
            )
            st.code(text, language=None, wrap_lines=True)
        elif board.is_game_over():
            st.markdown("Game over: no engine line.")

        st.markdown(move_list(moves, ply), unsafe_allow_html=True)

    st.divider()
    limit = f"depth {int(game['depth'])}" if pd.notna(game["depth"]) else f"{game['time_limit']}s per position"
    if IN_BROWSER:
        st.caption(f"Analysis: {game['engine']}, {limit}. Re-analysis needs Stockfish, so it only works when run locally.")
        return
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


# ------------------------------------------------------------------- stats


def base(chart: alt.Chart, height: int | alt.Step = 240) -> alt.Chart:
    return (
        chart.properties(height=height)
        .configure(background=SURFACE)
        .configure_view(stroke=None)
        .configure_axis(
            gridColor=GRID, domainColor=GRID, tickColor=GRID, labelColor=INK_2, titleColor=INK_2, labelFontSize=12
        )
        .configure_legend(labelColor=INK_2, titleColor=INK_2)
    )


def bar_chart(data: pd.DataFrame, category: str, value: str, value_title: str, order: list[str]) -> alt.Chart:
    """One measure across a few categories: one hue, value at the bar end."""
    y = alt.Y(f"{category}:N", sort=order, title=None, axis=alt.Axis(grid=False))
    x = alt.X(f"{value}:Q", title=value_title, axis=alt.Axis(grid=True, tickCount=5))
    tooltip = [alt.Tooltip(f"{c}:{'N' if data[c].dtype == object else 'Q'}", format="" if data[c].dtype == object else ".1f") for c in data.columns]
    bars = alt.Chart(data).mark_bar(size=20, color=SERIES[0], cornerRadiusEnd=4).encode(x=x, y=y, tooltip=tooltip)
    labels = (
        alt.Chart(data)
        .mark_text(align="left", dx=6, color=INK, fontSize=12)
        .encode(x=x, y=y, text=alt.Text(f"{value}:Q", format=".1f"))
    )
    return base(bars + labels, height=alt.Step(34))


def trend_chart(data: pd.DataFrame, value: str, title: str) -> alt.Chart:
    x = alt.X("month:O", title=None, axis=alt.Axis(labelAngle=0, grid=False))
    y = alt.Y(f"{value}:Q", title=title, scale=alt.Scale(zero=False), axis=alt.Axis(tickCount=5))
    tooltip = [
        alt.Tooltip("month:O"),
        alt.Tooltip(f"{value}:Q", format=".1f", title=title),
        alt.Tooltip("games:Q"),
    ]
    line = alt.Chart(data).mark_line(strokeWidth=2, color=SERIES[0]).encode(x=x, y=y)
    points = (
        alt.Chart(data)
        .mark_point(size=90, filled=True, opacity=1, color=SERIES[0], stroke=SURFACE, strokeWidth=2)
        .encode(x=x, y=y, tooltip=tooltip)
    )
    return base(line + points, height=220)


def swing_chart(swings: pd.DataFrame) -> alt.Chart:
    long = swings.melt(id_vars="eval_swing_cp", value_vars=report.PHASES, var_name="phase", value_name="blunders")
    long["order"] = long["phase"].map({p: i for i, p in enumerate(report.PHASES)})
    chart = (
        alt.Chart(long)
        .mark_bar(size=24, stroke=SURFACE, strokeWidth=2)
        .encode(
            x=alt.X("eval_swing_cp:N", sort=report.SWING_LABELS, title="centipawns lost", axis=alt.Axis(labelAngle=0, grid=False)),
            y=alt.Y("blunders:Q", title="blunders", axis=alt.Axis(tickMinStep=1)),
            color=alt.Color("phase:N", sort=report.PHASES, scale=alt.Scale(domain=report.PHASES, range=SERIES), title=None),
            order=alt.Order("order:Q"),
            tooltip=["phase:N", "eval_swing_cp:N", "blunders:Q"],
        )
    )
    return base(chart)


def table(data: pd.DataFrame, **kwargs) -> None:
    st.dataframe(data.round(2), hide_index=True, width="stretch", **kwargs)


def stats_tab(tables: dict[str, pd.DataFrame], games: pd.DataFrame) -> None:
    moves = int(tables["by_color"]["moves"].sum())
    blunders = int(tables["by_color"]["blunders"].sum())
    scored = games["my_result"].map({"win": 1.0, "draw": 0.5, "loss": 0.0}).dropna()
    tiles = st.columns(4)
    tiles[0].metric("Games", len(games))
    tiles[1].metric("Score", f"{100 * scored.mean():.0f}%" if len(scored) else "-")
    tiles[2].metric("Average accuracy", f"{games['accuracy'].mean():.1f}%")
    tiles[3].metric("Blunder rate", f"{100 * blunders / moves:.1f}% of moves" if moves else "-")

    st.subheader("Trend by month")
    months = tables["by_month"]
    left, right = st.columns(2)
    left.altair_chart(trend_chart(months, "accuracy", "accuracy %"), width="stretch")
    right.altair_chart(trend_chart(months, "blunder_rate_pct", "blunders per 100 moves"), width="stretch")
    table(months)

    st.subheader("By time control and colour")
    left, right = st.columns(2)
    classes = tables["by_time_control"].assign(w=lambda d: d["accuracy"] * d["games"]).groupby("time_class", as_index=False).agg(
        games=("games", "sum"), w=("w", "sum")
    )
    classes["accuracy"] = classes["w"] / classes["games"]
    classes = classes.drop(columns="w").sort_values("games", ascending=False)
    left.altair_chart(bar_chart(classes, "time_class", "accuracy", "accuracy %", list(classes["time_class"])), width="stretch")
    colours = tables["by_color"][["my_color", "games", "accuracy"]]
    right.altair_chart(bar_chart(colours, "my_color", "accuracy", "accuracy %", ["white", "black"]), width="stretch")
    table(tables["by_time_control"])
    table(tables["by_color"])

    st.subheader(report.TITLES["openings"])
    table(tables["openings"])

    st.subheader(report.TITLES["phases"])
    left, right = st.columns(2)
    phases = tables["phases"][["phase", "moves", "blunders", "blunder_rate_pct"]]
    left.altair_chart(bar_chart(phases, "phase", "blunder_rate_pct", "blunders per 100 moves", report.PHASES), width="stretch")
    right.altair_chart(swing_chart(tables["eval_swings"]), width="stretch")
    table(tables["phases"])
    table(tables["eval_swings"])

    st.subheader("Time trouble")
    clock = tables["time_trouble_seconds"]
    correlation = tables["time_trouble_correlation"].iloc[0]
    if clock["moves"].sum() == 0:
        st.info("No clocked (non-daily) games analysed yet.")
    else:
        left, right = st.columns(2)
        left.altair_chart(
            bar_chart(clock[clock["moves"] > 0], "clock_left", "blunder_rate_pct", "blunders per 100 moves", report.CLOCK_SECONDS_LABELS),
            width="stretch",
        )
        with right:
            if pd.notna(correlation["r_clock_share_vs_blunder"]):
                st.metric("Correlation: clock share left vs blunder", f"{correlation['r_clock_share_vs_blunder']:+.2f}")
            st.caption(
                f"Pearson r over {int(correlation['moves_with_clock'])} of my moves in live games. Negative means "
                "more blunders with less time left. Daily games are excluded."
            )
        table(clock)
        table(tables["time_trouble"])

    st.subheader(report.TITLES["worst_moves"])
    table(tables["worst_moves"], column_config={"game_url": st.column_config.LinkColumn("game_url")})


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
    games = load_games(stamp)
    if games.empty:
        st.error(f"{DB} has no analysed games yet. Run `python analyze.py`.")
        st.stop()

    def label(i: int) -> str:
        g = games.loc[i]
        accuracy = f"{g['accuracy']:.0f}%" if pd.notna(g["accuracy"]) else "-"
        return f"{(g['played_at'] or '')[:10]}  {g['white']} - {g['black']}  {g['result']}  ({accuracy})"

    with st.sidebar:
        st.header("Game")
        index = st.selectbox("Pick a game", games.index, format_func=label, help="Type to search by player or date.")
        game = games.loc[index]
        st.markdown(
            f"**{game['white']}** vs **{game['black']}**  \n"
            f"{game['result']} · I played {game['my_color']}  \n"
            f"{game['eco'] or ''} {game['opening'] or ''}  \n"
            f"{game['time_class'] or 'unknown'} ({game['time_control']})"
        )
        if pd.notna(game["accuracy"]):
            mine, theirs = st.columns(2)
            mine.metric("My accuracy", f"{game['accuracy']:.1f}%")
            if pd.notna(game["opponent_accuracy"]):
                theirs.metric("Opponent", f"{game['opponent_accuracy']:.1f}%")
        if game["url"]:
            st.link_button("Open on chess.com", game["url"])

    game_view, stats_view = st.tabs(["Game", "Statistics"])
    with game_view:
        game_tab(game, load_moves(game["id"], stamp))
    with stats_view:
        stats_tab(load_report(stamp), games)


main()
