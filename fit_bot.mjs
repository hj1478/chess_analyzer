// The half of fit_bot.py that needs the site's own code: reads positions from the first file and writes, for each,
// what web/human.js sees in every legal move, using the engine the site uses.  node fit_bot.mjs in.json out.jsonl
import { spawn } from "node:child_process";
import fs from "node:fs";
import { Chess } from "./web/chess.js";
import { look } from "./web/human.js";

const engine = spawn(process.execPath, ["stockfish-19-lite-single.js"], { cwd: new URL("./web/engine", import.meta.url) });
let rest = "", hear = null;
engine.stdout.on("data", (data) => {
  const lines = (rest + data).split("\n");
  rest = lines.pop();
  for (const line of lines) hear?.(line.trim());
});
const ask = (commands, last) => new Promise((resolve) => {
  const said = [];
  hear = (line) => { said.push(line); if (line.startsWith(last)) { hear = null; resolve(said); } };
  engine.stdin.write(`${commands.join("\n")}\n`);
});

await ask(["uci"], "uciok");
const out = [];
for (const { fen, uci, last, game } of JSON.parse(fs.readFileSync(process.argv[2], "utf8"))) {
  const chess = new Chess(fen), many = chess.moves().length, lines = [];
  if (many < 2) continue;
  for (const line of await ask([`setoption name MultiPV value ${many}`, `position fen ${fen}`, "go depth 7 movetime 1200"], "bestmove")) {
    const info = line.match(/^info depth \d+ .*?multipv (\d+) score (cp|mate) (-?\d+)(?! (?:upper|lower)bound).*? pv (.+)/);
    if (info) lines[info[1] - 1] = { cp: info[2] === "cp" ? +info[3] : null, mate: info[2] === "mate" ? +info[3] : null, line: info[4].split(" ") };
  }
  const found = lines.filter(Boolean), played = found.findIndex(({ line }) => line[0] === uci);
  if (played < 0) continue;
  const points = found.map(({ cp, mate }) => (mate === null ? Math.max(-1500, Math.min(1500, cp)) : mate > 0 ? 1500 : -1500));
  out.push(JSON.stringify({ game, played, points, seen: look(chess, found, last) }));
}
fs.writeFileSync(process.argv[3], `${out.join("\n")}\n`);
engine.kill();
