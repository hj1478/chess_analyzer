// Stockfish in the visitor's browser: judges positions that were not analysed beforehand, and moves for the bot.
// It is loaded on first use.

const FILE = "./engine/stockfish-19-lite-single.js";
const LOOK = "go depth 18 movetime 1500";  // whichever comes first; a computer needs about half a second

let worker = null;  // a promise of the running engine
let current = null, waiting = null;  // the engine does one job at a time
const known = new Map();

function start() {
  return worker ??= new Promise((resolve, reject) => {
    const engine = new Worker(new URL(FILE, document.baseURI));
    engine.onerror = (event) => { event.preventDefault?.(); reject(new Error(event.message || "The engine did not start")); };
    engine.onmessage = ({ data }) => {
      if (data === "uciok") engine.postMessage("isready");
      if (data === "readyok") { engine.onmessage = ({ data: line }) => hear(engine, line); resolve(engine); }
    };
    engine.postMessage("uci");
  }).catch((error) => { worker = null; throw error; });
}

function hear(engine, line) {
  if (!current) return;
  const info = line.match(/^info depth (\d+) .*?multipv (\d+) score (cp|mate) (-?\d+)(?! (?:upper|lower)bound).*? pv (.+)/);
  if (info) {
    const [, depth, rank, kind, value, pv] = info;
    current.lines[rank - 1] = { depth: +depth, cp: kind === "cp" ? +value : null, mate: kind === "mate" ? +value : null, line: pv.trim().split(" ") };
    if (!current.dropped) current.onUpdate?.(current.lines[0]);
  }
  if (line.startsWith("bestmove")) {
    const { lines, dropped, resolve } = current;
    current = null;
    resolve(dropped ? null : { lines: lines.filter(Boolean), best: line.split(" ")[1] });
    if (waiting) { const job = waiting; waiting = null; run(engine, job); }
  }
}

function run(engine, job) {
  current = job;
  engine.postMessage(`setoption name MultiPV value ${job.many}`);
  engine.postMessage(`setoption name UCI_LimitStrength value ${!!job.elo}`);
  if (job.elo) engine.postMessage(`setoption name UCI_Elo value ${job.elo}`);
  engine.postMessage(`position fen ${job.fen}${job.moves.length ? ` moves ${job.moves.join(" ")}` : ""}`);
  engine.postMessage(job.go);
}

/** Forget what the engine is looking at; that question gives null. */
export function stop() {
  asked++;
  waiting?.resolve(null);
  waiting = null;
  if (current && !current.dropped) {
    current.dropped = true;
    worker.then((engine) => engine.postMessage("stop"));
  }
}

let asked = 0;
/**
 * Ask about a position: {lines: [{depth, cp, mate, line}, ...] best first and for the side to move, best}.
 * A newer question replaces this one, which then gives null.
 */
export async function ask({ fen, moves = [], go = LOOK, many = 1, elo = 0, onUpdate }) {
  stop();
  const mine = asked;
  const engine = await start();
  if (mine !== asked) return null;
  return new Promise((resolve) => {
    const job = { fen, moves, go, many, elo, onUpdate, resolve, lines: [] };
    if (current) waiting = job; else run(engine, job);
  });
}

/** What the engine thinks of a position: {depth, cp, mate, line}. `onUpdate` hears of it as it looks deeper. */
export async function evaluate(fen, onUpdate) {
  if (known.has(fen)) { stop(); return known.get(fen); }
  const found = (await ask({ fen, onUpdate }))?.lines[0] ?? null;
  if (found) known.set(fen, found);
  return found;
}
