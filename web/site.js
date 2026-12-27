// The site's behaviour. Statistics, texts and charts were all worked out by build_site.py; this shows them, and runs
// the parts you can play with. The puzzles and overview pages have their own files.
import { Chess } from "chess";
import { evaluate, stop as stopEngine } from "engine";
import { openPuzzles } from "puzzles";
import { openOpenings } from "openings";
import { showOverview } from "overview";
import {
  $, site, total, files, load, failed, make, whole, parse, legalChoices, variation, sansOf, isOver,
  showBoard, addArrow, setBar, winBar, evalWords, fromMySide, drawChart,
} from "common";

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
  $("moves").querySelector(".ca-moves + .ca-muted")?.remove();  // the grades are explained above the board already
  if (file.url) $("head").querySelector(".caption p")?.append(" · ", make("a", { href: file.url, target: "_blank", rel: "noopener", title: file.foot, textContent: "chess.com" }));
  showGame();
  drawWinChart();
}

function goTo(to) {
  ply = Math.max(0, Math.min(game.moves.length, to));
  tried = [];
  showGame();
}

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
    if (!isOver(chess) && !(onLine && tried.length < here.line.length))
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

  const said = (i, verb) => `<p>${game.moves[i].said.replace("{verb}", verb)}</p>${game.moves[i].why ? `<div class="why">${game.moves[i].why}</div>` : ""}`;
  const over = ply === count && !tried.length && isOver(chess);
  $("position").innerHTML = (ply ? said(ply - 1, "played") : "<p><b>Start position</b></p>")
    + (ply < count ? said(ply, "then played") : over ? "<p>Game over.</p>" : "")
    + (here.line.length ? `<div class="ca-muted">Engine's best line from here (its first move is the blue arrow)</div><div class="line">${here.words}</div>` : "");

  for (const el of $("moves").querySelectorAll("[data-ply]")) el.classList.toggle("now", +el.dataset.ply === ply);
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

let chartWaiting = false;
async function drawWinChart() {
  chartWaiting = tab !== "review";  // it takes its width from the page, so it is drawn once that is showing
  if (chartWaiting) return;
  const file = game, holder = $("win-chart");
  winView = null;
  if (!file.moves.length) return holder.replaceChildren();
  const points = [{ x: 0, win: file.first_win, move: "the start", quality: null },
    ...file.moves.map((m, i) => ({ x: (i + 1) / 2, win: m.win, move: m.label, quality: m.error }))];
  const view = await drawChart(holder, JSON.parse(JSON.stringify(site.winChart)
    .replaceAll('"GAME"', JSON.stringify([0, Math.max(1, file.moves.length / 2)]))), (spec) => {
    Object.assign(spec.datasets, { points, errors: points.filter((p) => p.quality), now: [{ x: ply / 2 }] });
    return spec;
  });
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
      label: "practice position", size: 560, white: ex.color === "white", playable: !solved,
      last: solved ? squares : [], marks: solved ? [] : squares,  // a wrong try goes back, with its squares marked
      arrow: open[index] && !solved ? ex.best : null,
      onMove: (uci) => { guesses[index] = uci; show(); },
    });
  };
  show();
}

// ------------------------------------------------------------- tabs

let last = total;  // how many of the most recent games are included
let tab = "overview";
const picks = { progress: 0, lessons: 0, stats: 0 };
const shown = {};  // what each tab is showing, so going back to it keeps your place

const TITLES = { overview: `Welcome back, ${site.me}`, puzzles: "Puzzles", openings: "Openings", review: "Game review", lessons: "Your lessons", progress: "Your progress", stats: "Your statistics" };

const opened = new Set(["Are you improving?"]);  // the sections that are unfolded, by their heading

/** Puts each heading and what follows it in a panel. The long pages show only the headings until you open one. */
function panels(pane) {
  let body = null;
  for (const el of [...pane.children]) {
    if (el.matches("h2")) {
      const title = el.textContent, panel = make(tab === "lessons" ? "section" : "details", { className: "panel", open: opened.has(title) });
      body = make("div", { className: "panel-body" });
      el.before(panel);
      if (tab === "lessons") el.remove();  // the page's title says the same
      else {
        panel.append(make("summary", { className: "panel-head" }, el));
        panel.ontoggle = () => { opened[panel.open ? "add" : "delete"](title); if (panel.open) panel.dispatchEvent(new Event("unfold")); };
      }
      panel.append(body);
    } else body?.append(el);
  }
}

async function showTab() {
  for (const link of document.querySelectorAll("nav [data-page]")) {
    if (link.dataset.page === tab) link.setAttribute("aria-current", "page"); else link.removeAttribute("aria-current");
  }
  for (const name of Object.keys(TITLES)) $(name).hidden = name !== tab;
  $("title").textContent = TITLES[tab];
  stopEngine();  // whatever it was doing was for the page that was left
  if (tab === "overview") return showOverview(among(), (g) => openGameAt(g, 0));
  if (tab === "puzzles") return openPuzzles({ last: () => last, openGame: openGameAt });
  if (tab === "openings") return openOpenings({ last: () => last, shown: () => tab }, inAddress()[1]);
  if (tab === "review") {
    if (tried.length) showGame();  // asks the engine again
    if (chartWaiting) drawWinChart();
    return;
  }
  const name = tab, pane = $(name), want = `${last}/${picks[name]}`;
  if (shown[name] === want) return;
  shown[name] = want;
  try {
    const slow = setTimeout(() => { if (shown[name] === want) pane.replaceChildren(make("p", { className: "failed", textContent: "Loading..." })); }, 250);
    const saved = await load(`last/${last}.json`).finally(() => clearTimeout(slow));
    if (shown[name] !== want) return;  // something else was picked meanwhile
    const part = saved[name][picks[name]];
    pane.innerHTML = part.html;
    panels(pane);
    pane.querySelectorAll("[data-practice]").forEach((el) => practice(el, part.practice[el.dataset.practice]));
    const draw = (root) => root.querySelectorAll("[data-chart]").forEach((el) => drawChart(el, part.charts[el.dataset.chart]));
    for (const el of pane.children) {  // a chart takes its width from the page, so a folded one waits
      if (el.matches("details:not([open])")) el.addEventListener("unfold", () => draw(el), { once: true });
      else draw(el);
    }
  } catch (error) {
    console.error(error);
    if (shown[name] === want) { delete shown[name]; pane.replaceChildren(failed()); }
  }
}

// The slash keeps the browser from scrolling to the element of that name.
const inAddress = () => {  // "#/openings/Slav%20Defense" -> ["openings", "Slav Defense"]
  const [name, ...rest] = location.hash.slice(2).split("/");
  try { return [name, decodeURIComponent(rest.join("/"))]; } catch { return [name, ""]; }
};
const pageInAddress = () => { const [name] = inAddress(); return Object.hasOwn(TITLES, name) ? name : "overview"; };
function followAddress() {
  tab = pageInAddress();
  showTab();
  scrollTo(0, 0);
}
addEventListener("hashchange", followAddress);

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
  if (head && tab !== "overview") sortTable(head.parentElement);  // the overview sorts its own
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
  let list = all.filter((g) => (!result || g.result === result) && (!type || g.type === type));
  const none = !list.length;
  if (none) list = all;
  if ($("worst").checked) list = [...list].sort((a, b) => (a.accuracy ?? 999) - (b.accuracy ?? 999));
  $("game").replaceChildren(...list.map((g) => make("option", { value: g.key, textContent: nameOf(g) })));
  $("found").textContent = none ? "No games match these filters; showing all games."
    : `${list.length.toLocaleString("en")} of ${all.length.toLocaleString("en")} games`;
  $("filter").classList.toggle("on", !!(result || type || $("worst").checked));
  if (!list.includes(entry)) entry = list[0];
  $("game").value = entry.key;
  return showEntry();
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
  $("count").title = `Every page uses only these games: ${site.spans[n]}`;
  picks.progress = picks.lessons = 0;
  listGames();
  showTab();
}

$("count").append(
  make("option", { value: total, textContent: `All ${total.toLocaleString("en")} games` }),
  ...site.presets.map((n) => make("option", { value: n, textContent: `Last ${n} games` })),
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
  $("exact").hidden = $("steps").hidden = $("count").value !== "other";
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
$("type").onchange = $("worst").onchange = listGames;
$("filter").onclick = () => { $("filters").hidden = !$("filters").hidden; $("filter").setAttribute("aria-expanded", !$("filters").hidden); };

/** Shows a game, at a position in it, whatever the filters were. */
async function openGameAt(which, at) {
  entry = which;
  result = ""; $("type").value = ""; $("worst").checked = false;
  for (const button of $("result").children) button.setAttribute("aria-pressed", button.dataset.result === "");
  if (tab !== "review") { tab = "review"; history.pushState(null, "", "#/review"); showTab(); scrollTo(0, 0); }
  await listGames();
  if (entry === which && game === await load(`games/${which.key}.json`).catch(() => null)) goTo(at);
}

// ---- search, in the bar at the top
const results = $("results");
function search() {
  const words = $("search").value.trim().toLowerCase();
  const found = words ? among().filter((g) => nameOf(g).toLowerCase().includes(words)) : [];
  results.hidden = !words;
  results.replaceChildren(...found.slice(0, 8).map((g) => make("button", { type: "button", textContent: nameOf(g), onclick: () => { closeSearch(); openGameAt(g, 0); } })),
    make("p", { className: "caption", textContent: found.length > 8 ? `${found.length} games. Keep typing to narrow it down.` : found.length ? "" : "No games match." }));
}
function closeSearch() { results.hidden = true; $("search").value = ""; $("search").blur(); }
$("search").oninput = $("search").onfocus = search;
$("search").onkeydown = (event) => {
  if (event.key === "Escape") closeSearch();
  if (event.key === "Enter") results.querySelector("button")?.click();
  if (event.key === "ArrowDown") { event.preventDefault(); results.querySelector("button")?.focus(); }
};
results.onkeydown = (event) => {
  const step = { ArrowDown: "nextElementSibling", ArrowUp: "previousElementSibling" }[event.key];
  if (event.key === "Escape") return closeSearch();
  if (!step) return;
  event.preventDefault();
  (document.activeElement[step]?.matches("button") ? document.activeElement[step] : $("search")).focus();
};
document.addEventListener("pointerdown", (event) => { if (!event.target.closest(".search")) results.hidden = true; });
document.addEventListener("keydown", (event) => {
  if (event.key.toLowerCase() === "k" && (event.ctrlKey || event.metaKey)) { event.preventDefault(); $("search").focus(); }
});

$("game").onchange = () => { entry = site.games.find((g) => g.key === $("game").value); showEntry(); };

tab = pageInAddress();
include(total);
// With the page up, fetch what the other pages need, so they open at once.
(window.requestIdleCallback ?? setTimeout)(() => load(`last/${total}.json`).catch(() => {}));
