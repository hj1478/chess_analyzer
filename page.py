"""A stand-in for Streamlit that writes HTML, so app.py's tabs can be saved as plain web pages.

It knows only the calls those tabs make; anything else fails the build with an
AttributeError rather than going missing from the site. Interactive parts become
elements with data- attributes that web/site.js brings to life.
"""

from __future__ import annotations

import html
import json
from collections.abc import Iterable

import pandas as pd
import streamlit
from markdown_it import MarkdownIt

_SAFE = MarkdownIt("commonmark", {"html": False}).enable("table")
_RAW = MarkdownIt("commonmark", {"html": True}).enable("table")


def markdown(text: str, raw: bool = False, inline: bool = False) -> str:
    md = _RAW if raw else _SAFE
    out = md.renderInline(text) if inline else md.render(text)
    return out.strip().replace("<a href=", '<a target="_blank" rel="noopener" href=')


def rounded(value):
    """Shorten the numbers in a chart's data; nobody can see the eighth decimal."""
    if isinstance(value, float):
        return round(value, 2)
    if isinstance(value, dict):
        return {k: rounded(v) for k, v in value.items()}
    if isinstance(value, list):
        return [rounded(v) for v in value]
    return value


def packed(spec: dict) -> dict:
    """Store a chart's data by column, without the columns it never uses. site.js unpacks it.

    A column that is the same all the way down is stored once: {"n": 3, "columns": {"x": [1, 2, 3], "series": "all"}}.
    """
    shape = json.dumps({k: v for k, v in spec.items() if k != "datasets"})
    datasets = {}
    for name, rows in spec.get("datasets", {}).items():
        columns = {}
        for key in rows[0] if rows else ():
            if json.dumps(key)[1:-1] in shape:
                values = [row[key] for row in rows]
                columns[key] = values[0] if all(v == values[0] for v in values) else values
        datasets[name] = {"n": len(rows), "columns": columns}
    return {**spec, "datasets": datasets}


class Block:
    """A place to write to: the page, a column, a card or an expander."""

    def __init__(self, page: Page, before: str = "", after: str = "") -> None:
        self.page, self.before, self.after = page, before, after
        self.parts: list[str | Block] = []

    def __enter__(self) -> Block:
        self.page.open.append(self)
        return self

    def __exit__(self, *exc: object) -> None:
        self.page.open.pop()

    def html(self) -> str:
        inner = "".join(part if isinstance(part, str) else part.html() for part in self.parts)
        return self.before + inner + self.after

    def add(self, part: str | Block) -> str | Block:
        self.parts.append(part)
        return part

    # ---- text
    def markdown(self, text: str, unsafe_allow_html: bool = False) -> None:
        self.add(f'<div class="md">{markdown(text, raw=unsafe_allow_html)}</div>')

    def subheader(self, text: str) -> None:
        self.add(f"<h2>{html.escape(text)}</h2>")

    def caption(self, text: str) -> None:
        self.add(f'<div class="caption">{markdown(text)}</div>')

    def info(self, text: str, icon: str | None = None) -> None:
        self.add(f'<div class="note info">{markdown(text)}</div>')

    def metric(self, label: str, value: str, delta: str = "", border: bool = False, **_: object) -> None:
        note = f'<div class="delta">{html.escape(delta)}</div>' if delta else ""
        self.add(
            f'<div class="metric{" card" if border else ""}"><div class="label">{html.escape(label)}</div>'
            f'<div class="value">{html.escape(value)}</div>{note}</div>'
        )

    # ---- layout
    def columns(self, spec: int | Iterable[float], **_: object) -> list[Block]:
        widths = [1] * spec if isinstance(spec, int) else list(spec)
        kind = "cols tiles" if len(widths) > 2 and isinstance(spec, int) else "cols"
        row = self.add(Block(self.page, f'<div class="{kind}">', "</div>"))
        made = [Block(self.page, f'<div style="flex:{w:g} 1 0">', "</div>") for w in widths]
        row.parts += made
        return made

    def container(self, border: bool = False) -> Block:
        return self.add(Block(self.page, f'<div class="{"card" if border else ""}">', "</div>"))

    def expander(self, label: str) -> Block:
        return self.add(Block(self.page, f"<details><summary>{html.escape(label)}</summary><div>", "</div></details>"))

    # ---- data
    def altair_chart(self, chart, width: str = "stretch") -> None:
        spec = rounded(chart.to_dict())
        height = spec.get("height", 240)
        spec["width"] = "container"
        self.page.charts.append(packed(spec))
        # Hold the chart's place, so nothing jumps when it is drawn. (A height in steps depends on the data.)
        hold = height + 60 if isinstance(height, (int, float)) else 120
        self.add(f'<div class="chart" data-chart="{len(self.page.charts) - 1}" style="min-height:{hold:g}px"></div>')

    def dataframe(self, data: pd.DataFrame, column_config: dict | None = None, **_: object) -> None:
        config = column_config or {}
        heads, rows = [], []
        for name in data.columns:
            c = config.get(name) or {}
            numeric = pd.api.types.is_numeric_dtype(data[name])
            tip = f' title="{html.escape(c["help"])}"' if c.get("help") else ""
            heads.append(
                f'<th{" class=num" if numeric else ""}{tip}><button type="button">'
                f"{html.escape(str(c.get('label') or name))}</button></th>"
            )
        for values in data.itertuples(index=False):
            rows.append("<tr>" + "".join(self._cell(v, config.get(n) or {}) for n, v in zip(data.columns, values)))
        self.add(
            f'<div class="table"><table><thead><tr>{"".join(heads)}</tr></thead><tbody>{"".join(rows)}</tbody></table></div>'
        )

    @staticmethod
    def _cell(value: object, config: dict) -> str:
        kind = config.get("type_config") or {}
        if value is None or (isinstance(value, float) and pd.isna(value)):
            return "<td>"
        if kind.get("type") == "link":
            text = html.escape(kind.get("display_text") or str(value))
            return f'<td><a target="_blank" rel="noopener" href="{html.escape(str(value))}">{text}</a>'
        if isinstance(value, str):
            return f"<td>{html.escape(value)}"
        text = html.escape(kind["format"] % value if kind.get("format") else f"{value:,}")
        if kind.get("type") == "progress":
            low, high = kind["min_value"], kind["max_value"]
            share = max(0, min(100, 100 * (value - low) / (high - low)))
            text = f'<span class="meter"><i style="width:{share:.0f}%"></i></span>{text}'
        return f'<td class=num data-v="{value:g}">{text}'

    # ---- controls
    def button(self, label: str, args: tuple = (), **_: object) -> None:
        """Every button in the saved parts jumps to a position of the game."""
        self.add(f'<button type="button" class="button" data-ply="{args[0]}">{html.escape(label)}</button>')

    def segmented_control(self, label: str, options: list[str], **_: object) -> str:
        return self._choice("kind", options, label)

    def pills(self, label: str, options: list[str], **_: object) -> str:
        return self._choice("lesson", options, "")

    def _choice(self, name: str, options: list[str], label: str) -> str:
        self.page.options[name] = options
        picked = options[self.page.picks.get(name, 0)]
        buttons = "".join(
            f'<button type="button" data-pick="{name}" data-index="{i}" aria-pressed="{str(o == picked).lower()}">'
            f"{html.escape(o)}</button>"
            for i, o in enumerate(options)
        )
        title = f'<div class="label">{html.escape(label)}</div>' if label else ""
        self.add(f'{title}<div class="{name}s" role="group" aria-label="{html.escape(label or name)}">{buttons}</div>')
        return picked


class Page(Block):
    """Takes the place of the `st` module in app.py. `picks` answers its controls: {"kind": 1} is the second one."""

    column_config = streamlit.column_config

    def __init__(self, picks: dict[str, int] | None = None) -> None:
        super().__init__(self)
        self.open: list[Block] = []
        self.picks = picks or {}
        self.options: dict[str, list[str]] = {}
        self.charts: list[dict] = []
        self.practice: list[dict] = []

    def add(self, part: str | Block) -> str | Block:
        """st.something writes to the innermost open `with` block."""
        if self.open:
            return self.open[-1].add(part)
        return super().add(part)

    def result(self) -> dict:
        out = {"html": self.html()}
        if self.charts:
            out["charts"] = self.charts
        if self.practice:
            out["practice"] = self.practice
        return out
