// The openings page: every named opening, what people really play in it, and lessons that teach it by heart.
//
// openings/index.json lists the openings; openings/tree.json holds every position on the way to one, with the moves played
// there. Both were made by get_openings.py. openings/mine.json says which of those positions my own games went through.
import { Chess } from "chess";
import { evaluate, stop as stopEngine } from "engine";
import { playFrom } from "puzzles";
import { $, site, load, make, whole, parse, showBoard, fromMySide, sansOf, isOver, recall, remember, failed } from "common";

const GROUPS = ["under 1000", "1000 to 1400", "1400 to 1800", "over 1800"];
const ENOUGH = 30;  // with fewer games than this at one level, all levels are counted
const GOOD = 5;  // a move that costs less than this many points of winning chance is fine
const REPLIES = 2;  // common replies to meet after the end of a variation

const settings = { level: 0, ...recall("opening-settings", {}) };
const learned = recall("openings-learned", {});  // "w e2e4 e7e5": 1
let context;
let openings = [], families = [], tree = [], visits = [], games = 0;
let named = new Map();  // position -> the opening that ends there

let row = null, white = true;  // the opening being studied, and my side
let line = [], at = 0;  // the moves on the board while exploring; `at` of them have been made
let lesson = null;  // while learning: {row, moves, testing, clean, replies, said, look, help, waiting, done}
let run = 0;  // goes up when the board changes, so late answers are dropped
let every = false, whole_list = false;  // show the rarer moves; show all families

const bold = (text) => `<b>${text}</b>`;
const wait = (ms) => new Promise((done) => setTimeout(done, ms));
const mineToMove = (count) => (count % 2 === 0) === white;
const chanceFor = (win) => (white ? win : 100 - win);
const key = (which, side = white) => `${side ? "w" : "b"} ${which.uci.join(" ")}`;
const seen = (which, side) => key(which, side) in learned;
const short = (name, family) => (name === family ? "Main line" : name.slice(family.length).replace(/^[:,] */, ""));
/** The same, telling apart the variations that share a name by the move they end with. */
const label = (which) => short(which.name, which.family) + (which.id === which.name ? "" : `, with ${which.moves.split(" ").at(-1)}`);
const familyOf = (name) => name.split(/[:,]/)[0];

/** The numbers for the chosen level, or for everyone where too few games are known. */
const at_level = (counts, total) => (total[settings.level] >= ENOUGH ? counts[settings.level] : counts.reduce((a, b) => a + b));
const everyone = (total) => total[settings.level] < ENOUGH;

// ------------------------------------------------------ the data

let ready = null;
const fetchAll = () => ready ??= Promise.all(["index", "tree", "mine", "ideas"].map((name) => load(`openings/${name}.json`))).then(([index, positions, mine, ideas]) => {
  tree = positions; visits = mine; games = index.games;
  const groups = new Map(), copies = new Map();
  openings = index.openings.map(([name, eco, uci, moves, end, side, played]) => {
    const n = (copies.get(name) ?? 0) + 1;
    copies.set(name, n);
    const which = { name, eco, uci: uci.split(" "), moves, end, white: side === 0, played, family: familyOf(name), id: n > 1 ? `${name}/${n}` : name };
    if (!named.has(end)) named.set(end, which);
    if (!groups.has(which.family)) groups.set(which.family, []);
    groups.get(which.family).push(which);
    return which;
  });
  families = [...groups].map(([name, list]) => {
    const root = list.reduce((a, b) => (b.uci.length < a.uci.length ? b : a));
    return { name, list, root, white: root.white, idea: ideas[name] };
  });
}).catch((error) => { ready = null; throw error; });

/** Where some moves lead: {i: position or -1, answer, win (White's), name}. */
function follow(moves) {
  let i = 0, answer = tree[0][1], win = tree[0][0], name = "";
  for (const uci of moves) {
    const move = i < 0 ? null : tree[i][3].find(([m]) => m === uci);
    if (!move) return { i: -1, answer: null, win: null, name };
    [, i, , win, answer] = move;
    if (named.has(i)) name = named.get(i).name;
  }
  return { i, answer, win, name };
}

const popularity = (which) => (which.played[settings.level] / Math.max(1, tree[0][2][settings.level])) || which.played.reduce((a, b) => a + b) / games / 1e6;
const often = (share) => (share >= 0.0995 ? `${whole(100 * share)}%` : share >= 0.00095 ? `${(100 * share).toFixed(1)}%` : "rare");
/** My games through this position or, given a family's name, those whose opening belongs to it. */
const record = (what) => {
  const mine = site.games.slice(0, context.last()).filter((g, k) => (typeof what === "number" ? visits[k].includes(what)
    : named.get(visits[k].findLast((i) => named.has(i)))?.family === what));
  return { count: mine.length, won: mine.length ? 100 * mine.filter((g) => g.result === "win").length / mine.length : 0 };
};

// ------------------------------------------------------ the list

let side = "";
function showList() {
  const words = $("n-search").value.trim().toLowerCase(), list = $("n-rows");
  $("n-study").hidden = true; $("n-list").hidden = false; $("n-back").hidden = true; $("n-side").hidden = !!words;
  if (words) {
    const parts = words.split(/\s+/), found = openings.filter((o) => parts.every((w) => `${o.name} ${o.eco}`.toLowerCase().includes(w)));
    found.sort((a, b) => popularity(b) - popularity(a));
    list.replaceChildren(...found.slice(0, 40).map((o) => entry(o.name, o.moves, often(popularity(o)), "", seen(o, families.find((f) => f.name === o.family).white) ? "Yes" : "", () => go(o))));
    $("n-note").textContent = !found.length ? "No opening has that name." : found.length > 40 ? `The 40 most played of ${found.length}. Keep typing to narrow it down.` : "";
    $("n-all").hidden = true;
    return;
  }
  const shown = families.filter((f) => !side || f.white === (side === "white")).map((f) => ({ ...f, share: popularity(f.root) })).sort((a, b) => b.share - a.share);
  list.replaceChildren(...shown.slice(0, whole_list ? undefined : 15).map((f) => {
    const mine = record(f.name), done = f.list.filter((o) => seen(o, f.white)).length;
    return entry(f.name, f.root.moves, often(f.share), mine.count ? `${mine.count} · won ${whole(mine.won)}%` : "", `${done} of ${f.list.length}`, () => go(f.root));
  }));
  $("n-note").textContent = "";
  $("n-all").hidden = whole_list || shown.length <= 15;
  $("n-all").textContent = `Show all ${shown.length}`;
}

function entry(name, moves, share, mine, done, onclick) {
  const cell = (textContent, className = "") => make("td", { textContent, className });
  return make("tr", { onclick }, make("td", {}, make("b", { textContent: name }), make("div", { className: "soft", textContent: moves })),
    cell(share, "num"), cell(mine, "num mine"), cell(done, "num"), make("td", {}, make("button", { type: "button", className: "go", textContent: "›", ariaLabel: `Study the ${name}` })));
}

// --------------------------------------------------- one opening

const go = (which) => { location.hash = `#/openings/${encodeURIComponent(which.id)}`; };
const family = () => families.find((f) => f.name === row.family);

function study(which) {
  if (row?.family !== which.family) white = families.find((f) => f.name === which.family).white;
  row = which; line = [...which.uci]; at = line.length; every = false; lesson = null;
  $("n-list").hidden = true; $("n-study").hidden = false; $("n-back").hidden = false;
  showVariations();
  render();
}

function showVariations() {
  const { list } = family();
  const sorted = [...list].sort((a, b) => (b === family().root) - (a === family().root) || popularity(b) - popularity(a));
  $("n-count").textContent = `${list.filter((o) => seen(o)).length} of ${list.length} learned`;
  $("n-variations").replaceChildren(...sorted.map((o) => make("button", { type: "button", ariaCurrent: o === row ? "true" : null, title: o.moves, onclick: () => (o === row ? study(o) : go(o)) },
    make("span", { textContent: label(o) }), make("small", { textContent: seen(o) ? "✓" : often(popularity(o)) }))));
  const here = $("n-variations").querySelector("[aria-current=true]");
  if (here) $("n-variations").scrollTop = here.offsetTop - $("n-variations").clientHeight / 3;
}

const words = (win) => {
  const lead = Math.abs(win - 50), who = win > 50 ? "White" : "Black";
  return lead < 6 ? "About even" : lead < 14 ? `${who} is a little better` : lead < 30 ? `${who} is clearly better` : `${who} is winning`;
};
const size = () => Math.max(280, Math.min($("n-board").clientWidth, Math.max(520, innerHeight - 220), 860));

function render() {
  const moves = lesson ? lesson.moves : line.slice(0, at), chess = new Chess();
  const start = chess.fen(), sans = moves.map((uci) => chess.move(parse(uci)).san), here = follow(moves), last = moves.at(-1);
  const mine = mineToMove(moves.length);
  $("n-title").textContent = row.name;
  $("n-turn").textContent = `You play ${white ? "White" : "Black"}`;
  $("n-turn").dataset.side = white ? "White" : "Black";
  for (const button of $("n-mode").children) button.setAttribute("aria-pressed", (button.value === "learn") === !!lesson);
  $("n-explore").hidden = !!lesson; $("n-learn").hidden = !lesson;
  showBoard($("n-board"), chess, {
    label: "opening board", size: size(), white, last: last ? [last.slice(0, 2), last.slice(2, 4)] : [],
    arrow: lesson ? (lesson.help && lesson.waiting ? lesson.expected : null) : here.i < 0 && mine ? here.answer : null,
    playable: lesson ? !!lesson.waiting : true,
    onMove: (uci) => (lesson ? tryMove(uci) : play(uci)),
  });

  // the moves so far; while exploring each one can be clicked
  const all = lesson ? sans : sansOf(start, line);
  $("n-moves").replaceChildren(...all.flatMap((san, k) => [k % 2 ? "" : make("span", { className: "soft", textContent: `${k / 2 + 1}.` }),
    make("button", { type: "button", textContent: san, disabled: !!lesson, className: k + 1 === moves.length ? "now" : k >= moves.length ? "later" : "", onclick: () => { at = k + 1; every = false; render(); } })]));
  if (!all.length) $("n-moves").textContent = "The starting position";
  for (const [id, off] of [["n-first", at === 0], ["n-prev", at === 0], ["n-next", at >= line.length]]) { $(id).disabled = off; $(id).parentElement.hidden = !!lesson; }
  $("n-bot").hidden = isOver(chess) || (lesson && !lesson.done);
  if (lesson) renderLesson(); else renderExplore(chess, here, mine);
}

function play(uci) {
  if (line[at] !== uci) line = [...line.slice(0, at), uci];
  at++; every = false;
  render();
}

function renderExplore(chess, here, mine) {
  stopEngine();
  const now = ++run, moves = line.slice(0, at), position = here.i < 0 ? null : tree[here.i], said = [];
  $("n-name").textContent = here.name || "No opening yet";
  if (at === row.uci.length && moves.every((uci, k) => uci === row.uci[k]) && family().idea && row === family().root) said.push(family().idea);
  if (here.win !== null) said.push(`${words(here.win)}.`);
  if (here.i > 0) {
    const mineHere = record(here.i);
    if (mineHere.count) said.push(`You have been here in ${mineHere.count} of your games and won ${whole(mineHere.won)}%.`);
  }
  if (!position && !isOver(chess)) said.push(mine ? (here.answer ? `This is outside the known moves. Your best answer is ${bold(sansOf(chess.fen(), [here.answer])[0])} (blue arrow).` : "Looking for the best answer...")
    : "This is outside the known moves.");
  $("n-said").innerHTML = said.join(" ");
  if (!position && mine && !here.answer && !isOver(chess)) evaluate(chess.fen()).then((found) => {
    if (now !== run || !found) return;
    $("n-said").innerHTML = `This is outside the known moves. ${bold(sansOf(chess.fen(), [found.line[0]])[0])} is your best answer.`;
  }).catch(() => { if (now === run) $("n-said").textContent = "This is outside the known moves."; });

  const table = $("n-table");
  if (!position || !position[3].length) { table.replaceChildren(); $("n-asked").textContent = ""; $("n-more").hidden = true; return; }
  const total = at_level(position[2], position[2]);
  const list = position[3].map((m) => ({ uci: m[0], to: m[1], times: at_level(m[2], position[2]), drop: (white === mine ? position[0] - m[3] : m[3] - position[0]) })).sort((a, b) => b.times - a.times);
  const common = list.filter((m, k) => k < 6 && m.times > 0), shown = every || !common.length ? list : common;
  $("n-asked").textContent = mine ? "What people play here" : "What you will meet here";
  table.replaceChildren(...shown.map((m) => {
    const share = total ? 100 * m.times / total : 0, to = named.get(m.to)?.name;
    const note = m.drop >= 20 ? "a blunder" : m.drop >= 10 ? "a mistake" : to && to !== here.name ? (familyOf(to) === row.family ? short(to, row.family) : to) : "";
    return make("button", { type: "button", onclick: () => play(m.uci) }, make("b", { textContent: sansOf(chess.fen(), [m.uci])[0] }),
      make("span", { className: "share" }, Object.assign(make("i"), { style: `width:${Math.max(1, share)}%` })), make("span", { className: "part", textContent: share >= 0.5 ? `${whole(share)}%` : "<1%" }),
      make("small", { className: m.drop >= 10 ? "down" : "", textContent: note }));
  }));
  $("n-more").hidden = every || shown.length >= list.length;
  $("n-more").textContent = `Show ${list.length - shown.length} more`;
  $("n-asked").title = `From ${total.toLocaleString("en")} games${everyone(position[2]) ? " at all levels, as few are known at yours" : ""}`;
  $("n-few").textContent = everyone(position[2]) ? `Rare at this level: this counts ${total.toLocaleString("en")} game${total === 1 ? "" : "s"} from all levels.` : "";
}

// ------------------------------------------------------ learning

function learn(which = row) {
  row = which;
  lesson = { moves: [], testing: seen(which), clean: true, replies: REPLIES, said: "", look: "plain", help: false, waiting: false, done: false, expected: null };
  lesson.said = lesson.testing ? "You know this one. Play it from memory." : "Follow the blue arrow.";
  turn();
}

/** What to play here: a move people know that is as good as any, or else the engine's choice. */
function best(here) {
  if (here.i < 0) return here.answer;
  const [win, first, , moves] = tree[here.i];
  const good = moves.filter((m) => chanceFor(win) - chanceFor(m[3]) < 3).sort((a, b) => b[2].reduce((x, y) => x + y) - a[2].reduce((x, y) => x + y));
  return good[0]?.[0] ?? first;
}

/** One of the replies people give here, the common ones more often. */
function reply(here) {
  if (here.i < 0) return null;
  const [, , total, moves] = tree[here.i], list = moves.map((m) => [m[0], at_level(m[2], total)]), sum = list.reduce((n, m) => n + m[1], 0);
  const common = list.filter((m) => m[1] >= 0.05 * sum && m[1] > 0);
  let left = Math.random() * common.reduce((n, m) => n + m[1], 0);
  const picked = common.find((m) => (left -= m[1]) < 0) ?? common[0];
  return picked ? { uci: picked[0], share: 100 * picked[1] / sum } : null;
}

async function turn() {
  const now = ++run, L = lesson, n = L.moves.length, base = row.uci, here = follow(L.moves);
  L.help = !L.testing; L.waiting = false;
  if (n >= base.length && !L.testing) {
    L.expected = null;
    render();
    await wait(1100);
    if (now !== run) return;
    Object.assign(L, { testing: true, moves: [], said: "Now play it from memory.", look: "plain" });
    return turn();
  }
  if (mineToMove(n)) {
    L.expected = n < base.length ? base[n] : best(here);
    if (!L.expected || (n >= base.length && !L.answering && L.replies < REPLIES)) return finish();
    if (n === base.length) L.said = "That is the whole variation. What would you play now?";
    L.waiting = true;
    return render();
  }
  render();
  let uci = base[n];
  if (n >= base.length) {
    const next = L.replies > 0 ? reply(here) : null;
    if (!next) return finish();
    L.replies--; L.answering = true;
    uci = next.uci;
    const san = sansOf(position(L.moves).fen(), [uci])[0], after = follow([...L.moves, uci]);
    L.said = `${share(next.share)} play ${bold(san)} here${after.i < 0 ? ", which leaves the known moves" : ""}. What do you answer?`;
    L.look = "plain";
  }
  await wait(n ? 550 : 350);
  if (now !== run) return;
  L.moves.push(uci);
  turn();
}
const share = (percent) => (percent >= 75 ? `Most players (${whole(percent)}%)` : `${whole(percent)}% of players`);
const position = (moves) => { const chess = new Chess(); for (const uci of moves) chess.move(parse(uci)); return chess; };

async function tryMove(uci) {
  const now = ++run, L = lesson, n = L.moves.length, inside = n < row.uci.length, here = follow(L.moves), before = position(L.moves);
  const san = sansOf(before.fen(), [uci])[0], accept = (said) => {
    L.moves.push(uci); L.answering = false; L.said = said; L.look = L.testing ? "good" : "plain";
    turn();
  };
  const refuse = (said, wrong) => {
    if (wrong) L.clean = false;
    L.said = said; L.look = wrong ? "bad" : "plain"; L.waiting = true;
    render();
  };
  if (uci === L.expected) return accept(L.testing ? `Yes, ${bold(san)}.` : "Follow the blue arrow.");
  if (!L.testing) return refuse("Follow the blue arrow.", false);
  const known = here.i < 0 ? null : tree[here.i][3].find(([m]) => m === uci), mine = here.win === null ? null : chanceFor(here.i < 0 ? here.win : tree[here.i][0]);
  let win = known ? chanceFor(known[3]) : null;
  if (win === null) {
    L.waiting = false; L.said = `Checking ${bold(san)}...`; L.look = "plain";
    render();
    const chess = position([...L.moves, uci]);
    try {
      const found = isOver(chess) ? null : await evaluate(chess.fen());
      if (now !== run) return;
      win = chess.isCheckmate() ? 100 : found ? fromMySide(found, false).win : null;
    } catch (error) { console.error(error); if (now !== run) return; }
  }
  const fine = win !== null && mine !== null && mine - win < GOOD;
  if (inside) return refuse(fine ? `${bold(san)} is a good move too, but this variation goes another way. Try again.` : `${bold(san)} is not the move here. Try again.`, !fine);
  if (fine) return accept(`${bold(san)} is a good answer.`);
  refuse(`${bold(san)} is not a good answer${win === null ? "" : `: your chance of winning would be about ${whole(win)}%, against ${whole(mine)}%`}. Try again.`, true);
}

function finish() {
  run++;
  const L = lesson;
  L.done = true; L.waiting = false; L.expected = null;
  if (L.clean) { learned[key(row)] = 1; remember("openings-learned", learned); }
  L.said = L.clean ? `Learned: ${bold(row.name)}. No mistakes.` : "You got to the end, with some help. Play it once more without mistakes to learn it.";
  L.look = L.clean ? "good" : "plain";
  showVariations();
  render();
}

/** The most played variation of this opening that is not learned yet. */
const following = () => family().list.filter((o) => o !== row && !seen(o)).sort((a, b) => popularity(b) - popularity(a))[0];

function renderLesson() {
  const L = lesson;
  $("n-told").className = `note ${L.look}`;
  $("n-told").innerHTML = L.said;
  const next = L.done && following();
  const buttons = L.done ? [
    [next && L.clean ? `Next: ${label(next)}` : null, () => { row = next; history.replaceState(null, "", `#/openings/${encodeURIComponent(next.id)}`); showVariations(); learn(next); }, "primary"],
    [L.clean ? "Play it again" : "Play it once more", () => { learn(); lesson.testing = true; lesson.said = "Play it from memory."; turn(); }, L.clean ? "" : "primary"],
  ] : [
    [L.testing ? "Show me" : null, () => { L.clean = false; L.help = true; L.said = "The blue arrow shows it."; L.look = "plain"; render(); }, ""],
    ["Start again", () => learn(), ""],
  ];
  $("n-buttons").replaceChildren(...buttons.filter(([text]) => text).map(([textContent, onclick, look]) =>
    make("button", { type: "button", className: `button ${look}`, textContent, onclick, disabled: textContent === "Show me" && (!L.waiting || L.help) })));
}

// ------------------------------------------------------- the page

/** Called each time the page is opened or its address changes. `id` names the opening to study, "" shows the list. */
export async function openOpenings(given, id) {
  context = given;
  try {
    const slow = setTimeout(() => { $("n-note").textContent = "Loading..."; }, 250);
    await fetchAll().finally(() => clearTimeout(slow));
  } catch (error) {
    console.error(error);
    return $("n-rows").replaceChildren(make("tr", {}, make("td", {}, failed())));
  }
  if (given.shown() !== "openings") return;
  $("n-level").value = settings.level;
  const which = openings.find((o) => o.id === id);
  if (!which) { run++; row = null; lesson = null; return showList(); }
  if (which !== row) return study(which);
  $("n-list").hidden = true; $("n-study").hidden = false; $("n-back").hidden = false;
  if (lesson && !lesson.done) turn(); else render();
}

$("n-level").append(...GROUPS.map((textContent, value) => make("option", { value, textContent: `Players ${textContent}` })));
$("n-level").onchange = () => {
  settings.level = +$("n-level").value;
  remember("opening-settings", settings);
  if (row) { showVariations(); if (!lesson) render(); } else showList();
};
$("n-search").oninput = () => { if (row) { const text = $("n-search").value; location.hash = "#/openings"; $("n-search").value = text; } else showList(); };
$("n-side").onclick = (event) => {
  const button = event.target.closest("button");
  if (!button) return;
  side = button.value;
  for (const other of $("n-side").children) other.setAttribute("aria-pressed", other === button);
  showList();
};
$("n-all").onclick = () => { whole_list = true; showList(); };
$("n-back").onclick = () => { $("n-search").value = ""; location.hash = "#/openings"; };
$("n-mode").onclick = (event) => {
  const button = event.target.closest("button");
  if (!button || (button.value === "learn") === !!lesson) return;
  if (button.value === "learn") return learn();
  stopEngine();
  run++; lesson = null; line = [...row.uci]; at = line.length;
  render();
};
$("n-turn").onclick = () => { white = !white; showVariations(); if (lesson) learn(); else render(); };
$("n-first").onclick = () => { at = 0; every = false; render(); };
$("n-prev").onclick = () => { at--; every = false; render(); };
$("n-next").onclick = () => { at++; every = false; render(); };
$("n-more").onclick = () => { every = true; render(); };
$("n-bot").onclick = () => {
  const moves = lesson ? lesson.moves : line.slice(0, at);
  playFrom({ fen: position(moves).fen(), color: white ? "w" : "b", title: row.name });
};
document.addEventListener("keydown", (event) => {
  if (!row || lesson || $("n-study").offsetParent === null || event.altKey || event.ctrlKey || event.metaKey || event.target.closest("input, select, .promote")) return;
  if (event.key === "ArrowLeft" && at > 0) { event.preventDefault(); $("n-prev").onclick(); }
  if (event.key === "ArrowRight" && at < line.length) { event.preventDefault(); $("n-next").onclick(); }
});
let resizing;
addEventListener("resize", () => { clearTimeout(resizing); resizing = setTimeout(() => {
  const board = $("n-board").querySelector(".board");
  if ($("n-board").clientWidth) board.style.maxWidth = `${size()}px`;
}, 100); });
