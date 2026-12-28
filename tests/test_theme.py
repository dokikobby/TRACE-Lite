"""The look must stay readable, consistent and safe with text from a user's file."""

import json
import tomllib
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest
from test_app import go, start

from trace_lite.scoring import HIGH, LOW, MEDIUM
from ui import pages, theme

ROOT = Path(__file__).parent.parent
SETTINGS = tomllib.loads((ROOT / ".streamlit" / "config.toml").read_text(encoding="utf-8"))["theme"]


def contrast(first: str, second: str) -> float:
    def light(color):
        parts = [int(color[i:i + 2], 16) / 255 for i in (1, 3, 5)]
        parts = [p / 12.92 if p <= 0.03928 else ((p + 0.055) / 1.055) ** 2.4 for p in parts]
        return 0.2126 * parts[0] + 0.7152 * parts[1] + 0.0722 * parts[2]
    high, low = sorted((light(first), light(second)), reverse=True)
    return (high + 0.05) / (low + 0.05)


def test_settings_and_code_use_the_same_colours():
    assert SETTINGS["backgroundColor"] == theme.BLACK
    assert SETTINGS["secondaryBackgroundColor"] == theme.PANEL
    assert SETTINGS["textColor"] == theme.TEXT
    assert SETTINGS["primaryColor"] == theme.CRIMSON
    assert (SETTINGS["redColor"], SETTINGS["yellowColor"], SETTINGS["greenColor"]) == (
        theme.COLOR[HIGH], theme.COLOR[MEDIUM], theme.COLOR[LOW])


@pytest.mark.parametrize("surface", [theme.BLACK, theme.PANEL, theme.RAISED])
@pytest.mark.parametrize("text", [theme.TEXT, theme.MUTED, *theme.COLOR.values()])
def test_text_is_readable(text, surface):
    assert contrast(text, surface) >= 4.5


def test_button_text_is_readable():
    assert contrast("#ffffff", theme.CRIMSON) >= 4.5


def test_levels_differ_by_shape_not_only_by_colour():
    assert len(set(theme.SHAPE.values())) == len(set(theme.MARK.values())) == 3


def test_text_from_a_file_is_escaped():
    def page():
        import streamlit as st

        from ui import theme

        bad = "<img src=x onerror=alert(1)>"
        theme.header(st.empty(), bad, bad)
        theme.score_head(bad, 80, "высокий")
        theme.facts({bad: bad})

    app = AppTest.from_function(page).run()
    assert not app.exception
    shown = " ".join(block.proto.body for block in app.get("html"))
    assert shown.count("&lt;img src=x") == 5
    assert "<img src=x" not in shown


def test_charts_use_the_font_of_the_page():
    """Newer Streamlit no longer sets it, and the wider default made labels collide."""
    app = go(start(), pages.CASES)
    figure = json.loads(app.get("plotly_chart")[0].proto.spec)
    assert figure["layout"]["font"]["family"] == theme.FONT


def test_long_button_labels_may_wrap():
    assert "white-space: normal !important" in theme.CSS and '[data-testid="stCheckbox"]' in theme.CSS
