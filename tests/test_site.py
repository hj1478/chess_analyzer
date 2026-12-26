import json

import altair as alt
import pandas as pd
import pytest

import build_site
from page import Page, markdown, packed


def test_every_number_up_to_100_then_tens_then_all():
    assert build_site.sizes(5) == [1, 2, 3, 4, 5]
    assert build_site.sizes(100) == list(range(1, 101))
    assert build_site.sizes(101) == [*range(1, 101), 101]
    assert build_site.sizes(738)[-4:] == [710, 720, 730, 738]
    assert build_site.sizes(120) == [*range(1, 101), 110, 120]


def test_text_is_escaped_unless_html_is_asked_for():
    assert "<b>" not in markdown("<b>x</b>")
    assert "<b>x</b>" in markdown("<b>x</b>", raw=True)
    page = Page()
    page.subheader("a < b")
    page.dataframe(pd.DataFrame({"name": ["<script>"], "n": [2]}))
    assert "<script>" not in page.html() and "a &lt; b" in page.html()


def test_writes_land_in_the_open_block():
    page = Page()
    left, right = page.columns(2)
    right.markdown("second")
    with left:
        page.markdown("first")
        with page.expander("more"):
            page.markdown("inside")
    page.markdown("after")
    text = page.html()
    order = [text.index(word) for word in ("first", "more", "inside", "</details>", "second", "after")]
    assert order == sorted(order)


def test_controls_answer_with_the_picked_option():
    page = Page({"kind": 1})
    assert page.segmented_control("Type", ["All", "blitz"], default="All") == "blitz"
    assert page.options == {"kind": ["All", "blitz"]}
    assert 'data-index="1" aria-pressed="true"' in page.html()


def test_an_unknown_call_fails_the_build():
    with pytest.raises(AttributeError):
        Page().balloons()


def test_charts_keep_only_the_columns_they_use():
    data = pd.DataFrame({"x": [1, 2], "y": [3.14159, 4.0], "kind": ["a", "a"], "secret": ["p", "q"]})
    page = Page()
    page.altair_chart(alt.Chart(data).mark_line().encode(x="x:Q", y="y:Q", color="kind:N"))
    (stored,) = page.charts[0]["datasets"].values()
    assert stored == {"n": 2, "columns": {"x": [1, 2], "y": [3.14, 4.0], "kind": "a"}}
    assert "secret" not in json.dumps(page.charts)
    assert packed({"mark": "bar"}) == {"mark": "bar", "datasets": {}}
