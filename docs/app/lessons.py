"""Turn my analysed games into trends, an accuracy evaluation and lessons.

Used by app.py. Everything here is computed from data/analysis.db: the lessons
are chosen by how much win chance each kind of mistake has cost me, and every
practice position comes from one of my own games.
"""

from __future__ import annotations

import math
import statistics
from collections import Counter, defaultdict
from dataclasses import dataclass, field

import chess

import patterns

MIN_TREND_GAMES = 20  # fewer games than this get no trendline
RATING_WINDOW = 20  # games averaged at each end of a rating history
EXERCISES = 6  # practice positions per lesson
MAX_LESSONS = 4  # tactical lessons, before the opening one
MIN_LESSON_COUNT = 3  # a mistake seen less often than this is not a habit
OPENING_MOVES = 12
SLIP_COST = 5.0  # win-chance points a repeated opening move must lose on average (an inaccuracy)
SLIP_TIMES = 3
ACCURACY_BANDS = [(0, 50), (50, 60), (60, 70), (70, 80), (80, 90), (90, 101)]


# ----------------------------------------------------------------- trends


@dataclass
class Trend:
    """A straight line through one value per game, oldest game first."""

    start: float  # the line's value at the first game
    end: float  # and at the last
    per_100: float  # change per 100 games
    error: float  # standard error of per_100
    games: int

    @property
    def clear(self) -> bool:
        """Is the slope larger than chance alone usually gives (about 95%)?"""
        return abs(self.per_100) > 2 * self.error


def trend(values: list[float]) -> Trend | None:
    """Least-squares line through `values`, or None when there are too few games."""
    n = len(values)
    if n < MIN_TREND_GAMES:
        return None
    mean_x, mean_y = (n - 1) / 2, sum(values) / n
    sxx = sum((i - mean_x) ** 2 for i in range(n))
    slope = sum((i - mean_x) * (y - mean_y) for i, y in enumerate(values)) / sxx
    start = mean_y - slope * mean_x
    residual = sum((y - start - slope * i) ** 2 for i, y in enumerate(values))
    error = math.sqrt(residual / (n - 2) / sxx)
    return Trend(start, start + slope * (n - 1), 100 * slope, 100 * error, n)


def moving_average(values: list[float], window: int) -> list[float | None]:
    """Average of the last `window` values at each game; None until there are that many."""
    out: list[float | None] = []
    total = 0.0
    for i, value in enumerate(values):
        total += value
        if i >= window:
            total -= values[i - window]
        out.append(total / window if i >= window - 1 else None)
    return out


def average_window(games: int) -> int:
    return max(5, min(30, games // 8))


def rating_change(ratings: list[float], window: int = RATING_WINDOW) -> tuple[float, float] | None:
    """Average of the first and last `window` ratings; None if those would overlap."""
    if len(ratings) < 2 * window:
        return None
    return statistics.fmean(ratings[:window]), statistics.fmean(ratings[-window:])


# --------------------------------------------------------------- accuracy


def accuracy_bands(games: list[tuple[float, bool]]) -> list[dict]:
    """How many games fell in each accuracy band and how many of them I won. `games`: (accuracy, won)."""
    out = []
    for low, high in ACCURACY_BANDS:
        won = [w for accuracy, w in games if low <= accuracy < high]
        name = "under 50" if low == 0 else "90 or more" if high > 100 else f"{low} to {high - 1}"
        out.append(
            {"band": name, "games": len(won), "won": sum(won), "won_pct": 100 * sum(won) / len(won) if won else None}
        )
    return out


def better_than(accuracy: float, others: list[float]) -> float:
    """Percentage of `others` that this accuracy beats."""
    return 100 * sum(1 for other in others if other < accuracy) / len(others)


# ---------------------------------------------------------------- lessons


@dataclass(frozen=True)
class Text:
    title: str
    idea: str
    steps: tuple[str, ...]


LESSONS = {
    "hung_piece": Text(
        "Keep your pieces safe",
        "A piece is safe if nothing can take it, or if you can take back and not lose out. In these positions one of "
        "your pieces was neither.",
        (
            "Pick your move, but do not play it yet.",
            "Look at the square you are moving to: can anything take you there?",
            "Look at what you are leaving: was that piece protecting another one?",
            "Only then play it.",
        ),
    ),
    "allowed_mate": Text(
        "Guard your king first",
        "In these positions your move let your opponent force checkmate. Checks are the most dangerous moves they "
        "have, and there are usually only a few to look at.",
        (
            "Before you move, list every check your opponent could give next.",
            "For each one, find your king's way out.",
            "If there is no way out, your move has to deal with that first.",
        ),
    ),
    "missed_mate": Text(
        "Finish the game when you can",
        "You had a forced checkmate and played something else. Even in a winning position, a missed mate gives your "
        "opponent another chance.",
        (
            "When the enemy king has few squares, look at every check you have.",
            "For each check, ask where the king can go.",
            "If the answer is nowhere, that is the move.",
        ),
    ),
    "missed_capture": Text(
        "Take what is free",
        "Your opponents leave pieces unprotected too. These are the times you did not notice.",
        (
            "After every move your opponent makes, ask what it stopped protecting.",
            "Look at every capture you have, even the odd-looking ones.",
            "Count: if you win more than you lose, take it.",
        ),
    ),
    "allowed_fork": Text(
        "See the fork coming",
        "A fork is one piece attacking two of yours at once, so you can usually save only one. Knights are especially good at it.",
        (
            "Look at where each enemy knight could jump next.",
            "Look for enemy checks that also attack another piece.",
            "If one move would hit two of your pieces, move one of them now.",
        ),
    ),
    "missed_fork": Text(
        "Attack two things at once",
        "A fork wins material because your opponent can only save one piece. These are forks you had and did not play.",
        (
            "Look at your knight's jumps and your queen's checks.",
            "Ask which of them also attacks something unprotected.",
            "Start with checks: your opponent has to answer those.",
        ),
    ),
    "allowed_pin": Text(
        "Stay off the king's line",
        "A pinned piece cannot move without exposing something more valuable behind it, so it is easy to win.",
        (
            "Look along the lines and diagonals leading to your king and queen.",
            "Avoid leaving a single piece alone on such a line.",
        ),
    ),
    "missed_pin": Text(
        "Pin a piece and win it",
        "When an enemy piece stands in front of their king or queen, attacking it along that line often wins it.",
        (
            "Look for enemy pieces lined up with their king or queen.",
            "Attack the front one with a bishop, rook or queen.",
        ),
    ),
}


@dataclass
class Exercise:
    """One position from my games, with me to move."""

    fen: str
    chess960: bool
    color: str
    played: str  # SAN
    played_uci: str
    best: str
    best_uci: str
    win_before: float
    win_after: float
    move_label: str
    url: str | None
    played_at: str | None
    detail: str = ""  # what the tactic was, e.g. "Bxf3+ wins the queen"
    reply_uci: str | None = None  # the opponent's best answer to what I played


@dataclass
class Lesson:
    motif: str
    text: Text
    count: int
    cost: float  # win-chance points lost in total
    recent: int  # times in my last `recent_games` games
    recent_games: int
    trend: Trend | None  # occurrences per game
    note: str = ""  # something specific about how I make this mistake
    exercises: list[Exercise] = field(default_factory=list)


def _exercise(row: dict, detail: str = "", best: tuple[str, str] | None = None) -> Exercise:
    san, uci = best or (row["best_move_san"], row["best_move"])
    return Exercise(
        fen=row["fen"],
        chess960=bool(row["chess960"]),
        color=row["color"],
        played=row["san"],
        played_uci=row["uci"],
        best=san,
        best_uci=uci,
        win_before=row["win_before"],
        win_after=row["win_after"],
        move_label=f"{row['move_number']}{'.' if row['color'] == 'white' else '...'}",
        url=row["url"],
        played_at=row.get("played_at"),
        detail=detail,
        reply_uci=(row["refutation_line"] or "").split(" ")[0] or None,
    )


def moved_into_danger(row: dict) -> bool | None:
    """Was the piece I hung the one I had just moved (True) or another one (False)?"""
    reply = (row["refutation_line"] or "").split(" ")[0]
    return reply[2:4] == row["uci"][2:4] if reply else None


def _hung_note(rows: list[dict]) -> str:
    causes = [moved_into_danger(row) for row in rows]
    moved, left = causes.count(True), causes.count(False)
    if moved + left < 10:
        return ""
    share = 100 * moved / (moved + left)
    if share >= 60:
        return (
            f"In {share:.0f}% of these you moved the piece onto a square where it could be taken: step 2 is your fix."
        )
    if share <= 40:
        return f"In {100 - share:.0f}% of these you moved one piece and left another unprotected: step 3 is your fix."
    return (
        f"It happens both ways: {share:.0f}% of the time you moved a piece onto a square where it could be taken "
        f"(step 2), and {100 - share:.0f}% of the time you moved one piece and left another unprotected (step 3)."
    )


def _is_clear_exercise(motif: str, row: dict) -> bool:
    """Positions worth practising: something is still at stake and there is a better move."""
    if not row["best_move"] or row["best_move"] == row["uci"]:
        return False
    if motif == "missed_mate":
        return row["mate_before"] is not None and row["mate_before"] <= patterns.QUICK_MATE
    return row["win_before"] >= 35 and row["win_drop"] >= 20


def tactical_lessons(rows: list[dict], game_ids: list[str]) -> list[Lesson]:
    """My costliest kinds of mistake as lessons. `game_ids` is every game, oldest first."""
    findings, _, _ = patterns.find_patterns(rows)
    by_ply = {(row["game_id"], row["ply"]): row for row in rows}
    order = {gid: i for i, gid in enumerate(game_ids)}
    groups: dict[str, list[tuple[dict, str]]] = defaultdict(list)
    for finding in findings:
        if finding.motif in LESSONS:
            groups[finding.motif].append((by_ply[finding.game_id, finding.ply], finding.detail))

    recent_games = min(50, len(game_ids))
    recent_from = len(game_ids) - recent_games
    lessons = []
    for motif, found in groups.items():
        if len(found) < MIN_LESSON_COUNT:
            continue
        found.sort(key=lambda item: (order[item[0]["game_id"]], item[0]["ply"]), reverse=True)  # newest first
        per_game = Counter(row["game_id"] for row, _ in found)
        exercises, seen = [], set()
        for row, detail in found:
            if len(exercises) == EXERCISES:
                break
            if row["game_id"] not in seen and _is_clear_exercise(motif, row):
                seen.add(row["game_id"])  # one position per game, for variety
                exercises.append(_exercise(row, detail))
        lessons.append(
            Lesson(
                motif=motif,
                text=LESSONS[motif],
                count=len(found),
                cost=sum(row["win_drop"] for row, _ in found),
                recent=sum(1 for row, _ in found if order[row["game_id"]] >= recent_from),
                recent_games=recent_games,
                trend=trend([float(per_game[gid]) for gid in game_ids]),
                note=_hung_note([row for row, _ in found]) if motif == "hung_piece" else "",
                exercises=exercises,
            )
        )
    lessons.sort(key=lambda lesson: lesson.cost, reverse=True)
    return lessons[:MAX_LESSONS]


@dataclass
class OpeningSlip:
    """A move I keep playing in the same early position although it costs me."""

    line: str  # the moves leading to the position, e.g. "1. e4 d5"
    seen: int  # times I had this position
    times: int  # times I played the bad move
    average_cost: float
    last_played: str | None
    exercise: Exercise


def opening_line(moves: list[str]) -> str:
    """['e4', 'd5', 'Nf3'] -> '1. e4 d5 2. Nf3'."""
    return " ".join(f"{i // 2 + 1}. {san}" if i % 2 == 0 else san for i, san in enumerate(moves))


def opening_slips(rows: list[dict], sans: dict[str, list[str]], top: int = 5) -> list[OpeningSlip]:
    """Opening mistakes I have repeated, costliest first. `rows` is oldest first; `sans` is each game's moves."""
    seen: Counter[str] = Counter()
    slips: dict[tuple[str, str], list[dict]] = defaultdict(list)
    for row in rows:
        if row["move_number"] > OPENING_MOVES or row["chess960"]:
            continue
        position = " ".join(row["fen"].split()[:4])  # without the move counters
        seen[position] += 1
        if row["uci"] != row["best_move"]:
            slips[position, row["uci"]].append(row)
    out = []
    for (position, _), group in slips.items():
        average = statistics.fmean(row["win_drop"] for row in group)
        if len(group) < SLIP_TIMES or average < SLIP_COST:
            continue
        latest = group[-1]
        best = Counter((row["best_move_san"], row["best_move"]) for row in group).most_common(1)[0][0]
        out.append(
            OpeningSlip(
                line=opening_line(sans[latest["game_id"]][: latest["ply"] - 1]),
                seen=seen[position],
                times=len(group),
                average_cost=average,
                last_played=latest.get("played_at"),
                exercise=_exercise(latest, best=best),
            )
        )
    out.sort(key=lambda slip: slip.times * slip.average_cost, reverse=True)
    return out[:top]


# --------------------------------------------------------------- practice


def legal_choices(fen: str, chess960: bool = False) -> dict[str, str]:
    """Every legal move as SAN -> plain words, e.g. 'Nxe5' -> 'Knight f3 takes e5'."""
    board = chess.Board(fen, chess960=chess960)
    order = [chess.KING, chess.QUEEN, chess.ROOK, chess.BISHOP, chess.KNIGHT, chess.PAWN]
    choices = []
    for move in board.legal_moves:
        kind = board.piece_type_at(move.from_square)
        start, end = chess.square_name(move.from_square), chess.square_name(move.to_square)
        if board.is_castling(move):
            words = "Castle " + ("kingside" if board.is_kingside_castling(move) else "queenside")
        else:
            words = f"{chess.piece_name(kind).capitalize()} {start} {'takes' if board.is_capture(move) else 'to'} {end}"
        if move.promotion:
            words += f", promoting to a {chess.piece_name(move.promotion)}"
        choices.append((order.index(kind), words, board.san(move)))
    return {san: words for _, words, san in sorted(choices)}


def check_guess(exercise: Exercise, guess: str) -> str:
    """'best', 'mate' (a different mating move), 'played' (my mistake again) or 'other'."""
    board = chess.Board(exercise.fen, chess960=exercise.chess960)
    move = board.parse_san(guess)
    if move == board.parse_uci(exercise.best_uci):
        return "best"
    if move == board.parse_uci(exercise.played_uci):
        return "played"
    board.push(move)
    return "mate" if board.is_checkmate() else "other"
