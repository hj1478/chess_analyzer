// Shared by the site's pages: its data, the board, charts and chess helpers.
import drawBoard from "board";
import { Chess } from "chess";

export const site = JSON.parse(document.getElementById("data").textContent);
export const $ = (id) => document.getElementById(id);
export const total = site.games.length;

export const make = (tag, props = {}, ...children) => {
  const el = Object.assign(document.createElement(tag), props);
  el.append(...children);
  return el;
};

// Rounds like Python does, so numbers here match those worked out there: 12.5 -> 12, 13.5 -> 14.
export const whole = (x) => (Math.abs(x % 1) === 0.5 ? 2 * Math.round(x / 2) : Math.round(x));

export const files = {};
export const load = (path) => files[path] ??= fetch(`${path}?v=${site.version}`)
  .then((answer) => { if (!answer.ok) throw new Error(`${path}: ${answer.status}`); return answer.json(); })
  .catch((error) => { delete files[path]; throw error; });  // so the next try asks again

export const failed = () => make("p", { className: "failed", textContent: "This part could not be loaded. Check your connection and reload the page." });

// ------------------------------------------------------------ board

const SIZE = 45, MARGIN = 15;
export const parse = (uci) => ({ from: uci.slice(0, 2), to: uci.slice(2, 4), promotion: uci[4] });
export const PIECES = { p: "pawn", n: "knight", b: "bishop", r: "rook", q: "queen", k: "king" };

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
  return `<g fill="${site.colors.arrow}" stroke="none" opacity=".82" class="arrow"><line x1="${ax}" y1="${ay}" x2="${neck[0]}" y2="${neck[1]}"`
    + ` stroke="${site.colors.arrow}" stroke-width="9"/><polygon points="${tip.join(",")} ${side(1)} ${side(-1)}"/></g>`;
}

/** Adds an arrow to a board already on the page, without disturbing a piece that is being moved. */
export function addArrow(holder, uci, white) {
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

export function setBar(holder, { title, parts }) {
  const bar = holder.querySelector(".bar");
  bar.title = title;
  bar.replaceChildren(...parts.map(([share, color]) => { const el = make("div"); el.style.cssText = `flex:${share} 1 0;background:${color}`; return el; }));
}

let draws = 0;
export function showBoard(holder, chess, { label, size, bar = null, playable = true, onMove, ...look }) {
  const legal = playable ? chess.moves({ verbose: true }).map((m) => m.from + m.to + (m.promotion ?? "")) : [];
  drawBoard({
    data: { svg: boardSvg(chess, look), legal, size, label, bar, turn: ++draws },
    parentElement: holder,
    setTriggerValue: (_, uci) => onMove(uci),
  });
}

/** The engine's score (for the side to move) as my chance of winning and a label. As win_prob in analyze.py, eval_label in app.py. */
export function fromMySide({ cp, mate }, myMove) {
  const sign = myMove ? 1 : -1;
  if (mate !== null) return { win: sign * mate > 0 ? 100 : 0, label: `${sign * mate > 0 ? "+" : "-"}M${Math.abs(mate)}`, mate: sign * mate };
  const mine = sign * cp;
  return { win: 100 / (1 + Math.exp(-0.00368208 * mine)), label: `${mine < 0 ? "-" : "+"}${(Math.abs(mine) / 100).toFixed(1)}`, mate: null };
}

export const winBar = (win, white) => {
  const { mine: light, theirs: dark } = site.colors;
  return { title: `Your chance of winning ${whole(win)}%`, parts: [[100 - win, white ? dark : light], [win, white ? light : dark]] };
};

export const evalWords = (label, win) => `Engine evaluation <b>${label}</b> from your side · your chance of winning <b>${whole(win)}%</b>`;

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

export async function drawChart(holder, saved, change = (spec) => spec) {
  try {
    const spec = change(unpack(saved)), embed = await loadVega();
    if (!holder.isConnected) return null;
    const font = getComputedStyle(document.body).fontFamily;
    return (await embed(holder, spec, { actions: false, renderer: "svg", config: { font } })).view;
  } catch (error) {
    console.error(error);
    holder.replaceChildren(failed());
    return null;
  }
}

// ----------------------------------------------------------- moves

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

export const variation = (fen, sans) => {
  let [, turn, , , , number] = fen.split(" ");
  return sans.map((san, i) => {
    const before = turn === "w" ? `${number}. ` : i ? "" : `${number}... `;
    if (turn === "b") number++;
    turn = turn === "w" ? "b" : "w";
    return before + san;
  }).join(" ");
};

export const sansOf = (fen, line) => {
  const chess = new Chess(fen);
  return line.map((uci) => chess.move(parse(uci)).san);
};

/** Checkmate, stalemate or too little left to win. */
export const isOver = (chess) => chess.isCheckmate() || chess.isStalemate() || chess.isInsufficientMaterial();

// ---------------------------------------------------------- memory

/** Small things kept in this browser only. Without storage (private windows) they last until the page is closed. */
const kept = {};
export const recall = (name, otherwise) => {
  try { return JSON.parse(localStorage.getItem(`chess-analyzer.${name}`)) ?? kept[name] ?? otherwise; } catch { return kept[name] ?? otherwise; }
};
export const remember = (name, value) => {
  kept[name] = value;
  try { localStorage.setItem(`chess-analyzer.${name}`, JSON.stringify(value)); } catch { /* full or not allowed */ }
};
