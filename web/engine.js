// Stockfish in the visitor's browser, for moves that were not analysed beforehand. Loaded on first use.

const FILE = "./engine/stockfish-19-lite-single.js";
const LIMIT = "go depth 18 movetime 1500";  // whichever comes first; a computer needs about half a second

let worker = null;  // a promise of the running engine
let current = null, waiting = null;  // the engine does one position at a time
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
  const info = line.match(/^info depth (\d+) .*?score (cp|mate) (-?\d+)(?! (?:upper|lower)bound).*? pv (.+)/);
  if (info) {
    const [, depth, kind, value, pv] = info;
    current.found = { depth: +depth, cp: kind === "cp" ? +value : null, mate: kind === "mate" ? +value : null, line: pv.trim().split(" ") };
    if (!current.dropped) current.onUpdate?.(current.found);
  }
  if (line.startsWith("bestmove")) {
    const { fen, found, dropped, resolve } = current;
    current = null;
    if (found && !dropped) known.set(fen, found);
    resolve(dropped ? null : found ?? null);
    if (waiting) { const job = waiting; waiting = null; run(engine, job); }
  }
}

function run(engine, job) {
  current = job;
  engine.postMessage(`position fen ${job.fen}`);
  engine.postMessage(LIMIT);
}

/** Forget the position being looked at; its promise gives null. */
export function stop() {
  waiting?.resolve(null);
  waiting = null;
  if (current && !current.dropped) {
    current.dropped = true;
    worker.then((engine) => engine.postMessage("stop"));
  }
}

let asked = 0;
/**
 * What the engine thinks of a position, for the side to move: {depth, cp, mate, line}.
 * `onUpdate` hears of it as it looks deeper. A newer question replaces this one, which then gives null.
 */
export async function evaluate(fen, onUpdate) {
  stop();
  const mine = ++asked;
  if (known.has(fen)) return known.get(fen);
  const engine = await start();
  if (mine !== asked) return null;
  return new Promise((resolve) => {
    const job = { fen, onUpdate, resolve };
    if (current) waiting = job; else run(engine, job);
  });
}
