// The site's behaviour. Statistics, texts and charts were all worked out by build_site.py; this shows them,
// and runs the parts you can play with: the board, the practice positions, the filters.
import drawBoard from "board";
import { Chess } from "chess";
import { evaluate, stop as stopEngine } from "engine";

const site = JSON.parse(document.getElementById("data").textContent);
const $ = (id) => document.getElementById(id);
const total = site.games.length;

const make = (tag, props = {}, ...children) => {
  const el = Object.assign(document.createElement(tag), props);
  el.append(...children);
  return el;
};

// Rounds like Python does, so numbers here match those worked out there: 12.5 -> 12, 13.5 -> 14.
const whole = (x) => (Math.abs(x % 1) === 0.5 ? 2 * Math.round(x / 2) : Math.round(x));

const files = {};
const load = (path) => files[path] ??= fetch(`${path}?v=${site.version}`)
  .then((answer) => { if (!answer.ok) throw new Error(`${path}: ${answer.status}`); return answer.json(); })
  .catch((error) => { delete files[path]; throw error; });  // so the next try asks again

const failed = () => make("p", { className: "failed", textContent: "This part could not be loaded. Check your connection and reload the page." });

// ------------------------------------------------------------ board

const SIZE = 45, MARGIN = 15;
const parse = (uci) => ({ from: uci.slice(0, 2), to: uci.slice(2, 4), promotion: uci[4] });
const PIECES = { p: "pawn", n: "knight", b: "bishop", r: "rook", q: "queen", k: "king" };

const corner = (square, white) => {  // of a square, in the drawing's units
  const file = square.charCodeAt(0) - 97, rank = square[1] - 1;
  return [MARGIN + SIZE * (white ? file : 7 - file), MARGIN + SIZE * (white ? 7 - rank : rank)];
};

function arrowSvg(uci, white) {
  const middle = (square) => corner(square, white).map((v) => v + SIZE / 2);
  const [ax, ay] = middle(uci.slice(0, 2)), [bx, by] = middle(uci.slice(2, 4));
  const length = Math.hypot(bx - ax, by - ay), dx = (bx - ax) / length, dy = (by - ay) / length, head = 0.75 * SIZE;
  const tip = [bx - dx * 4.5, by - dy * 4.5], neck = [tip[0] - dx * head, tip[1] - dy * head];
  const side = (s) => `${neck[0] - s * dy * head / 2},${neck[1] + s * dx * head / 2}`;
  return `<g fill="${site.colors.accent}" stroke="none" opacity=".82" class="arrow"><line x1="${ax}" y1="${ay}" x2="${neck[0]}" y2="${neck[1]}"`
    + ` stroke="${site.colors.accent}" stroke-width="9"/><polygon points="${tip.join(",")} ${side(1)} ${side(-1)}"/></g>`;
}

/** Adds an arrow to a board already on the page, without disturbing a piece that is being moved. */
function addArrow(holder, uci, white) {
  const svg = holder.querySelector("svg"), drawn = new DOMParser().parseFromString(
    `<svg xmlns="http://www.w3.org/2000/svg">${arrowSvg(uci, white)}</svg>`, "image/svg+xml").documentElement.firstChild;
  svg.insertBefore(document.importNode(drawn, true), svg.querySelector(".hit").parentNode.previousSibling);  // under the hints
}

/** The same drawing python-chess makes: an empty board plus pieces, marked squares and an arrow. */
function boardSvg(chess, { white, last = [], marks = [], arrow = null }) {
  const at = (square) => corner(square, white);
  let svg = site.board.empty[white ? "white" : "black"];
  for (const square of last)
    svg = svg.replace(new RegExp(`(class="square (light|dark) ${square}"[^>]*fill=")[^"]*`),
      (_, before, shade) => before + site.board.last[shade === "light" ? 0 : 1]);
  let extra = "";
  for (const square of marks) {
    const [x, y] = at(square);
    extra += `<rect x="${x}" y="${y}" width="${SIZE}" height="${SIZE}" fill="#f18a59" fill-opacity=".6"/>`;
  }
  for (const piece of chess.board().flat()) {
    if (!piece) continue;
    const [x, y] = at(piece.square);
    extra += `<use href="#${piece.color === "w" ? "white" : "black"}-${PIECES[piece.type]}" transform="translate(${x}, ${y})"/>`;
  }
  if (arrow) extra += arrowSvg(arrow, white);
  return svg.replace("</svg>", extra + "</svg>");
}

function setBar(holder, { title, parts }) {
  const bar = holder.querySelector(".bar");
  bar.title = title;
  bar.replaceChildren(...parts.map(([share, color]) => { const el = make("div"); el.style.cssText = `flex:${share} 1 0;background:${color}`; return el; }));
}

let draws = 0;
function showBoard(holder, chess, { label, size, bar = null, playable = true, onMove, ...look }) {
  const legal = playable ? chess.moves({ verbose: true }).map((m) => m.from + m.to + (m.promotion ?? "")) : [];
  drawBoard({
    data: { svg: boardSvg(chess, look), legal, size, label, bar, turn: ++draws },
    parentElement: holder,
    setTriggerValue: (_, uci) => onMove(uci),
  });
}

/** The engine's score (for the side to move) as my chance of winning and a label. As win_prob in analyze.py, eval_label in app.py. */
function fromMySide({ cp, mate }, myMove) {
  const sign = myMove ? 1 : -1;
  if (mate !== null) return { win: sign * mate > 0 ? 100 : 0, label: `${sign * mate > 0 ? "+" : "-"}M${Math.abs(mate)}`, mate: sign * mate };
  const mine = sign * cp;
  return { win: 100 / (1 + Math.exp(-0.00368208 * mine)), label: `${mine < 0 ? "-" : "+"}${(Math.abs(mine) / 100).toFixed(1)}`, mate: null };
}

const winBar = (win, white) => {
  const { mine: light, theirs: dark } = site.colors;
  return { title: `Your chance of winning ${whole(win)}%`, parts: [[100 - win, white ? dark : light], [win, white ? light : dark]] };
};

const evalWords = (label, win) => `Engine evaluation <b>${label}</b> from your side · your chance of winning <b>${whole(win)}%</b>`;

// ----------------------------------------------------------- charts

let vega = null;
const script = (path) => new Promise((resolve, reject) =>
  document.head.append(make("script", { src: `https://cdn.jsdelivr.net/npm/${path}`, async: false, onload: resolve, onerror: reject })));
const loadVega = () => vega ??= Promise.all([
  script("vega@6.4.5/build/vega.min.js"), script("vega-lite@6.4.1/build/vega-lite.min.js"), script("vega-embed@7.5.0/build/vega-embed.min.js"),
]).then(() => window.vegaEmbed).catch((error) => { vega = null; throw error; });

/** Undoes packed() in page.py: columns back to rows. */
function unpack(spec) {
  const datasets = Object.fromEntries(Object.entries(spec.datasets ?? {}).map(([name, { n, columns }]) => [name,
    Array.from({ length: n }, (_, i) => Object.fromEntries(Object.entries(columns).map(([key, v]) => [key, Array.isArray(v) ? v[i] : v])))]));
  return { ...structuredClone({ ...spec, datasets: {} }), datasets };
}

async function drawChart(holder, spec) {
  try {
    const embed = await loadVega();
    if (!holder.isConnected) return null;
    const font = getComputedStyle(document.body).fontFamily;
    return (await embed(holder, spec, { actions: false, renderer: "svg", config: { font } })).view;
  } catch (error) {
    console.error(error);
    holder.replaceChildren(failed());
    return null;
  }
}

// ------------------------------------------------------ game review

let game = null;  // the file of the game being shown
let ply = 0, tried = [];
let winView = null, winFor = null;

function prepare(file) {  // the position after every move
  const chess = new Chess(file.start);
  file.fens = [chess.fen()];
  for (const move of file.moves) { chess.move(parse(move.uci)); file.fens.push(chess.fen()); }
}

function openGame(file) {
  if (!file.fens) prepare(file);
  game = file; ply = 0; tried = [];
  $("head").innerHTML = file.head;
  $("costly").innerHTML = file.costly;
  $("moves").innerHTML = file.list;
  $("moves").querySelectorAll(".m[title]").forEach((el, i) => { el.dataset.ply = i + 1; });
  $("slider").max = file.moves.length;
  $("slider").hidden = !file.moves.length;
  $("link").replaceChildren(...(file.url ? [make("a", { className: "button", href: file.url, target: "_blank", rel: "noopener", textContent: "Open this game on chess.com" })] : []));
  $("foot").textContent = file.foot;
  showGame();
  drawWinChart();
}

function goTo(to) {
  ply = Math.max(0, Math.min(game.moves.length, to));
  tried = [];
  showGame();
}

const variation = (fen, sans) => {
  let [, turn, , , , number] = fen.split(" ");
  return sans.map((san, i) => {
    const before = turn === "w" ? `${number}. ` : i ? "" : `${number}... `;
    if (turn === "b") number++;
    turn = turn === "w" ? "b" : "w";
    return before + san;
  }).join(" ");
};

const sansOf = (fen, line) => {
  const chess = new Chess(fen);
  return line.map((uci) => chess.move(parse(uci)).san);
};

function showGame() {
  const here = game.positions[ply], count = game.moves.length, mine = game.color === "white";
  const chess = new Chess(game.fens[ply]);
  const sans = tried.map((uci) => chess.move(parse(uci)).san);
  const onLine = tried.every((uci, i) => uci === here.line[i]);  // also true before anything is tried
  const lastUci = tried.at(-1) ?? game.moves[ply - 1]?.uci;
  showBoard($("board"), chess, {
    label: "chess board", size: 530, white: mine,
    last: lastUci ? [lastUci.slice(0, 2), lastUci.slice(2, 4)] : [],
    arrow: onLine ? here.line[tried.length] : null,
    bar: onLine
      ? winBar(here.win, mine)
      : { title: "No evaluation for this position", parts: [[1, "#d9d9d9"]] },
    onMove: (uci) => {
      if (!tried.length && uci === game.moves[ply]?.uci) return goTo(ply + 1);
      tried.push(uci);
      showGame();
    },
  });
  $("eval").innerHTML = onLine ? evalWords(here.eval, here.win) : "";

  $("trying").hidden = !tried.length;
  if (tried.length) {
    const words = site.words.try, report = make("div");
    let text = words.unknown;
    if (chess.isCheckmate()) text = words.mate;
    else if (chess.isStalemate() || chess.isInsufficientMaterial()) text = words.draw;
    else if (onLine) text = tried.length < here.line.length ? words.line : words.line_end;
    else if (here.line.length) text = words.off.replace("{best}", new Chess(game.fens[ply]).move(parse(here.line[0])).san);
    report.innerHTML = text;
    if (!chess.isCheckmate() && !chess.isStalemate() && !chess.isInsufficientMaterial() && !(onLine && tried.length < here.line.length))
      judgeLine(chess, report, text);
    else stopEngine();
    $("trying").replaceChildren(
      make("p", {}, make("b", { textContent: "You are trying: " }), variation(game.fens[ply], sans)),
      report,
      make("div", { className: "buttons" },
        make("button", { type: "button", className: "button", textContent: "Take back", onclick: () => { tried.pop(); showGame(); } }),
        make("button", { type: "button", className: "button primary", textContent: "Back to the game", onclick: () => goTo(ply) })),
    );
  } else stopEngine();

  const said = (i, verb) => `<p>${game.moves[i].said.replace("{verb}", verb)}</p>`;
  const over = ply === count && !tried.length && (chess.isCheckmate() || chess.isStalemate() || chess.isInsufficientMaterial());
  $("position").innerHTML = (ply ? said(ply - 1, "played") : "<p><b>Start position</b></p>")
    + (ply < count ? said(ply, "then played") : over ? "<p>Game over.</p>" : "")
    + (here.line.length ? `<div class="ca-muted">Engine's best line from here (its first move is the blue arrow)</div><div class="line">${here.words}</div>` : "");

  for (const el of $("moves").querySelectorAll("[data-ply]")) el.classList.toggle("now", +el.dataset.ply === ply);
  $("slider").value = ply;
  $("slider").setAttribute("aria-valuetext", ply ? game.moves[ply - 1].label : "start");
  const errors = game.moves.flatMap((move, i) => (move.serious ? [i] : []));  // i is also the position before the error
  const jumps = { first: ply ? 0 : null, prev: ply ? ply - 1 : null, next: ply < count ? ply + 1 : null, last: ply < count ? count : null,
    "prev-error": errors.findLast((p) => p < ply) ?? null, "next-error": errors.find((p) => p > ply) ?? null };
  for (const [id, to] of Object.entries(jumps)) {
    $(id).disabled = to === null;
    $(id).onclick = () => goTo(to);
  }
  if (winView && winFor === game) winView.data("now", [{ x: ply / 2 }]).runAsync();
}

/** Has the engine look at a line I am trying, and shows what it finds in `report`, the bar and an arrow. */
async function judgeLine(chess, report, fallback) {
  const fen = chess.fen(), white = game.color === "white", before = game.positions[ply], myMove = (chess.turn() === "w") === white;
  const start = before.line.length && tried[0] !== before.line[0] ? new Chess(game.fens[ply]).move(parse(before.line[0])).san : null;
  const show = (found, done) => {
    const { win, label } = fromMySide(found, myMove), reply = sansOf(fen, found.line);
    setBar($("board"), winBar(win, white));
    $("eval").innerHTML = evalWords(label, win);
    report.innerHTML = `<p>Your chance of winning is now about <b>${whole(win)}%</b>. Before the moves you tried it was <b>${whole(before.win)}%</b>.</p>`
      + `<p>${myMove ? "Your best move now" : "Your opponent's best reply"} is <b>${reply[0]}</b>${done ? " (blue arrow)" : ""}.`
      + (start ? ` At the start, the engine's choice was <b>${start}</b>.` : "") + "</p>"
      + `<div class="line">${variation(fen, reply.slice(0, 6))}</div>`
      + `<div class="ca-muted">${done ? `Live from Stockfish in your browser, depth ${found.depth}` : "Still looking..."}</div>`;
  };
  report.innerHTML = "<p>The engine is looking at this...</p>";
  try {
    const found = await evaluate(fen, (now) => { if (report.isConnected) show(now, false); });
    if (!found || !report.isConnected) return;
    show(found, true);
    addArrow($("board"), found.line[0], white);
  } catch (error) {
    console.error(error);
    if (report.isConnected) report.innerHTML = fallback;
  }
}

async function drawWinChart() {
  const file = game, holder = $("win-chart");
  winView = null;
  if (!file.moves.length) return holder.replaceChildren();
  const points = [{ x: 0, win: file.first_win, move: "the start", quality: null },
    ...file.moves.map((m, i) => ({ x: (i + 1) / 2, win: m.win, move: m.label, quality: m.error }))];
  const text = JSON.stringify(site.winChart).replaceAll('"GAME"', JSON.stringify([0, Math.max(1, file.moves.length / 2)]));
  const spec = JSON.parse(text);
  Object.assign(spec.datasets, { points, errors: points.filter((p) => p.quality), now: [{ x: ply / 2 }] });
  const view = await drawChart(holder, spec);
  if (game !== file) return;  // another game was opened meanwhile, and draws its own
  winView = view; winFor = file;
  if (view) view.data("now", [{ x: ply / 2 }]).runAsync();
}

/** The one text that depends on both the game and the selection. Same as accuracy part of app.py's game_verdict. */
function verdict(entry, among) {
  const others = among.filter((g) => g !== entry && g.accuracy !== null).map((g) => g.accuracy);
  if (entry.accuracy === null || others.length < 10) return "";
  const beats = 100 * others.filter((a) => a < entry.accuracy).length / others.length;
  const usual = others.reduce((a, b) => a + b) / others.length;
  const word = beats >= 80 ? "One of your best games" : beats >= 60 ? "Better than usual for you" : beats > 40 ? "A typical game for you"
    : beats > 20 ? "Weaker than usual for you" : "One of your weaker games";
  return `<b>${word}.</b> Your accuracy was ${whole(entry.accuracy)}; your average is ${whole(usual)}. `
    + `You played more accurately here than in ${whole(beats)}% of your other games.`;
}

// --------------------------------------------------------- practice

const ORDER = "kqrbnp";
/** Same as legal_choices in lessons.py: every legal move in plain words. */
export function legalChoices(chess) {
  const words = (m) => {
    if (m.isKingsideCastle()) return "Castle kingside";
    if (m.isQueensideCastle()) return "Castle queenside";
    const name = PIECES[m.piece];
    return `${name[0].toUpperCase()}${name.slice(1)} ${m.from} ${m.captured ? "takes" : "to"} ${m.to}`
      + (m.promotion ? `, promoting to a ${PIECES[m.promotion]}` : "");
  };
  return chess.moves({ verbose: true })
    .map((m) => ({ san: m.san, uci: m.from + m.to + (m.promotion ?? ""), words: words(m), piece: m.piece, mate: m.san.endsWith("#") }))
    .sort((a, b) => ORDER.indexOf(a.piece) - ORDER.indexOf(b.piece) || (a.words < b.words ? -1 : 1));
}

function practice(holder, positions) {
  let index = 0;
  const guesses = {}, open = {};
  const board = make("div", { className: "play", innerHTML: '<div class="wrap"><div class="bar"></div><div class="board"></div></div>' });
  const side = make("div");
  board.style.flex = "5 1 0"; side.style.flex = "6 1 0";
  holder.replaceChildren(make("div", { className: "cols" }, board, side));

  /** Has the engine judge a guess that is not its first choice: how much worse is it, and why? */
  const judgeGuess = async (ex, tried, note, more) => {
    const chess = new Chess(ex.fen);
    chess.move(parse(tried.uci));
    if (chess.isDraw()) { note.textContent = `${tried.san} ends the game in a draw. Try another, or show the answer.`; return; }
    const again = tried.uci === ex.played;
    if (!again) note.textContent = `${tried.san} is not the engine's first choice. Checking how good it is...`;
    try {
      const found = await evaluate(chess.fen());
      if (!found || !note.isConnected) return;
      const { win, mate } = fromMySide(found, false), now = whole(again ? ex.after : win), best = whole(ex.before);
      if (!again) {
        const close = ex.before - win < site.close, good = ex.mate ? mate > 0 : close;
        note.className = `note ${good ? "good" : "info"}`;
        note.textContent = ex.mate && mate > 0 ? `${tried.san} also forces checkmate, though the engine found another way.`
          : ex.mate && close ? `${tried.san} keeps you winning (about ${now}%), but you can force checkmate here. Try another, or show the answer.`
          : close ? `${tried.san} is about as good as the engine's choice: your chance of winning would be about ${now}%, against ${best}%.`
          : `${tried.san} is worse: your chance of winning would be about ${now}%, against ${best}% with the best move. Try another, or show the answer.`;
      }
      const sans = [tried.san, ...sansOf(chess.fen(), found.line.slice(0, 5))];
      more.innerHTML = `<div class="ca-muted">After ${tried.san}, your opponent's best reply is <b>${sans[1]}</b>. It could go on like this:</div>`
        + `<div class="line">${variation(ex.fen, sans)}</div>`;
    } catch (error) {
      console.error(error);  // the plain note already says what is known without the engine
      if (note.isConnected && !again) note.textContent = site.words.guess.other.replace("{move}", tried.san);
    }
  };

  const show = () => {
    const ex = positions[index], chess = new Chess(ex.fen), choices = legalChoices(chess), guess = guesses[index];
    const tried = choices.find((c) => c.uci === guess);
    const answer = !tried ? null : guess === ex.best ? "best" : guess === ex.played ? "played" : tried.mate ? "mate" : "other";
    const solved = answer === "best" || answer === "mate";
    const pick = make("select", { ariaLabel: "What would you play?", onchange: () => { guesses[index] = pick.value; show(); } },
      make("option", { value: "", textContent: "Choose a move" }),
      ...choices.map((c) => make("option", { value: c.uci, textContent: `${c.words} (${c.san})` })));
    pick.value = guess ?? "";
    const reveal = make("input", { type: "checkbox", checked: !!open[index], onchange: () => { open[index] = reveal.checked; show(); } });
    const turn = (step) => { index = (index + step + positions.length) % positions.length; show(); };
    const note = answer && make("div", { className: `note ${solved ? "good" : answer === "played" ? "warn" : "info"}`, role: "status",
      textContent: site.words.guess[answer].replace("{move}", tried.san) }), more = make("div", { className: "md" });
    side.replaceChildren(
      make("p", {}, make("b", { textContent: `Position ${index + 1} of ${positions.length}: you are ${ex.color}, and it is your move` })),
      make("div", { className: "md", innerHTML: ex.intro }),
      make("p", {}, make("b", { textContent: "Make your move on the board" }), ", or choose it here:"), pick,
      ...(note ? [note] : []), ...(note && !solved ? [more] : []),
      ...(solved ? [] : [make("label", { className: "check" }, reveal, " Show the answer")]),
      ...(solved || open[index] ? (solved ? ex.solved : ex.answer).map((html) => make("div", { className: "md", innerHTML: html })) : []),
      make("div", { className: "caption", innerHTML: ex.source }),
      ...(positions.length > 1 ? [make("div", { className: "buttons" },
        make("button", { type: "button", className: "button", textContent: "Previous position", onclick: () => turn(-1) }),
        make("button", { type: "button", className: "button primary", textContent: "Next position", onclick: () => turn(1) }))] : []),
    );
    if (note && !solved) judgeGuess(ex, tried, note, more); else stopEngine();
    const squares = tried ? [guess.slice(0, 2), guess.slice(2, 4)] : [];
    if (solved) chess.move(parse(guess));
    showBoard(board, chess, {
      label: "practice position", size: 440, white: ex.color === "white", playable: !solved,
      last: solved ? squares : [], marks: solved ? [] : squares,  // a wrong try goes back, with its squares marked
      arrow: open[index] && !solved ? ex.best : null,
      onMove: (uci) => { guesses[index] = uci; show(); },
    });
  };
  show();
}

// ------------------------------------------------------------- tabs

let last = total;  // how many of the most recent games are included
let tab = "review";
const picks = { progress: 0, lessons: 0, stats: 0 };
const shown = {};  // what each tab is showing, so going back to it keeps your place

async function showTab(focus) {
  for (const button of $("tabs").children) {
    const on = button.id === `tab-${tab}`;
    button.setAttribute("aria-selected", on);
    button.tabIndex = on ? 0 : -1;
    if (on && focus) button.focus();
    $(button.getAttribute("aria-controls")).hidden = !on;
  }
  if (tab === "review") return;
  const name = tab, pane = $(name), want = `${last}/${picks[name]}`;
  if (shown[name] === want) return;
  shown[name] = want;
  try {
    const slow = setTimeout(() => { if (shown[name] === want) pane.replaceChildren(make("p", { className: "failed", textContent: "Loading..." })); }, 250);
    const saved = await load(`last/${last}.json`).finally(() => clearTimeout(slow));
    if (shown[name] !== want) return;  // something else was picked meanwhile
    const part = saved[name][picks[name]];
    pane.innerHTML = part.html;
    pane.querySelectorAll("[data-practice]").forEach((el) => practice(el, part.practice[el.dataset.practice]));
    pane.querySelectorAll("[data-chart]").forEach((el) => drawChart(el, unpack(part.charts[el.dataset.chart])));
  } catch (error) {
    console.error(error);
    if (shown[name] === want) { delete shown[name]; pane.replaceChildren(failed()); }
  }
}

$("tabs").onclick = (event) => {
  const button = event.target.closest("[role=tab]");
  if (button) { tab = button.getAttribute("aria-controls"); showTab(); }
};
$("tabs").onkeydown = (event) => {
  const step = { ArrowLeft: -1, ArrowRight: 1 }[event.key];
  if (!step) return;
  event.stopPropagation();
  const names = [...$("tabs").children].map((b) => b.getAttribute("aria-controls"));
  tab = names[(names.indexOf(tab) + step + names.length) % names.length];
  showTab(true);
};

document.querySelector("main").addEventListener("click", (event) => {
  const pick = event.target.closest("[data-pick]");
  if (pick) {
    picks[tab] = +pick.dataset.index;
    return showTab().then(() => document.querySelector(`#${tab} [data-pick][data-index="${pick.dataset.index}"]`)?.focus({ preventScroll: true }));
  }
  const jump = event.target.closest("[data-ply]");
  if (jump) {
    goTo(+jump.dataset.ply);
    if (jump.matches(".button")) $("board").scrollIntoView({ block: "nearest", behavior: "smooth" });
  }
  const head = event.target.closest("th button");
  if (head) sortTable(head.parentElement);
});

function sortTable(th) {
  const down = th.ariaSort !== "descending", column = th.cellIndex, body = th.closest("table").tBodies[0];
  for (const other of th.parentElement.children) other.ariaSort = null;
  th.ariaSort = down ? "descending" : "ascending";
  const value = (row) => { const cell = row.cells[column]; return cell.dataset.v === undefined ? cell.textContent : +cell.dataset.v; };
  const rows = [...body.rows].sort((a, b) => {
    const x = value(a), y = value(b);
    return (typeof x === "number" && typeof y === "number" ? x - y : String(x).localeCompare(String(y))) * (down ? -1 : 1);
  });
  body.append(...rows);
}

document.addEventListener("keydown", (event) => {
  if (tab !== "review" || !game || event.altKey || event.ctrlKey || event.metaKey || event.target.closest("input, select, .promote")) return;
  const to = { ArrowLeft: ply - 1, ArrowRight: ply + 1 }[event.key];
  if (to !== undefined) { event.preventDefault(); goTo(to); }
});
$("slider").oninput = () => goTo(+$("slider").value);

// ---------------------------------------------------------- sidebar

let entry = site.games[0];  // the game picked in the list
let result = "";
files[`games/${entry.key}.json`] = Promise.resolve(site.newest);  // came with the page

const among = () => site.games.slice(0, last);
const nameOf = (g) => `${g.date} · ${g.word} vs ${g.opponent}${g.accuracy === null ? "" : ` · ${whole(g.accuracy)}%`}`;

function listGames() {
  const all = among();
  const types = [...new Set(all.map((g) => g.type).filter(Boolean))].sort();
  const type = types.includes($("type").value) ? $("type").value : "";
  $("type").replaceChildren(make("option", { value: "", textContent: "All" }), ...types.map((t) => make("option", { value: t, textContent: t })));
  $("type").value = type;
  $("type-row").hidden = types.length < 2;
  const search = $("search").value.trim().toLowerCase();
  let list = all.filter((g) => (!result || g.result === result) && (!type || g.type === type) && nameOf(g).toLowerCase().includes(search));
  const none = !list.length;
  if (none) list = all;
  if ($("worst").checked) list = [...list].sort((a, b) => (a.accuracy ?? 999) - (b.accuracy ?? 999));
  $("game").replaceChildren(...list.map((g) => make("option", { value: g.key, textContent: nameOf(g) })));
  $("found").textContent = none ? "No games match these filters; showing all games."
    : `${list.length.toLocaleString("en")} of ${all.length.toLocaleString("en")} games. The percentage is your accuracy.`;
  if (!list.includes(entry)) entry = list[0];
  $("game").value = entry.key;
  showEntry();
}

async function showEntry() {
  const text = verdict(entry, among()), want = entry;
  try {
    const file = await load(`games/${want.key}.json`);
    if (want !== entry) return;
    $("verdict").innerHTML = text;
    $("verdict").hidden = !text;
    if (file !== game) openGame(file);
  } catch (error) {
    console.error(error);
    if (want === entry) $("head").replaceChildren(failed());
  }
}

function include(n) {
  last = n;
  $("span").textContent = `Played ${site.spans[n]}. Every tab uses only these games.`;
  picks.progress = picks.lessons = 0;
  listGames();
  showTab();
}

$("count").append(
  make("option", { value: total, textContent: `All ${total.toLocaleString("en")} games` }),
  ...site.presets.map((n) => make("option", { value: n, textContent: `Your last ${n}` })),
  make("option", { value: "other", textContent: "Another number..." }));
$("number").max = total;
$("number").value = Math.min(20, total);
$("steps").textContent = total > site.every ? `Above ${site.every}, this goes in steps of ${site.step}.` : "";
function includeNumber() {
  let n = Math.round(+$("number").value) || 1;
  n = Math.max(1, Math.min(total, n));
  if (n > site.every && n < total) n = Math.min(total, Math.round(n / site.step) * site.step);
  $("number").value = n;
  include(n);
}
$("count").onchange = () => {
  $("exact").hidden = $("count").value !== "other";
  if ($("count").value === "other") includeNumber(); else include(+$("count").value);
};
$("number").onchange = includeNumber;
$("result").onclick = (event) => {
  const button = event.target.closest("button");
  if (!button) return;
  result = button.dataset.result;
  for (const other of $("result").children) other.setAttribute("aria-pressed", other === button);
  listGames();
};
$("type").onchange = $("worst").onchange = $("search").oninput = listGames;
$("game").onchange = () => { entry = site.games.find((g) => g.key === $("game").value); showEntry(); };

if (matchMedia("(max-width: 1000px)").matches) $("side").open = false;
include(total);
// With the page up, fetch what the other tabs need, so they open at once.
(window.requestIdleCallback ?? setTimeout)(() => load(`last/${total}.json`).catch(() => {}));
