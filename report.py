#!/usr/bin/env python3
"""Print statistics from data/analysis.db and export them as CSV.

    python report.py                  # tables to the terminal, CSVs to data/reports/
    python report.py --db data/analysis.db --out data/reports
    python report.py --last 50        # my 50 most recent games only

All statistics are about MY moves. Phases: opening = moves 1-12, endgame =
later positions with at most 6 queens/rooks/bishops/knights left on the board
(Lichess's endgame rule), middlegame = everything in between.
"""

from __future__ import annotations

import argparse
import sqlite3
import sys
from pathlib import Path

import pandas as pd
from rich.console import Console
from rich.table import Table

OPENING_MOVES = 12
ENDGAME_PIECES = 6
PHASES = ["opening", "middlegame", "endgame"]
EVAL_CAP = 1000  # evals are capped here before measuring a swing, so mates do not dwarf everything
SWING_BINS = [0, 100, 200, 300, 500, 1000, float("inf")]
SWING_LABELS = ["<100", "100-199", "200-299", "300-499", "500-999", "1000+"]
CLOCK_SHARE_BINS = [-float("inf"), 0.05, 0.10, 0.25, 0.50, float("inf")]
CLOCK_SHARE_LABELS = ["<5%", "5-10%", "10-25%", "25-50%", "50%+"]
CLOCK_SECONDS_BINS = [-float("inf"), 10, 30, 60, 180, float("inf")]
CLOCK_SECONDS_LABELS = ["<10s", "10-30s", "30-60s", "1-3min", "3min+"]

TITLES = {
    "by_time_control": "Accuracy and blunder rate by time control",
    "by_color": "Accuracy and blunder rate by colour",
    "by_month": "Accuracy and blunder rate by month",
    "openings": "Top 10 openings by games played",
    "phases": "Where my blunders happen",
    "eval_swings": "Eval swing of my blunders (centipawns lost, by phase)",
    "worst_moves": f"Worst 20 moves (eval_drop measured with evals capped at +/-{EVAL_CAP})",
    "time_trouble": "Blunders by share of clock remaining",
    "time_trouble_seconds": "Blunders by seconds remaining",
    "time_trouble_correlation": "Correlation between time remaining and blunders",
}

console = Console()


# The N most recently played games (bind N; -1 means all). app.py lists games in the same order.
RECENT_GAMES = "SELECT id FROM games ORDER BY played_at DESC, id LIMIT ?"


def phase_of(move_number: int, fen: str) -> str:
    if move_number <= OPENING_MOVES:
        return "opening"
    pieces = sum(fen.split(" ", 1)[0].count(c) for c in "QRBNqrbn")
    return "endgame" if pieces <= ENDGAME_PIECES else "middlegame"


def load(db: Path | str, last: int | None = None) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Return (games, my moves joined with their game's columns).

    `last` keeps only that many of the most recently played games.
    """
    limit = (-1 if last is None else max(0, last),)  # LIMIT -1 is "no limit" in SQLite
    conn = sqlite3.connect(f"file:{Path(db).as_posix()}?mode=ro", uri=True)
    try:
        games = pd.read_sql_query(
            "SELECT id, url, my_color, my_result, score, played_at, time_control, time_class,"
            f" base_seconds, eco, opening, accuracy FROM games WHERE id IN ({RECENT_GAMES})",
            conn,
            params=limit,
        )
        moves = pd.read_sql_query(
            f"SELECT * FROM moves WHERE mine = 1 AND game_id IN ({RECENT_GAMES}) ORDER BY game_id, ply",
            conn,
            params=limit,
        )
    finally:
        conn.close()

    games["month"] = games["played_at"].str[:7].fillna("unknown")
    for column in ("time_class", "time_control", "eco", "opening"):
        games[column] = games[column].fillna("unknown")

    keys = ["id", "url", "my_color", "month", "time_class", "time_control", "base_seconds"]
    moves = moves.merge(games[keys], left_on="game_id", right_on="id", how="inner").drop(columns="id")
    moves["blunder"] = moves["classification"] == "Blunder"
    moves["phase"] = [phase_of(n, fen) for n, fen in zip(moves["move_number"], moves["fen"])]
    moves["eval_drop"] = moves["eval_before"].clip(-EVAL_CAP, EVAL_CAP) - moves["eval_after"].clip(-EVAL_CAP, EVAL_CAP)
    return games, moves


def summary(games: pd.DataFrame, moves: pd.DataFrame, keys: list[str]) -> pd.DataFrame:
    """Games, score, accuracy and blunder rate grouped by `keys`."""
    by_game = games.groupby(keys).agg(
        games=("id", "size"),
        score_pct=("score", lambda s: 100 * s.mean()),
        accuracy=("accuracy", "mean"),
    )
    by_move = moves.groupby(keys).agg(moves=("ply", "size"), blunders=("blunder", "sum"))
    out = by_game.join(by_move).fillna({"moves": 0, "blunders": 0})
    out[["moves", "blunders"]] = out[["moves", "blunders"]].astype(int)
    out["blunder_rate_pct"] = 100 * out["blunders"] / out["moves"].where(out["moves"] > 0)
    out["blunders_per_game"] = out["blunders"] / out["games"]
    return out.reset_index()


def openings(games: pd.DataFrame, top: int = 10) -> pd.DataFrame:
    out = (
        games.groupby(["eco", "opening"])
        .agg(games=("id", "size"), score_pct=("score", lambda s: 100 * s.mean()), accuracy=("accuracy", "mean"))
        .reset_index()
    )
    return out.sort_values(["games", "eco"], ascending=[False, True]).head(top).reset_index(drop=True)


def phases(moves: pd.DataFrame) -> pd.DataFrame:
    out = (
        moves.groupby("phase")
        .agg(
            moves=("ply", "size"),
            blunders=("blunder", "sum"),
            mistakes=("classification", lambda s: (s == "Mistake").sum()),
            inaccuracies=("classification", lambda s: (s == "Inaccuracy").sum()),
            avg_win_drop=("win_drop", "mean"),
        )
        .reindex(PHASES)
        .fillna(0)
    )
    out[["moves", "blunders", "mistakes", "inaccuracies"]] = out[
        ["moves", "blunders", "mistakes", "inaccuracies"]
    ].astype(int)
    out["blunder_rate_pct"] = 100 * out["blunders"] / out["moves"].where(out["moves"] > 0)
    total = out["blunders"].sum()
    out["share_of_blunders_pct"] = 100 * out["blunders"] / total if total else 0.0
    order = [
        "moves",
        "blunders",
        "blunder_rate_pct",
        "share_of_blunders_pct",
        "mistakes",
        "inaccuracies",
        "avg_win_drop",
    ]
    return out[order].reset_index()


def eval_swings(moves: pd.DataFrame) -> pd.DataFrame:
    blunders = moves[moves["blunder"]]
    swing = pd.cut(blunders["eval_drop"].clip(lower=0), SWING_BINS, labels=SWING_LABELS, right=False)
    out = pd.crosstab(swing, blunders["phase"], dropna=False).reindex(index=SWING_LABELS, columns=PHASES, fill_value=0)
    out["total"] = out.sum(axis=1)
    out.index.name = "eval_swing_cp"
    out.columns.name = None
    return out.reset_index().astype({"eval_swing_cp": str})


def worst_moves(moves: pd.DataFrame, top: int = 20) -> pd.DataFrame:
    worst = moves.sort_values(["win_drop", "eval_drop"], ascending=False).head(top)
    return pd.DataFrame(
        {
            "game_url": worst["url"].fillna(worst["game_id"]),
            "move_number": worst["move_number"],
            "my_move": worst["san"],
            "best_move": worst["best_move_san"],
            "eval_before": worst["eval_before"],
            "eval_after": worst["eval_after"],
            "eval_drop": worst["eval_drop"],
            "win_drop": worst["win_drop"],
            "fen": worst["fen"],
        }
    ).reset_index(drop=True)


def clocked_moves(moves: pd.DataFrame) -> pd.DataFrame:
    """My moves from live games that carry a %clk reading."""
    clocked = moves[(moves["time_class"] != "daily") & moves["clock"].notna() & (moves["base_seconds"] > 0)].copy()
    clocked["clock_share"] = clocked["clock"] / clocked["base_seconds"]
    return clocked


def by_clock(clocked: pd.DataFrame, column: str, bins: list[float], labels: list[str], name: str) -> pd.DataFrame:
    bucket = pd.cut(clocked[column], bins, labels=labels, right=False)
    out = (
        clocked.groupby(bucket, observed=False)
        .agg(moves=("ply", "size"), blunders=("blunder", "sum"), avg_win_drop=("win_drop", "mean"))
        .reindex(labels)
    )
    out[["moves", "blunders"]] = out[["moves", "blunders"]].fillna(0).astype(int)
    out["blunder_rate_pct"] = 100 * out["blunders"] / out["moves"].where(out["moves"] > 0)
    out.index.name = name
    return out[["moves", "blunders", "blunder_rate_pct", "avg_win_drop"]].reset_index().astype({name: str})


def clock_correlation(clocked: pd.DataFrame) -> pd.DataFrame:
    """Pearson r of clock share left vs blundering; negative = worse when short of time."""

    def r(column: pd.Series) -> float:
        if len(clocked) < 3 or column.nunique() < 2 or clocked["clock_share"].nunique() < 2:
            return float("nan")
        return float(clocked["clock_share"].corr(column.astype(float)))

    return pd.DataFrame(
        [
            {
                "moves_with_clock": len(clocked),
                "r_clock_share_vs_blunder": r(clocked["blunder"]),
                "r_clock_share_vs_win_drop": r(clocked["win_drop"]),
            }
        ]
    )


def build(db: Path | str, last: int | None = None) -> dict[str, pd.DataFrame]:
    """Every report table, keyed by name (also the CSV file name); `last` as in load()."""
    games, moves = load(db, last)
    clocked = clocked_moves(moves)
    return {
        "by_time_control": summary(games, moves, ["time_class", "time_control"]).sort_values(
            "games", ascending=False, ignore_index=True
        ),
        "by_color": summary(games, moves, ["my_color"]),
        "by_month": summary(games, moves, ["month"]).sort_values("month", ignore_index=True),
        "openings": openings(games),
        "phases": phases(moves),
        "eval_swings": eval_swings(moves),
        "worst_moves": worst_moves(moves),
        "time_trouble": by_clock(clocked, "clock_share", CLOCK_SHARE_BINS, CLOCK_SHARE_LABELS, "clock_left"),
        "time_trouble_seconds": by_clock(clocked, "clock", CLOCK_SECONDS_BINS, CLOCK_SECONDS_LABELS, "clock_left"),
        "time_trouble_correlation": clock_correlation(clocked),
    }


def export_csv(tables: dict[str, pd.DataFrame], out_dir: Path | str) -> None:
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    for name, table in tables.items():
        table.round(2).to_csv(out_dir / f"{name}.csv", index=False)


def format_cell(value: object, decimals: int = 1) -> str:
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return "-"
    if isinstance(value, float):
        return f"{value:.{decimals}f}"
    return str(value)


def print_table(title: str, table: pd.DataFrame, decimals: int = 1) -> None:
    out = Table(title=title, title_justify="left", title_style="bold")
    for column in table.columns:
        numeric = pd.api.types.is_numeric_dtype(table[column])
        out.add_column(column, justify="right" if numeric else "left", overflow="fold")
    for row in table.itertuples(index=False):
        out.add_row(*(format_cell(v.item() if hasattr(v, "item") else v, decimals) for v in row))
    console.print(out)
    console.print()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Report on data/analysis.db.")
    parser.add_argument("--db", type=Path, default=Path("data/analysis.db"))
    parser.add_argument("--out", type=Path, default=Path("data/reports"), help="directory for the CSV files")
    parser.add_argument("--last", type=int, metavar="N", help="report on my N most recent games only")
    args = parser.parse_args(argv)
    if args.last is not None and args.last < 1:
        parser.error("--last must be at least 1")

    if not args.db.exists():
        console.print(f"[red]{args.db} not found.[/red] Run analyze.py first.")
        return 2
    tables = build(args.db, args.last)
    if tables["by_color"].empty:
        console.print(f"[red]{args.db} has no analysed games yet.[/red]")
        return 1
    console.print(f"{int(tables['by_color']['games'].sum())} game(s)" + (" (most recent only)" if args.last else ""))

    for name, table in tables.items():
        print_table(TITLES[name], table, decimals=2 if name == "time_trouble_correlation" else 1)
    if tables["time_trouble_correlation"]["r_clock_share_vs_blunder"].notna().all():
        console.print(
            "A negative r means more blunders with less time on the clock; "
            "values near 0 mean time pressure is not what drives them.\n"
        )
    else:
        console.print("Not enough clocked (non-daily) moves to measure time trouble.\n")
    export_csv(tables, args.out)
    console.print(f"CSV files written to {args.out}/")
    return 0


if __name__ == "__main__":
    sys.exit(main())
