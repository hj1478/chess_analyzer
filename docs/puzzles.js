// The puzzles page. A puzzle stays on the board until you ask for another one; from any point in it you can
// play the game on against the bot.
import { Chess } from "chess";
import { evaluate, stop as stopEngine } from "engine";
import { LEVELS, chooseMove } from "bot";
import { $, site, load, make, whole, parse, PIECES, showBoard, setBar, winBar, evalWords, fromMySide, sansOf, variation, isOver, recall, remember } from "common";

const settings = { source: "mine", motif: "", level: "easy", theme: "", fresh: true, strength: 2, judge: false, ...recall("puzzle-settings", {}) };
const score = { solved: {}, streak: 0, best: 0, tried: 0, clean: 0, ...recall("puzzle-score", {}) };
let context;  // {last(): how many recent games count, openGame(game, ply)}

let puzzle = null;
let history = [];  // moves (UCI) made on the board since the puzzle's position
let expected = [];  // what is left of the solution
let status = "";  // "solving", "checking", "wrong", "solved", "shown"
let clean = true;  // no wrong move and no help so far
let hint = false;
let said = "";  // the message, as HTML
let bot = null;  // while playing on: {from: history when it began, thinking, failed}
let run = 0;  // goes up when what is on the board changes, so late answers are dropped
let resume = null;  // what to ask the engine again: another page needed it before it had answered
let picking = 0;

const position = () => {
  const chess = new Chess(puzzle.fen);
  for (const uci of history) chess.move(parse(uci));
  return chess;
};
const myTurn = (chess) => chess.turn() === puzzle.color;
const wait = (ms) => new Promise((done) => setTimeout(done, ms));
const bold = (text) => `<b>${text}</b>`;

// -------------------------------------------------- choosing puzzles

async function pool() {
  if (settings.source === "mine") {
    const { puzzles } = await load("puzzles/mine.json");
    return puzzles.filter((p) => p.game < context.last() && (!settings.motif || p.motif === settings.motif))
      .map((p) => ({ ...p, id: `${site.games[p.game].key}-${p.ply}`, mine: true }));
  }
  const all = await load(`puzzles/${settings.level}.json`);
  return settings.theme === "" ? all : all.filter((p) => p.themes.includes(+settings.theme));
}

async function count() {
  const all = await pool(), solved = all.filter((p) => score.solved[p.id]).length;
  $("p-count").textContent = `${all.length.toLocaleString("en")} puzzles${solved ? `, ${solved.toLocaleString("en")} solved` : ""}.`;
  return all;
}

async function next() {
  const mine = ++picking;
  try {
    const all = await count();
    if (mine !== picking) return;
    const others = all.filter((p) => p.id !== puzzle?.id), unsolved = others.filter((p) => !score.solved[p.id]);
    const from = settings.fresh ? unsolved : others;
    if (!from.length) {
      $("p-count").textContent += settings.fresh && others.length ? " You have solved them all: untick the box to see them again." : " Choose something else, or include more games.";
      $("p-more").open = true;  // where it says so, and where to change it
      if (!puzzle) $("p-message").textContent = "No puzzle matches these settings.";
      return;
    }
    const p = from[Math.floor(Math.random() * from.length)];
    puzzle = { ...p, color: p.fen.split(" ")[1] };
    begin();
  } catch (error) {
    console.error(error);
    $("p-message").textContent = "The puzzles could not be loaded. Check your connection and try again.";
  }
}

function begin() {
  run++;
  resume = null;
  stopEngine();
  history = []; expected = [...puzzle.line]; status = "solving"; clean = true; hint = false; bot = null;
  said = puzzle.mine
    ? puzzle.mate ? "You had a forced checkmate here and missed it. Can you find it?" : "You blundered here in your game. Find a better move."
    : "Find the best move.";
  render();
}

function change(name, value) {
  settings[name] = value;
  remember("puzzle-settings", settings);
}

// ---------------------------------------------------------- solving

function spoil() {  // a wrong move or help: this one no longer counts as first try
  if (clean && status !== "solved") {
    if (!score.solved[puzzle.id]) { score.tried++; score.streak = 0; }
    clean = false;
    remember("puzzle-score", score);
  }
}

function solve(words) {
  if (!score.solved[puzzle.id]) {
    if (clean) { score.tried++; score.clean++; score.streak++; score.best = Math.max(score.best, score.streak); }
    score.solved[puzzle.id] = clean ? 2 : 1;
    remember("puzzle-score", score);
  }
  status = "solved";
  said = `<p>${words}</p>${about()}`;
  render();
  count().catch(() => {});
}

function about() {  // told only once it cannot give the answer away
  if (!puzzle.mine) {
    const themes = puzzle.themes.map((i) => site.puzzles.themes[i]).join(", ");
    return `${puzzle.why ? `<p>${puzzle.why}</p>` : ""}<p>Puzzle rating ${puzzle.rating}${themes ? ` · ${themes}` : ""}.</p>`;
  }
  const [before, after] = puzzle.win.map(whole);
  return `<p>In the game you played ${bold(puzzle.played)}`
    + (before > after ? `, and your chance of winning went from ${before}% to ${after}%` : "") + `.${puzzle.why ? ` ${puzzle.why}` : ""}</p>`;
}

async function tryMove(uci) {
  const mine = ++run, before = position(), san = before.move(parse(uci)).san;
  history.push(uci); hint = false;
  if (before.isCheckmate()) return solve(`${bold(san)} is checkmate. Well done.`);
  if (uci === expected[0]) {
    expected.shift();
    if (!expected.length) return solve(`Yes, ${bold(san)} is the best move.`);
    said = `${bold(san)} is right. Keep going...`;
    status = "checking";
    render();
    await wait(450);
    if (mine !== run) return;
    const reply = sansOf(before.fen(), [expected[0]])[0];
    history.push(expected.shift());
    status = "solving";
    said = `${bold(san)} is right. They replied ${bold(reply)}. What now?`;
    return render();
  }
  // Not the expected move. In a puzzle made from my games another move can be as good, so ask the engine.
  status = puzzle.mine ? "checking" : "wrong";
  if (!puzzle.mine) spoil();
  said = puzzle.mine ? `Checking ${bold(san)}...` : `${bold(san)} is not the best move.`;
  render();
  let found = null;
  if (!isOver(before)) {
    try {
      found = await evaluate(before.fen());
      if (mine === run && !found) resume = () => { history.pop(); tryMove(uci); };
      if (mine !== run || !found) return;
    } catch (error) { console.error(error); if (mine !== run) return; }
  }
  if (found) {
    const { win, mate } = fromMySide(found, false), best = puzzle.mine ? puzzle.win[0] : null;
    if (puzzle.mine && (puzzle.mate ? mate > 0 : best - win < site.close))
      return solve(puzzle.mate ? `${bold(san)} also forces checkmate.` : `${bold(san)} works too: it is about as good as the engine's ${bold(puzzle.best)}.`);
    const reply = sansOf(before.fen(), found.line.slice(0, 5));
    said = puzzle.mate && win > 90 ? `<p>${bold(san)} keeps you winning, but you can force checkmate here.</p>` : `<p>${bold(san)} is not the best move. Your chance of winning would be about ${bold(`${whole(win)}%`)}${best === null ? "" : `, against ${whole(best)}% with the best move`}.</p>`
      + `<p>Their best reply is ${bold(reply[0])}. It could go on like this:</p><div class="line">${variation(before.fen(), reply)}</div>`;
  } else said = `${bold(san)} ${before.isDraw() ? "ends the game in a draw" : "is not the best move"}.`;
  spoil();
  status = "wrong";
  render();
}

function tryAgain() {
  run++;
  stopEngine();
  history.pop();
  status = "solving";
  said = "Try another move.";
  render();
}

function giveHint() {
  spoil();
  hint = true;
  const piece = position().get(expected[0].slice(0, 2));
  said = `Look at your ${PIECES[piece.type]} on ${expected[0].slice(0, 2)}.`;
  render();
}

function giveAnswer() {
  run++;
  stopEngine();
  if (status === "wrong") history.pop();
  spoil();
  status = "shown";
  const fen = position().fen();
  said = `<p>The answer is ${bold(sansOf(fen, expected)[0])} (blue arrow).</p>`
    + (expected.length > 1 ? `<div class="line">${variation(fen, sansOf(fen, expected))}</div>` : "") + about();
  render();
}

// ------------------------------------------------------- playing on

function playOn() {
  stopEngine();
  run++;
  hint = false;
  bot = { from: [...history], thinking: false, failed: false };
  turnOver();
}

/** After every move while playing on: the bot's move if it is its turn, else my position is judged if I want that. */
async function turnOver() {
  const mine = ++run, chess = position();
  bot.thinking = !myTurn(chess) && !ended(chess);
  bot.failed = false;
  render();
  if (ended(chess)) return judge();
  if (!bot.thinking) return judge();
  try {
    const [uci] = await Promise.all([chooseMove(puzzle.fen, history, settings.strength), wait(500)]);
    if (mine === run && !uci) resume = turnOver;
    if (mine !== run || !uci) return;
    history.push(uci);
    turnOver();
  } catch (error) {
    console.error(error);
    if (mine === run) { bot.thinking = false; bot.failed = true; render(); }
  }
}

function ended(chess) {
  if (chess.isCheckmate()) return myTurn(chess) ? "Checkmate. The bot won." : "Checkmate. You won!";
  if (chess.isStalemate()) return "Stalemate: a draw.";
  if (chess.isInsufficientMaterial()) return "A draw: neither side has enough left to give checkmate.";
  if (chess.isThreefoldRepetition()) return "A draw: the same position came up three times.";
  if (chess.isDrawByFiftyMoves()) return "A draw: fifty moves without a capture or a pawn move.";
  return "";
}

async function judge() {
  const chess = position(), mine = run;
  if (!settings.judge || !bot || isOver(chess)) return;
  const show = (found) => {
    if (mine !== run) return;
    const { win, label } = fromMySide(found, myTurn(chess));
    setBar($("p-board"), winBar(win, puzzle.color === "w"));
    $("p-eval").innerHTML = evalWords(label, win);
  };
  try {
    const found = await evaluate(chess.fen(), show);
    if (found) show(found);
  } catch (error) { console.error(error); }
}

function takeBack() {
  stopEngine();
  do history.pop(); while (history.length > bot.from.length && !myTurn(position()));
  turnOver();
}

/** Plays the bot from any position, such as one in an opening. */
export function playFrom({ fen, color, title }) {
  stopEngine();
  puzzle = { id: "", fen, color, title, line: [], back: location.hash };
  history = []; expected = []; status = "free"; said = ""; resume = null;
  bot = { from: [], thinking: false, failed: false };
  resume = turnOver;  // once the page is showing
  location.hash = "#/puzzles";
}

function leaveBot() {
  run++;
  stopEngine();
  if (puzzle.back) { const { back } = puzzle; puzzle = bot = null; location.hash = back; return; }
  history = bot.from;
  bot = null;
  render();
}

// --------------------------------------------------------- the page

const size = () => Math.max(280, Math.min($("p-board").clientWidth - (bot && settings.judge ? 28 : 0), Math.max(560, innerHeight - 190), 860));

function render() {
  if (!puzzle) return;
  const chess = position(), white = puzzle.color === "w", over = bot && ended(chess), side = white ? "White" : "Black";
  const last = history.at(-1) ?? puzzle.prev, answer = status === "shown" && !bot;
  showBoard($("p-board"), chess, {
    label: "puzzle board", size: size(), white,
    last: last ? [last.slice(0, 2), last.slice(2, 4)] : [],
    marks: hint ? [expected[0].slice(0, 2)] : [],
    arrow: answer ? expected[0] : null,
    bar: bot && settings.judge ? { title: "Not judged yet", parts: [[1, "#d9d9d9"]] } : null,
    playable: bot ? !over && !bot.thinking && !bot.failed : status === "solving",
    onMove: (uci) => {
      if (!bot) return tryMove(uci);
      stopEngine();
      history.push(uci);
      turnOver();
    },
  });
  $("p-eval").textContent = "";

  const game = puzzle.mine ? site.games[puzzle.game] : null;
  $("p-title").textContent = game ? `Your game against ${game.opponent}, ${game.date}` : puzzle.title ?? "General puzzle";
  $("p-side").textContent = `You are ${side}`;
  $("p-side").dataset.side = side;
  $("p-message").className = `note ${bot ? "plain" : { solved: "good", wrong: "bad" }[status] ?? "plain"}`;
  $("p-message").innerHTML = !bot ? said
    : bot.failed ? "The bot could not be loaded. Check your connection."
    : over ? bold(over) : bot.thinking ? "The bot is thinking..." : `Your move. You are playing the bot as ${side}.`;

  const buttons = bot ? [
    ["Take back", takeBack, history.length > bot.from.length + (myTurn(new Chess(replayed(bot.from))) ? 0 : 1)],
    ["Start again from here", () => { stopEngine(); history = [...bot.from]; turnOver(); }, history.length > bot.from.length],
    [bot.failed ? "Try again" : null, turnOver, true],
    [puzzle.back ? "Back to the opening" : "Back to the puzzle", leaveBot, true],
  ] : [
    [status === "wrong" ? "Try again" : null, tryAgain, true, "primary"],
    [["solving", "checking"].includes(status) ? "Hint" : null, giveHint, status === "solving" && !hint],
    [["solving", "checking", "wrong"].includes(status) ? "Show the answer" : null, giveAnswer, status !== "checking"],
    [["solved", "shown"].includes(status) ? "Do it again" : null, begin, true],
  ];
  $("p-buttons").replaceChildren(...buttons.filter(([text]) => text).map(([text, onclick, enabled, look = ""]) =>
    make("button", { type: "button", className: `button ${look}`, textContent: text, disabled: !enabled, onclick: () => onclick() })));
  $("p-next").classList.toggle("primary", !bot && ["solved", "shown"].includes(status));

  $("p-play").hidden = !!bot;
  $("p-play").disabled = status === "checking" || isOver(chess);
  $("p-judge-row").hidden = !bot;
  $("p-moves").hidden = !history.length;
  $("p-moves").textContent = history.length ? variation(puzzle.fen, sansOf(puzzle.fen, history)) : "";
  $("p-open").hidden = !game;

  const solved = Object.keys(score.solved).length;
  $("p-solved").textContent = solved.toLocaleString("en");
  $("p-clean").textContent = score.tried ? `${whole(100 * score.clean / score.tried)}%` : "-";
  $("p-streak").textContent = score.streak;
}

const replayed = (moves) => {
  const chess = new Chess(puzzle.fen);
  for (const uci of moves) chess.move(parse(uci));
  return chess.fen();
};

function showSettings() {
  for (const button of $("p-source").children) button.setAttribute("aria-pressed", button.value === settings.source);
  for (const button of $("p-level").children) button.setAttribute("aria-pressed", button.value === settings.level);
  $("p-mine").hidden = settings.source !== "mine";
  $("p-general").hidden = settings.source === "mine";
  $("p-motif").value = settings.motif;
  $("p-theme").value = settings.theme;
  $("p-fresh").checked = settings.fresh;
  $("p-judge").checked = settings.judge;
  $("p-strength").value = settings.strength + 1;
  $("p-strength").setAttribute("aria-valuetext", LEVELS[settings.strength].name);
  $("p-strength-name").textContent = LEVELS[settings.strength].name;
  $("p-strength-note").textContent = LEVELS[settings.strength].note;
}

let ready = false;
/** Called each time the page is opened, and when the number of games changes. */
export function openPuzzles(given) {
  context = given;
  if (ready) {
    const again = resume;
    resume = null;
    if (!puzzle) next(); else if (again) again(); else { render(); if (bot && !bot.thinking) judge(); }
    count().catch(() => {});
    return;
  }
  ready = true;
  $("p-motif").append(...Object.entries(site.puzzles.motifs).map(([value, textContent]) => make("option", { value, textContent })));
  $("p-theme").append(...site.puzzles.themes.map((textContent, value) => make("option", { value, textContent })));
  if (!(settings.motif in site.puzzles.motifs)) settings.motif = "";
  if (!LEVELS[settings.strength]) settings.strength = 2;
  const pick = (name) => (event) => {
    const button = event.target.closest("button");
    if (button && button.value !== settings[name]) { change(name, button.value); showSettings(); next(); }
  };
  $("p-source").onclick = pick("source");
  $("p-level").onclick = pick("level");
  $("p-motif").onchange = () => { change("motif", $("p-motif").value); next(); };
  $("p-theme").onchange = () => { change("theme", $("p-theme").value); next(); };
  $("p-fresh").onchange = () => { change("fresh", $("p-fresh").checked); count().catch(() => {}); };
  $("p-strength").oninput = () => { change("strength", $("p-strength").value - 1); showSettings(); };
  $("p-judge").onchange = () => { change("judge", $("p-judge").checked); render(); if (bot && !bot.thinking) judge(); };
  $("p-next").onclick = next;
  $("p-play").onclick = playOn;
  $("p-open").onclick = () => context.openGame(site.games[puzzle.game], puzzle.ply - 1);
  let resizing;
  addEventListener("resize", () => { clearTimeout(resizing); resizing = setTimeout(() => {
    const board = $("p-board").querySelector(".board");
    if ($("p-board").clientWidth) board.style.maxWidth = `${size()}px`;
  }, 100); });
  showSettings();
  if (!puzzle) return next();
  resume = null;
  turnOver();  // came here from an opening, to play on
}
