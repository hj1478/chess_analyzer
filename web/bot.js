// An opponent whose strength you can choose.
//
// Stockfish's own strength limit starts at about 1320, far above a beginner. So the easier levels choose moves the way
// people do: the engine looks at every legal move, human.js says how likely a person is to play it, and one is drawn at
// random with those chances. So they take what they can, take back, and answer threats, and when they blunder it is for
// a reason: they missed a threat, or saw something to take. They rarely give a piece away for nothing.
//
// `care` is how much they think about what a move costs. fit_bot.py learned the rest from the moves of this player's own
// opponents, and with 0.9 the bot blunders as often as they do: about one move in nine.
import { Chess } from "chess";
import { ask } from "engine";
import { chances } from "human";

export const LEVELS = [
  { name: "Beginner", note: "Plays what looks good and misses most threats.", care: 0.05 },
  { name: "Easy", note: "Makes the mistakes of the players you meet, but more often.", care: 0.35 },
  { name: "Like your opponents", note: "Learned from the players you meet, rated 450 to 800. Makes the same kind of mistakes, as often as they do.", care: 0.9 },
  { name: "A step up", note: "Makes fewer mistakes than the players you meet.", care: 1.25 },
  { name: "About 1300", note: "Stockfish held back to about 1300.", elo: 1320 },
  { name: "About 1600", note: "Stockfish held back to about 1600.", elo: 1600 },
  { name: "About 1900", note: "Stockfish held back to about 1900.", elo: 1900 },
  { name: "About 2300", note: "Stockfish held back to about 2300.", elo: 2300 },
  { name: "Full strength", note: "Stronger than any human.", elo: 0 },
];

/** The bot's move (UCI) after `moves` from `fen`, or null if something else was asked meanwhile. */
export async function chooseMove(fen, moves, level, random = Math.random) {
  const { care, elo } = LEVELS[level];
  if (care === undefined) return (await ask({ fen, moves, elo, go: elo ? "go movetime 300" : "go movetime 1000" }))?.best ?? null;

  const chess = new Chess(fen);
  for (const uci of moves) chess.move({ from: uci.slice(0, 2), to: uci.slice(2, 4), promotion: uci[4] });
  const answer = await ask({ fen, moves, many: chess.moves().length, go: "go depth 7 movetime 1200" });
  if (!answer) return null;
  const likely = chances(chess, answer.lines, moves.at(-1), care);
  let left = random();
  const picked = likely.findIndex((chance) => (left -= chance) < 0);
  return answer.lines[Math.max(0, picked)].line[0];
}
