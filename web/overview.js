// The first page: the numbers that matter, how much you play and win, and your latest games.
import { $, site, load, make, whole } from "common";

const NS = "http://www.w3.org/2000/svg";
const draw = (tag, attributes, ...children) => {
  const el = document.createElementNS(NS, tag);
  for (const [name, value] of Object.entries(attributes)) el.setAttribute(name, value);
  el.append(...children);
  return el;
};
const mean = (values) => values.reduce((a, b) => a + b, 0) / values.length;
const numbers = (games, name) => games.map((g) => g[name]).filter((v) => v !== null && v !== undefined);
const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
const DAY = 86400000;
const dayOf = (text) => Date.parse(`${text}T00:00:00Z`);
const words = (time, year = false) => { const d = new Date(time); return `${d.getUTCDate()} ${MONTHS[d.getUTCMonth()]}${year ? ` ${d.getUTCFullYear()}` : ""}`; };

let games = [], open = null;

/** A tip that follows the pointer over a chart. `find(x)` gives {html, x} for a place in the drawing. */
function tips(holder, svg, find, leave = () => {}) {
  const tip = make("div", { className: "tip", hidden: true }), line = draw("line", { class: "guide", visibility: "hidden" });
  svg.append(line);
  holder.append(tip);
  const move = (event) => {
    const box = svg.getBoundingClientRect(), scale = svg.viewBox.baseVal.width / box.width;
    const found = find((event.clientX - box.left) * scale);
    tip.hidden = !found;
    line.setAttribute("visibility", found ? "visible" : "hidden");
    if (!found) return;
    tip.innerHTML = found.html;
    for (const [name, value] of Object.entries({ x1: found.x, x2: found.x, y1: 0, y2: found.bottom })) line.setAttribute(name, value);
    const at = found.x / scale;
    tip.style.left = `${at + 14 + tip.offsetWidth > box.width ? at - tip.offsetWidth - 14 : at + 14}px`;
  };
  svg.onpointermove = svg.onpointerdown = move;
  svg.onpointerleave = () => { leave(); tip.hidden = true; line.setAttribute("visibility", "hidden"); };
}

// ------------------------------------------------------------- tiles

const SPAN = 50;  // games in each half of a "lately, against before" comparison
const BARS = 9;

function tile(name, value, unit, list, read, better, digits, points = "") {
  // list: newest first; read: a number from some games, or null
  const now = read(list.slice(0, SPAN)), before = list.length >= 2 * SPAN ? read(list.slice(SPAN, 2 * SPAN)) : null;
  let note = make("span", { textContent: `Needs ${2 * SPAN} games to compare` });
  if (now !== null && before !== null) {
    const change = +(now - before).toFixed(digits), good = change * better > 0;
    note = make("span", {}, make("b", { className: change === 0 ? "" : good ? "up" : "down", textContent: `${change > 0 ? "+" : change < 0 ? "−" : ""}${Math.abs(change).toFixed(digits)}${points}` }),
      ` last ${SPAN} vs ${SPAN} before`);
  }
  const size = Math.max(1, Math.min(10, Math.floor(list.length / BARS))), bars = [];
  for (let i = Math.min(BARS, Math.floor(list.length / size)) - 1; i >= 0; i--) bars.push(read(list.slice(i * size, (i + 1) * size)) ?? 0);
  const low = Math.min(...bars), high = Math.max(...bars);
  const small = make("div", { className: "spark", title: `Each bar is ${size === 1 ? "a game" : `${size} games`}, the newest on the right` },
    ...bars.map((v) => { const bar = make("i"); bar.style.height = `${high > low ? 25 + 75 * (v - low) / (high - low) : 60}%`; return bar; }));
  return make("div", { className: "metric card" }, make("div", { className: "top" },
    make("div", {}, make("div", { className: "label", textContent: name }), make("div", { className: "value" }, value, unit ? make("small", { textContent: unit }) : "")), small),
  make("div", { className: "delta" }, note));
}

function tiles() {
  const type = games.find((g) => g.rating !== null)?.type, rated = games.filter((g) => g.type === type && g.rating !== null);
  const average = (name) => (list) => { const v = numbers(list, name); return v.length ? mean(v) : null; };
  const won = (list) => (list.length ? 100 * list.filter((g) => g.result === "win").length / list.length : null);
  const show = (v, digits = 0) => (v === null ? "-" : digits ? v.toFixed(digits) : `${whole(v)}`);
  $("o-tiles").replaceChildren(
    ...(type ? [tile(`${type} rating`, `${rated[0].rating}`, "now", rated, average("rating"), 1, 0)] : []),
    tile("Games won", `${show(won(games))}%`, `${games.filter((g) => g.result === "win").length.toLocaleString("en")} of ${games.length.toLocaleString("en")}`, games, won, 1, 0, " points"),
    tile("Accuracy", show(average("accuracy")(games)), "out of 100", games, average("accuracy"), 1, 1),
    tile("Blunders per game", show(average("blunders")(games), 1), "", games, average("blunders"), -1, 1),
  );
}

// ----------------------------------------------- games played and won

const LEFT = 42, PITCH = 14;  // room for the scale; the narrowest column
const HEIGHT = 290;
let period = "day";
const share = (p, name) => 100 * p[name] / p.games;
const round = (n) => { const steps = [1, 2, 5, 10, 20, 25, 50, 100, 200, 250, 500, 1000]; return steps.find((step) => step >= n) ?? n; };

function periods() {
  const key = { day: (t) => t, week: (t) => t - ((new Date(t).getUTCDay() + 6) % 7) * DAY, month: (t) => { const d = new Date(t); return Date.UTC(d.getUTCFullYear(), d.getUTCMonth(), 1); } }[period];
  const after = { day: (t) => t + DAY, week: (t) => t + 7 * DAY, month: (t) => { const d = new Date(t); return Date.UTC(d.getUTCFullYear(), d.getUTCMonth() + 1, 1); } }[period];
  const dated = games.filter((g) => g.day), found = new Map();
  if (!dated.length) return [];
  const end = key(dayOf(dated[0].day));
  for (let t = key(dayOf(dated.at(-1).day)); t <= end; t = after(t)) found.set(t, { start: t, end: after(t) - DAY, games: 0, win: 0, draw: 0, loss: 0, results: [] });
  for (const g of [...dated].reverse()) { const p = found.get(key(dayOf(g.day))); p.games++; p[g.result]++; p.results.push(g.result); }
  return [...found.values()];
}

/** One tile for each game, stacked in the order they were played: along each row, from the bottom up. */
function matrix() {
  const holder = $("o-matrix"), width = Math.max(260, holder.clientWidth), room = width - LEFT;
  const every = periods(), list = every.slice(-Math.floor(room / PITCH));
  if (!list.length) return holder.replaceChildren();
  const total = { games: 0, win: 0, draw: 0, loss: 0 };
  for (const p of list) for (const name in total) total[name] += p[name];
  for (const name of ["win", "draw", "loss"]) $(`o-${name}`).textContent = `${whole(share(total, name))}%`;

  const column = Math.min(room / list.length, 420), across = period === "day" ? 1 : Math.max(1, Math.floor(column * 0.82 / 13));
  const tile = period === "day" ? Math.min(column, 24) : column * 0.82 / across, most = Math.max(...list.map((p) => p.games));
  const rows = Math.ceil(most / across), tall = Math.min(16, HEIGHT / rows), height = Math.round(rows * tall) + 8, gap = Math.min(2, tall * 0.25);
  const left = (i) => LEFT + i * column + (column - across * tile) / 2, middle = (i) => LEFT + (i + 0.5) * column;
  const svg = draw("svg", { viewBox: `0 0 ${width} ${height + 48}`, role: "img",
    "aria-label": `Games per ${period}, ${words(list[0].start)} to ${words(list.at(-1).end)}: ${total.games} played, ${total.win} won` });

  const step = round(most / 4);
  for (let n = 0; n <= rows * across; n += step) {
    const y = height - n / across * tall;
    svg.append(draw("line", { x1: LEFT, x2: width, y1: y, y2: y, class: n ? "grid" : "base" }), draw("text", { x: LEFT - 8, y: y + 4, "text-anchor": "end" }, `${n}`));
  }
  const hover = draw("rect", { class: "hover", y: 0, width: column, height, rx: 4, visibility: "hidden" });
  svg.append(hover);
  list.forEach((p, i) => p.results.forEach((result, n) => svg.append(draw("rect", {
    x: left(i) + (n % across) * tile + 1, y: height - (Math.floor(n / across) + 1) * tall, width: tile - 2, height: tall - gap, rx: Math.min(2.5, tall / 3), class: result }))));

  // Below: how many were won, then the dates.
  svg.append(draw("text", { x: LEFT - 8, y: height + 17, "text-anchor": "end", class: "percent" }, "Won %"));
  list.forEach((p, i) => { if (p.games) svg.append(draw("text", { x: middle(i), y: height + 17, "text-anchor": "middle", class: `percent ${column < 20 ? "small" : ""}` }, `${whole(share(p, "win"))}`)); });
  const apart = Math.ceil(58 / column);
  list.forEach((p, i) => {
    if (i % apart || middle(i) > width - 18) return;
    svg.append(draw("text", { x: middle(i), y: height + 38, "text-anchor": "middle" }, period === "month" ? MONTHS[new Date(p.start).getUTCMonth()] : words(p.start)));
  });
  holder.replaceChildren(svg);
  tips(holder, svg, (x) => {
    const i = Math.floor((x - LEFT) / column), p = list[i];
    hover.setAttribute("visibility", x >= LEFT && p ? "visible" : "hidden");
    if (x < LEFT || !p) return null;
    hover.setAttribute("x", LEFT + i * column);
    const when = period === "day" ? words(p.start, true) : period === "week" ? `${words(p.start)} to ${words(p.end)}` : `${MONTHS[new Date(p.start).getUTCMonth()]} ${new Date(p.start).getUTCFullYear()}`;
    return { x: middle(i), bottom: 0, html: `<div>${when}: ${p.games ? `won ${whole(share(p, "win"))}%` : "no games"}</div><p><i class="key win"></i>Won <b>${p.win}</b></p><p><i class="key draw"></i>Drew <b>${p.draw}</b></p><p><i class="key loss"></i>Lost <b>${p.loss}</b></p>` };
  }, () => hover.setAttribute("visibility", "hidden"));
  $("o-unit").textContent = `Each tile is one game, in the order you played them: the first is at the bottom${across > 1 ? " left" : ""}. `
    + (list.length < every.length ? `Showing the last ${list.length} ${period}s.` : "");
}

// -------------------------------------------------- last twenty games

function lately() {
  const list = games.filter((g) => g.accuracy !== null).slice(0, 20).reverse(), holder = $("o-lately");
  $("o-average").textContent = list.length ? `${whole(mean(numbers(list, "accuracy")))}%` : "-";
  const theirs = numbers(list, "theirs");
  $("o-theirs").textContent = theirs.length ? `your opponents: ${whole(mean(theirs))}%` : "";
  if (!list.length) return holder.replaceChildren();
  const width = Math.max(220, holder.clientWidth), height = 165, side = LEFT, step = (width - side) / list.length, y = (v) => height - v * (height - 8) / 100;
  const svg = draw("svg", { viewBox: `0 0 ${width} ${height + 56}`, role: "img", "aria-label": `Accuracy in your last ${list.length} games: ${list.map((g) => whole(g.accuracy)).join(", ")}` });
  for (const v of [0, 25, 50, 75, 100]) svg.append(draw("line", { x1: side, x2: width, y1: y(v), y2: y(v), class: "grid" }), draw("text", { x: side - 6, y: y(v) + 4, "text-anchor": "end" }, `${v}%`));
  const thick = Math.max(3.5, Math.min(14, step * 0.3)), aside = thick / 2 + 0.75;
  const bar = (x, v, look) => draw("rect", { x: x - thick / 2, y: y(v), width: thick, height: height - y(v), rx: Math.min(3, thick / 2.4), class: look });
  list.forEach((g, i) => {
    const x = side + step * (i + 0.5), number = (v, y, look) => draw("text", { x, y, "text-anchor": "middle", class: `percent ${step < 14 ? "small" : ""} ${look}` }, `${whole(v)}`);
    svg.append(bar(x - aside, g.accuracy, g.result));
    if (g.theirs !== null) svg.append(bar(x + aside, g.theirs, "them"), number(g.theirs, height + 29, "quiet"));
    svg.append(number(g.accuracy, height + 15, ""));
  });
  svg.append(draw("text", { x: side - 6, y: height + 15, "text-anchor": "end", class: "percent" }, "You"), draw("text", { x: side - 6, y: height + 29, "text-anchor": "end", class: "percent quiet" }, "Them"),
    draw("text", { x: side, y: height + 48 }, list[0].date), draw("text", { x: width, y: height + 48, "text-anchor": "end" }, `${list.at(-1).date}, latest`));
  holder.replaceChildren(svg);
  tips(holder, svg, (x) => {
    const i = Math.floor((x - side) / step), g = list[i];
    if (x < side || !g) return null;
    const tip = make("div", {}, make("div", { textContent: `${g.date}, ${g.word.toLowerCase()} vs ${g.opponent}` }));
    return { x: side + step * (i + 0.5), bottom: height, html: `${tip.innerHTML}<p><i class="key ${g.result}"></i>You <b>${whole(g.accuracy)}%</b></p>${g.theirs === null ? "" : `<p><i class="key them"></i>Them <b>${whole(g.theirs)}%</b></p>`}` };
  });
}

// -------------------------------------------------------- the games

let shown = 8, result = "", order = { by: "day", down: true };

function table() {
  let list = games.filter((g) => !result || g.result === result);
  if (order.by !== "day" || !order.down) {
    const place = new Map(games.map((g, i) => [g, i]));
    const value = (g) => (order.by === "day" ? -place.get(g) : g[order.by]);
    list = [...list].sort((a, b) => {
      const x = value(a), y = value(b);
      if (x === null || y === null) return (x === null) - (y === null);
      return (typeof x === "number" ? x - y : String(x).localeCompare(String(y))) * (order.down ? -1 : 1);
    });
  }
  const text = (textContent, className = "") => make("td", { textContent, className });
  $("o-rows").replaceChildren(...list.slice(0, shown).map((g) => make("tr", {},
    text(g.date), make("td", {}, make("b", { textContent: g.opponent }), g.strength === null ? "" : make("span", { className: "soft", textContent: ` ${g.strength}` })),
    make("td", {}, make("span", { className: `pill ${g.result}`, textContent: g.word })), text(g.type ?? ""),
    text(g.accuracy === null ? "-" : `${whole(g.accuracy)}`, "num"), text(`${g.blunders}`, "num"), text(g.opening, "wide"),
    make("td", {}, make("button", { type: "button", className: "button small", textContent: "Review", ariaLabel: `Review the game against ${g.opponent}, ${g.date}`, onclick: () => open(g) })))));
  $("o-more").hidden = list.length <= shown;
  $("o-listed").textContent = `${Math.min(shown, list.length).toLocaleString("en")} of ${list.length.toLocaleString("en")} games`;
  for (const th of $("o-head").children) th.ariaSort = th.dataset.by === order.by ? (order.down ? "descending" : "ascending") : null;
}

function exportCsv() {
  const columns = { date: "day", opponent: "opponent", "opponent rating": "strength", "my rating": "rating", result: "result", type: "type", accuracy: "accuracy", "opponent accuracy": "theirs", blunders: "blunders", opening: "opening" };
  // A leading = + - @ would be run as a formula by a spreadsheet.
  const cell = (v) => { const s = `${v ?? ""}`, safe = typeof v === "string" && /^[=+\-@]/.test(s) ? `'${s}` : s; return /[",\n]/.test(safe) ? `"${safe.replaceAll('"', '""')}"` : safe; };
  const text = [Object.keys(columns), ...games.map((g) => Object.values(columns).map((name) => g[name]))].map((row) => row.map(cell).join(",")).join("\n");
  const link = make("a", { href: URL.createObjectURL(new Blob([`${text}\n`], { type: "text/csv" })), download: "chess-games.csv" });
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 1000);
}

// --------------------------------------------------------- the page

/** `list`: the games that count, newest first. `openGame(game)` shows one. */
export function showOverview(list, openGame) {
  if (games.length !== list.length) shown = 8;
  games = list;
  open = openGame;
  tiles(); matrix(); lately(); table();
  $("o-lesson").textContent = "Your first lesson";
  load(`last/${list.length}.json`).then((saved) => { if (games === list) { $("o-lesson").textContent = saved.top ?? "Your lessons"; } }).catch(() => {});
}

$("o-period").onclick = (event) => {
  const button = event.target.closest("button");
  if (!button) return;
  period = button.value;
  for (const other of $("o-period").children) other.setAttribute("aria-pressed", other === button);
  matrix();
};
$("o-result").onclick = (event) => {
  const button = event.target.closest("button");
  if (!button) return;
  result = button.value; shown = 8;
  for (const other of $("o-result").children) other.setAttribute("aria-pressed", other === button);
  table();
};
$("o-head").onclick = (event) => {
  const by = event.target.closest("[data-by]")?.dataset.by;
  if (!by) return;
  order = { by, down: order.by === by ? !order.down : true };
  table();
};
$("o-more").onclick = () => { shown += 20; table(); };
$("export").onclick = exportCsv;
let resizing;
addEventListener("resize", () => { clearTimeout(resizing); resizing = setTimeout(() => { if (games.length && $("overview").offsetParent) { matrix(); lately(); } }, 150); });
