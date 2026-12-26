// An opponent whose strength you can choose.
//
// Stockfish's own strength limit starts at about 1320, far above a beginner. So the easier levels choose moves the way
// people do: the engine scores every legal move, and the bot picks one at random, favouring good ones. Most of the time
// it is careful; now and then it is careless, and then a bad move is almost as likely as a good one.
//
// `mix` is [how often careless, spread when careful, spread when careless]; a spread is in points of winning chance.
// Level 3 was fitted to about 1,600 moves by this player's own opponents rated 300-650: it finds a near-best move and
// blunders about as often as they do.
import { Chess } from "chess";
import { ask } from "engine";

export const LEVELS = [
  { name: "Beginner", note: "Makes big mistakes all the time.", mix: [0.65, 6, 45] },
  { name: "Easy", note: "Blunders more often than the players you meet.", mix: [0.5, 3.5, 30] },
  { name: "Like your opponents", note: "Blunders about as often as the players you meet, rated 300 to 650.", mix: [0.4, 2.5, 20] },
  { name: "A step up", note: "Makes fewer and smaller mistakes than the players you meet.", mix: [0.3, 2, 13] },
  { name: "About 1300", note: "Stockfish held back to about 1300.", elo: 1320 },
  { name: "About 1600", note: "Stockfish held back to about 1600.", elo: 1600 },
  { name: "About 1900", note: "Stockfish held back to about 1900.", elo: 1900 },
  { name: "About 2300", note: "Stockfish held back to about 2300.", elo: 2300 },
  { name: "Full strength", note: "Stronger than any human.", elo: 0 },
];

const chance = ({ cp, mate }) => (mate !== null ? (mate > 0 ? 100 : 0) : 100 / (1 + Math.exp(-0.00368208 * cp)));

/** The bot's move (UCI) after `moves` from `fen`, or null if something else was asked meanwhile. */
export async function chooseMove(fen, moves, level, random = Math.random) {
  const { mix, elo } = LEVELS[level];
  if (!mix) return (await ask({ fen, moves, elo, go: elo ? "go movetime 300" : "go movetime 1000" }))?.best ?? null;

  const chess = new Chess(fen);
  for (const uci of moves) chess.move({ from: uci.slice(0, 2), to: uci.slice(2, 4), promotion: uci[4] });
  const answer = await ask({ fen, moves, many: chess.moves().length, go: "go depth 7 movetime 1200" });
  if (!answer) return null;
  const [careless, narrow, wide] = mix, spread = random() < careless ? wide : narrow;
  const chances = answer.lines.map(chance), best = Math.max(...chances);
  const weights = chances.map((c) => Math.exp((c - best) / spread));
  let left = random() * weights.reduce((a, b) => a + b);
  const picked = weights.findIndex((weight) => (left -= weight) < 0);
  return answer.lines[Math.max(0, picked)].line[0];
}
