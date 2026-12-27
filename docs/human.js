// How a person looks at a move: what tempts them, and which dangers they see and which they miss.
// The bot's easier levels use this to choose moves; fit_bot.py learned the weights from real games.

const VALUE = { p: 1, n: 3, b: 3, r: 5, q: 9, k: 0 };
const other = (color) => (color === "w" ? "b" : "w");
const file = (square) => square.charCodeAt(0) - 97, rank = (square) => +square[1] - 1;
const apart = (a, b) => Math.max(Math.abs(file(a) - file(b)), Math.abs(rank(a) - rank(b)));
const middle = (square) => Math.max(Math.abs(file(square) - 3.5), Math.abs(rank(square) - 3.5));

/** What can simply be won by taking on a square: the whole piece if nothing guards it, else the gain of the cheapest swap. */
function risk(chess, square, piece) {
  const enemies = chess.attackers(square, other(piece.color));
  if (!enemies.length || piece.type === "k") return 0;
  const guarded = chess.attackers(square, piece.color).length > 0;
  if (!guarded) return VALUE[piece.type];
  const cheapest = Math.min(...enemies.map((from) => VALUE[chess.get(from).type] || 99));
  return Math.max(0, VALUE[piece.type] - cheapest);
}

/** square -> what can be won there, for the pieces of one side. */
function risks(chess, color) {
  const out = {};
  for (const row of chess.board()) for (const piece of row) {
    if (piece?.color !== color) continue;
    const worth = risk(chess, piece.square, piece);
    if (worth) out[piece.square] = worth;
  }
  return out;
}
const total = (danger) => Object.values(danger).reduce((a, b) => a + b, 0);

const winning = ({ cp, mate }) => (mate !== null ? (mate > 0 ? 1 : 0) : 1 / (1 + Math.exp(-0.00368208 * cp)));
const points = ({ cp, mate }) => (mate !== null ? (mate > 0 ? 1500 : -1500) : Math.max(-1500, Math.min(1500, cp)));

const NAMES = ["lost chance", "lost pawns", "walks into it", "leaves it hanging", "uncovers it", "gets mated", "loses by taking",
  "takes", "takes safely", "takes back", "check", "saves a piece", "still hanging", "stands in danger", "attacks", "castles", "promotes", "mate in one",
  "knight", "bishop", "rook", "queen", "king", "king late", "backwards", "to the middle", "far from the last move"];
const COSTS = 7;  // the first ones are about what the move costs; the rest about how it looks
// From 6,288 moves of my opponents rated 450 and up, by fit_bot.py. Above 0 attracts them, below 0 puts them off.
const WEIGHTS = [-1.11, -1.04, -0.24, -0.23, 0.07, 0.62, 0.77, 4.33, 1.60, 0.83, 1.17, 1.37, -1.72, -4.47, 1.35, 2.65, 2.26, 1.05, 0.32, 0.17, -0.13, -0.31, -0.42, 0.23, -0.43, 0.54, -1.53];

/**
 * One row of numbers for each of the engine's `lines` (one per legal move, best first), in the order of NAMES.
 * `last` is the move just made against us (UCI), if known. `chess` is left as it was.
 */
export function look(chess, lines, last = null) {
  const me = chess.turn(), them = other(me), before = risks(chess, me), theirs = total(risks(chess, them));
  const top = Math.max(...lines.map(winning)), best = Math.max(...lines.map(points));
  const late = chess.board().flat().filter((p) => p && !"pk".includes(p.type)).length <= 4;
  return lines.map((found) => {
    const [uci, reply] = found.line, from = uci.slice(0, 2), to = uci.slice(2, 4);
    const move = chess.move({ from, to, promotion: uci[4] });
    const after = risks(chess, me), threat = total(risks(chess, them)), mated = chess.isCheckmate();
    const pawns = Math.log1p((best - points(found)) / 100);
    const hit = reply?.slice(2, 4), victim = hit ? chess.get(hit) : null, taken = victim?.color === me;
    const check = chess.inCheck();
    chess.undo();
    const gain = move.captured ? VALUE[move.captured] : 0, danger = after[to] ?? 0, forward = me === "w" ? 1 : -1;
    return [
      top - winning(found), pawns, taken && hit === to ? pawns : 0, taken && hit !== to && before[hit] ? pawns : 0,
      taken && hit !== to && !before[hit] ? pawns : 0, found.mate !== null && found.mate < 0 ? 1 : 0, gain ? pawns : 0,
      gain / 9, Math.max(0, gain - danger) / 9, last && move.captured && last.slice(2, 4) === to ? 1 : 0, check ? 1 : 0,
      (before[from] ?? 0) / 9, (total(after) - danger) / 9, danger / 9, Math.max(0, threat - theirs) / 9,
      /[kq]/.test(move.flags) ? 1 : 0, move.promotion === "q" ? 1 : 0, mated ? 1 : 0,
      ...["n", "b", "r", "q", "k"].map((type) => (move.piece === type ? 1 : 0)), move.piece === "k" && late ? 1 : 0,
      (rank(to) - rank(from)) * forward < 0 ? 1 : 0, (middle(from) - middle(to)) / 3, last ? apart(to, last.slice(2, 4)) / 7 : 0,
    ];
  });
}

/**
 * How likely a person is to play each of `lines`. `care` is how much they think about what a move costs: 1 is my
 * opponents, 0 only sees what is right in front of them.
 */
export function chances(chess, lines, last, care) {
  const scores = look(chess, lines, last).map((seen) => seen.reduce((sum, x, i) => sum + x * WEIGHTS[i] * (i < COSTS ? care : 1), 0));
  const top = Math.max(...scores), weights = scores.map((score) => Math.exp(score - top)), all = weights.reduce((a, b) => a + b);
  return weights.map((weight) => weight / all);
}
