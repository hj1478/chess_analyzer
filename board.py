"""A chess board you can play on: drag a piece, or click it and then its square.

python-chess draws the board; the script below only adds the moving. Python
sends the list of legal moves, so the browser needs no chess rules, and gets
back the move that was made.
"""

from __future__ import annotations

from collections.abc import Callable

import chess
import chess.svg
import streamlit as st

CSS = """
.wrap { display: flex; gap: 8px; align-items: stretch; position: relative; }
.bar { width: 20px; flex: none; border: 1px solid #9c9c9c66; border-radius: 6px; overflow: hidden;
       display: flex; flex-direction: column; }
.board { flex: 1; min-width: 0; position: relative; }
.board svg { display: block; width: 100%; height: auto; user-select: none; -webkit-user-select: none; }
.board svg .hit { fill: transparent; }
.board svg .hit.can { cursor: grab; touch-action: none; }
.board svg .hit.to { cursor: pointer; }
.board svg.dragging, .board svg.dragging .hit { cursor: grabbing; }
.board svg .hint { fill: #14551e; fill-opacity: .45; pointer-events: none; }
.board svg .hint.take { fill: none; stroke: #14551e; stroke-opacity: .55; stroke-width: 4; }
.board svg .from { fill: #f3c94b; fill-opacity: .6; pointer-events: none; }
.board svg .over { fill: none; stroke: #fff; stroke-width: 3; pointer-events: none; }
.board svg .arrow, .board svg use { pointer-events: none; }
.promote { position: absolute; inset: 0; display: flex; align-items: center; justify-content: center; gap: 8px;
           background: #00000066; border-radius: 4px; flex-wrap: wrap; align-content: center; }
.promote button { font: inherit; padding: 10px 14px; border: 0; border-radius: 8px; background: #fff; color: #191919;
                  cursor: pointer; }
.promote button:hover, .promote button:focus-visible { background: #dcebfc; }
"""

JS = """
const NS = "http://www.w3.org/2000/svg";
const NAMES = { q: "Queen", r: "Rook", b: "Bishop", n: "Knight" };

export default function ({ data, parentElement, setTriggerValue }) {
  const root = parentElement.querySelector(".wrap");
  if (!root || !data) return;
  // Streamlit may call this again with nothing new: keep a drag in progress alive.
  const version = JSON.stringify(data);
  if (root.dataset.version === version) return;
  root.dataset.version = version;

  const bar = root.querySelector(".bar");
  bar.style.display = data.bar ? "" : "none";
  if (data.bar) {
    bar.title = data.bar.title;
    bar.replaceChildren(...data.bar.parts.map(([share, color]) => {
      const part = document.createElement("div");
      part.style.cssText = `flex:${share} 1 0;background:${color}`;
      return part;
    }));
  }

  const holder = root.querySelector(".board");
  holder.innerHTML = data.svg;
  holder.style.maxWidth = data.size + "px";
  const svg = holder.querySelector("svg");
  svg.setAttribute("role", "img");
  svg.setAttribute("aria-label", data.label);
  svg.querySelector("desc")?.remove();  // browsers show it as a tooltip

  const squares = {};
  for (const rect of svg.querySelectorAll("rect.square")) {
    const name = [...rect.classList].find((c) => /^[a-h][1-8]$/.test(c));
    if (name) squares[name] = { x: +rect.getAttribute("x"), y: +rect.getAttribute("y") };
  }
  const size = +svg.querySelector("rect.square").getAttribute("width");
  const pieces = {};
  for (const use of svg.querySelectorAll("use")) {
    const at = (use.getAttribute("transform") || "").match(/translate\\(([\\d.]+), ?([\\d.]+)\\)/);
    if (!at) continue;
    const name = Object.keys(squares).find((s) => squares[s].x === +at[1] && squares[s].y === +at[2]);
    if (name) pieces[name] = use;
  }
  const moves = {};  // from -> to -> [uci, ...]; several only when promoting
  for (const uci of data.legal) ((moves[uci.slice(0, 2)] ??= {})[uci.slice(2, 4)] ??= []).push(uci);

  const make = (tag, attrs) => {
    const el = document.createElementNS(NS, tag);
    for (const [k, v] of Object.entries(attrs)) el.setAttribute(k, v);
    return el;
  };
  const place = (name, x, y) => pieces[name].setAttribute("transform", `translate(${x}, ${y})`);
  const box = (name, cls) => make("rect", { ...squares[name], width: size, height: size, class: cls });

  const under = make("g", {}), hints = make("g", {}), hits = make("g", {});
  svg.insertBefore(under, svg.querySelector("use"));
  svg.append(hints, hits);

  let selected = null, drag = null, locked = false;

  const squareAt = (event) => {
    const p = new DOMPoint(event.clientX, event.clientY).matrixTransform(svg.getScreenCTM().inverse());
    const name = Object.keys(squares).find((s) =>
      p.x >= squares[s].x && p.x < squares[s].x + size && p.y >= squares[s].y && p.y < squares[s].y + size);
    return { name, x: p.x, y: p.y };
  };

  const select = (name) => {
    selected = name;
    under.replaceChildren();
    hints.replaceChildren();
    for (const hit of hits.children) hit.classList.toggle("to", !!(name && moves[name][hit.dataset.square]));
    if (!name) return;
    under.append(box(name, "from"));
    for (const to of Object.keys(moves[name])) {
      const { x, y } = squares[to];
      const take = !!pieces[to];
      hints.append(make("circle", {
        cx: x + size / 2, cy: y + size / 2, r: take ? size / 2 - 3 : size / 7, class: take ? "hint take" : "hint",
      }));
    }
  };

  const send = (uci, from, to) => {
    locked = true;  // until Python answers with the new position
    select(null);
    for (const arrow of svg.querySelectorAll(".arrow")) arrow.remove();
    pieces[to]?.remove();
    place(from, squares[to].x, squares[to].y);
    for (const hit of hits.children) hit.classList.remove("can");
    setTriggerValue("move", uci);
  };

  const choose = (from, to) => {
    const options = moves[from][to];
    if (options.length === 1) return send(options[0], from, to);
    place(from, squares[to].x, squares[to].y);
    const menu = document.createElement("div");
    menu.className = "promote";
    menu.setAttribute("role", "dialog");
    menu.setAttribute("aria-label", "Promote to");
    const cancel = () => { menu.remove(); place(from, squares[from].x, squares[from].y); select(null); };
    for (const kind of "qrbn") {
      const uci = options.find((u) => u[4] === kind);
      if (!uci) continue;
      const button = document.createElement("button");
      button.textContent = NAMES[kind];
      button.onclick = (e) => { e.stopPropagation(); menu.remove(); send(uci, from, to); };
      menu.append(button);
    }
    menu.onclick = cancel;
    menu.onkeydown = (e) => { if (e.key === "Escape") cancel(); };
    holder.append(menu);
    setTimeout(() => menu.querySelector("button").focus());  // after the click that opened it has moved the focus
  };

  for (const name of Object.keys(squares)) {
    const hit = box(name, "hit" + (moves[name] ? " can" : ""));
    hit.dataset.square = name;
    hits.append(hit);
  }

  svg.onpointerdown = (event) => {
    if (locked || drag || event.button > 0) return;
    const { name, x, y } = squareAt(event);
    if (selected && name && moves[selected][name]) return choose(selected, name);
    if (!name || !moves[name]) return select(null);
    event.preventDefault();
    drag = { from: name, x, y, moved: false, again: selected === name, id: event.pointerId };
    svg.setPointerCapture(event.pointerId);
    select(name);
  };
  svg.onpointermove = (event) => {
    if (!drag || event.pointerId !== drag.id) return;
    const { name, x, y } = squareAt(event);
    if (!drag.moved) {
      if (Math.hypot(x - drag.x, y - drag.y) < size / 9) return;
      drag.moved = true;
      svg.classList.add("dragging");
      hits.before(pieces[drag.from]);  // draw it above everything else
    }
    place(drag.from, x - size / 2, y - size / 2);
    hints.querySelector(".over")?.remove();
    if (name && moves[drag.from][name]) hints.append(box(name, "over"));
  };
  const drop = (event, cancelled) => {
    if (!drag || event.pointerId !== drag.id) return;
    const { from, moved, again } = drag;
    drag = null;
    svg.classList.remove("dragging");
    hints.querySelector(".over")?.remove();
    if (!moved) { if (again) select(null); return; }  // a click: keep it selected, or let go on the second one
    const { name } = squareAt(event);
    if (!cancelled && name && moves[from][name]) return choose(from, name);
    place(from, squares[from].x, squares[from].y);
  };
  // On a touch screen, moving a piece must not scroll the page. (touch-action alone is not reliable inside an SVG.)
  // pointerdown comes first, so `drag` is already set; a touch anywhere else still scrolls.
  for (const type of ["touchstart", "touchmove"])
    svg.addEventListener(type, (event) => { if (drag && event.cancelable) event.preventDefault(); }, { passive: false });
  // Browsers turn a tap into a click as well, which would land on the promotion menu that the tap just opened.
  svg.addEventListener("touchend", (event) => { if (event.cancelable) event.preventDefault(); }, { passive: false });
  svg.onpointerup = (event) => drop(event, false);
  svg.onpointercancel = (event) => drop(event, true);
}
"""

_component = st.components.v2.component(
    "chess_board",
    html='<div class="wrap"><div class="bar"></div><div class="board"></div></div>',
    css=CSS,
    js=JS,
)


def play_board(
    position: chess.Board,
    *,
    key: str,
    on_move: Callable[[str], None],
    white_below: bool,
    colors: dict[str, str],
    size: int,
    label: str,
    arrow: tuple[str, str] | None = None,
    lastmove: chess.Move | None = None,
    fill: dict[int, str] | None = None,
    bar: dict | None = None,
    playable: bool = True,
) -> None:
    """Draw `position` and call `on_move(uci)` when a legal move is made on it.

    `arrow` is (uci, colour). `bar` is {"title": str, "parts": [(share, colour), ...]}, top to bottom.
    """
    arrows = []
    if arrow:
        move = chess.Move.from_uci(arrow[0])
        arrows.append(chess.svg.Arrow(move.from_square, move.to_square, color=arrow[1]))
    svg = chess.svg.board(
        position,
        orientation=chess.WHITE if white_below else chess.BLACK,
        lastmove=lastmove,
        arrows=arrows,
        fill=fill or {},
        colors=colors,
    )
    turn = f"{key}_turn"  # changes after every move, so the browser redraws even if the position is the same

    def moved() -> None:
        uci = st.session_state[key].move
        if uci:
            st.session_state[turn] = st.session_state.get(turn, 0) + 1
            on_move(uci)

    _component(
        key=key,
        data={
            "svg": svg,
            "legal": [move.uci() for move in position.legal_moves] if playable else [],
            "size": size,
            "label": label,
            "bar": bar,
            "turn": st.session_state.get(turn, 0),
        },
        on_move_change=moved,
    )
