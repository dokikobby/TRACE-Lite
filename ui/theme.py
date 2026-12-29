"""The black-and-red look: colours, page styles and small display parts.

Most of the theme is in .streamlit/config.toml. The styles here only cover what
those settings cannot, so the app stays usable if Streamlit changes its markup.
Every value passed to the parts below is escaped: it may come from a user's file.
"""

from __future__ import annotations

from html import escape
from urllib.parse import quote

import streamlit as st

from trace_lite.scoring import HIGH, HIGH_FROM, LOW, MEDIUM, MEDIUM_FROM

BLACK, PANEL, RAISED, LINE = "#000000", "#141414", "#1f1f1f", "#333333"
TEXT, MUTED, QUIET = "#f5f5f5", "#a3a3a3", "#5c5c5c"
FONT = '"Source Sans", "Source Sans Pro", sans-serif'
# Solid crimson is for the main action. Risk uses a lighter red, readable on black.
CRIMSON = "#c8102e"
# Colour, shape and a word always carry the level together, never colour alone.
COLOR = {LOW: "#5fa57f", MEDIUM: "#e5a50a", HIGH: "#ff4d5e"}
SHAPE = {LOW: "circle", MEDIUM: "diamond", HIGH: "square"}
MARK = {LOW: "●", MEDIUM: "◆", HIGH: "■"}
RANGE = {LOW: f"0–{MEDIUM_FROM - 1}", MEDIUM: f"{MEDIUM_FROM}–{HIGH_FROM - 1}", HIGH: f"{HIGH_FROM}–100"}

CSS = f"""<style>
.block-container {{padding: 2.2rem 2.5rem 4rem; max-width: 1560px}}
[data-testid="stHeader"] {{background: transparent}}
/* Holds only a short script, so it must not push the page down for a moment. */
.st-key-top, [data-testid="stLayoutWrapper"]:has(> .st-key-top) {{position: absolute}}
:focus-visible:not(input):not(textarea) {{outline: 2px solid {TEXT} !important; outline-offset: 2px}}
[data-testid="stMetricValue"] {{font-variant-numeric: tabular-nums}}
/* A long value moves to a second line instead of ending in dots. */
[data-testid="stMetricValue"], [data-testid="stMetricValue"] * {{white-space: normal !important; overflow: visible !important}}
/* Newer Streamlit cuts a long button or switch label with dots; here it takes a second line. */
:is([data-testid="stButton"], [data-testid="stDownloadButton"], [data-testid="stCheckbox"]) :is([data-testid="stMarkdownContainer"], p) {{
  white-space: normal !important; overflow: visible !important}}
.st-key-risk_kind button {{padding-left: .6rem !important; padding-right: .6rem !important}}
[data-testid="stSliderThumbValue"] {{color: {TEXT} !important}}

/* Sections as a quiet row of tabs with one crimson line under the open one. */
.st-key-page {{width: 100% !important; border-bottom: 1px solid {LINE}; margin-bottom: .6rem}}
.st-key-page button {{background: transparent !important; border: 0 !important; border-radius: 0 !important;
  color: {MUTED} !important; padding: .55rem 1.1rem .6rem !important; box-shadow: none !important}}
.st-key-page button:hover {{color: {TEXT} !important}}
.st-key-page button[kind$="Active"], .st-key-page button[aria-checked="true"], .st-key-page button[aria-pressed="true"] {{
  color: {TEXT} !important; box-shadow: inset 0 -2px 0 {CRIMSON} !important}}

/* Other switches and filters are neutral, so red keeps its meaning. */
:is(.st-key-risk_kind, .st-key-level_filter) button:is([kind$="Active"], [aria-checked="true"], [aria-pressed="true"]) {{
  background: {LINE} !important; border-color: {QUIET} !important; color: {TEXT} !important}}

/* The open tab is white like the open section; only its line is red. */
[role="tab"][aria-selected="true"], [role="tab"][aria-selected="true"] p {{color: {TEXT} !important}}

/* Every page opens the same way: what it is and what it is for. */
.tl-page h2 {{margin: 0 !important; padding: 0 !important; font-size: 1.6rem; font-weight: 600; color: {TEXT}}}
.tl-page p {{margin: .25rem 0 0 !important; color: {MUTED}; max-width: 52rem; line-height: 1.5}}
.tl-bar {{display: flex; gap: 2px; height: 10px; margin: .2rem 0 1rem}}
.tl-bar i {{display: block; height: 100%; min-width: 4px}}
.tl-levels {{display: grid; grid-template-columns: 1.1rem 1fr max-content; gap: .75rem .8rem; align-items: baseline}}
.tl-levels b {{color: {TEXT}; font-weight: 600}} .tl-levels small {{display: block; color: {MUTED}; font-size: .9rem}}
.tl-levels b.n {{font-size: 1.5rem; text-align: right; font-variant-numeric: tabular-nums}}
.tl-case {{display: grid; grid-template-columns: 3.4rem 1fr; gap: 0 .6rem; align-items: baseline}}
.tl-case b {{color: {TEXT}; font-weight: 600}} .tl-case b.n {{font-size: 1.3rem; font-variant-numeric: tabular-nums; white-space: nowrap}}
.tl-case small {{grid-column: 2; color: {MUTED}; font-size: .9rem}}
.tl-path {{margin: 0 !important; padding: 0 !important; list-style: none; counter-reset: step}}
.tl-path li {{counter-increment: step; position: relative; margin: 0 0 .8rem !important; padding-left: 2.2rem !important; color: {MUTED}}}
.tl-path li::before {{content: counter(step); position: absolute; left: 0; color: {TEXT}; font-weight: 600; font-size: 1.1rem}}
.tl-path b {{color: {TEXT}; font-weight: 600}}

.tl-head {{display: flex; flex-wrap: wrap; align-items: center; gap: .3rem 1rem}}
.tl-brand {{display: flex; align-items: center; gap: .6rem; font-size: 1.5rem; font-weight: 700; color: {TEXT}}}
.tl-brand span {{font-weight: 400; color: {MUTED}}}
.tl-file {{margin-left: auto; text-align: right; color: {MUTED}; font-size: .9rem; overflow-wrap: anywhere}}
.tl-file b {{color: {TEXT}; font-weight: 600}}
.tl-name {{color: {TEXT}; padding-top: .45rem; font-size: 1.3rem; font-weight: 600; overflow-wrap: anywhere}}
.tl-score {{display: flex; flex-wrap: wrap; align-items: baseline; gap: 0 .7rem; margin: .1rem 0 .5rem}}
.tl-score b {{font-size: 2.9rem; line-height: 1.1; font-weight: 600; color: {TEXT}; font-variant-numeric: tabular-nums}}
.tl-score small {{font-size: 1rem; color: {MUTED}}}
.tl-score span {{font-weight: 600}}
.tl-score small, .tl-score span {{white-space: nowrap}}
.tl-scale {{position: relative; display: flex; gap: 2px; height: 8px}}
.tl-scale i {{display: block; height: 100%}}
.tl-scale u {{position: absolute; top: -4px; width: 3px; height: 16px; margin-left: -1.5px; background: {TEXT}}}
.tl-ticks {{position: relative; height: 1.3rem; margin-top: .3rem; color: {MUTED}; font-size: .8rem}}
.tl-ticks span {{position: absolute; transform: translateX(-50%)}}
.tl-ticks span:first-child {{transform: none}} .tl-ticks span:last-child {{transform: translateX(-100%)}}
/* Parts below adapt to the width of their own column, not of the whole window. */
.tl-fit {{container-type: inline-size}}
.tl-facts {{display: grid; grid-template-columns: max-content minmax(0, 1fr); gap: .3rem 1.1rem; margin: .7rem 0 0 !important; padding: 0 !important}}
.tl-facts dt {{margin: 0 !important; color: {MUTED}; font-weight: 400}}
.tl-facts dd {{margin: 0 !important; color: {TEXT}; overflow-wrap: anywhere}}
.tl-pay {{display: flex; align-items: center; justify-content: space-between; gap: .8rem; padding: .7rem .9rem;
  background: {PANEL}; border: 1px solid {LINE}; border-radius: 6px}}
.tl-pay small {{display: block; color: {MUTED}; font-size: .8rem}}
.tl-pay b {{color: {TEXT}; font-weight: 600; overflow-wrap: anywhere}}
.tl-pay i {{color: {TEXT}; font-style: normal; text-align: center; line-height: 1.3; white-space: nowrap}}
.tl-title {{font-size: 2.6rem; line-height: 1.15; font-weight: 600; color: {TEXT}; margin: 1.5rem 0 .8rem}}
.tl-lead {{color: {MUTED}; font-size: 1.1rem; line-height: 1.6; max-width: 34rem}}
.tl-key {{display: grid; grid-template-columns: 1.4rem max-content 1fr; gap: 1rem .9rem; margin-top: 1rem}}
.tl-key b {{color: {TEXT}; font-weight: 600}} .tl-key span {{color: {MUTED}}}
.tl-steps {{display: grid; grid-template-columns: max-content 1fr; gap: .45rem .9rem; margin: 0}}
.tl-steps b {{color: {TEXT}; font-weight: 600; text-align: right; font-variant-numeric: tabular-nums}}
.tl-steps span {{color: {MUTED}; overflow-wrap: anywhere}}
.tl-steps b.sum, .tl-steps span.sum {{color: {TEXT}; border-top: 1px solid {LINE}; padding-top: .45rem}}
.tl-next {{padding-top: .8rem; border-top: 1px solid {LINE}}}
.tl-next h5 {{margin: 0 0 .2rem !important; padding: 0 !important; font-size: 1.15rem; font-weight: 600; color: {TEXT}}}
.tl-next p {{margin: 0 0 .9rem !important; color: {TEXT}; overflow-wrap: anywhere}}
.tl-next p:last-child {{margin-bottom: 0 !important}}
.tl-next small {{display: block; margin-top: .2rem; font-size: .85rem; color: {MUTED}}}
/* Written by a person: a dashed frame, never a risk colour. */
.tl-review {{margin: .1rem 0 .3rem; padding: .55rem .8rem; border: 1px dashed {QUIET}; border-radius: 6px}}
.tl-review b {{color: {TEXT}; font-weight: 600}}
.tl-review small {{display: block; color: {MUTED}; font-size: .85rem}}
.tl-review p {{margin: .35rem 0 0 !important; color: {TEXT}; white-space: pre-wrap; overflow-wrap: anywhere}}
.tl-review-line {{color: {MUTED}; font-size: .9rem; overflow-wrap: anywhere}}
.tl-review-line b {{color: {TEXT}; font-weight: 600}}
@container (max-width: 26rem) {{
  .tl-key {{grid-template-columns: 1.4rem 1fr; gap: .2rem .6rem}}
  .tl-key span:nth-child(3n) {{grid-column: 2; margin-bottom: .7rem}}
}}
@container (max-width: 21rem) {{
  .tl-facts {{grid-template-columns: fit-content(48%) minmax(0, 1fr); column-gap: .9rem}}
}}
@container (max-width: 14.5rem) {{
  .tl-pay {{flex-direction: column; align-items: flex-start; gap: .4rem}}
  .tl-pay br {{display: none}}
  .tl-facts {{grid-template-columns: minmax(0, 1fr); gap: 0}}
  .tl-facts dd {{margin-bottom: .5rem !important}}
}}
@media (max-width: 1150px) {{[data-testid="stMetricValue"] {{font-size: 1.7rem}}}}
@media (max-width: 640px) {{
  .block-container {{padding: 2.2rem 1rem 3rem}}
  .tl-file {{margin-left: 0; text-align: left}}
}}
</style>"""

# Streamlit removes inline SVG, so the logo goes in as an image.
LOGO = "data:image/svg+xml," + quote(
    f'<svg xmlns="http://www.w3.org/2000/svg" width="30" height="18" viewBox="0 0 30 18">'
    f'<path d="M4 14 L15 4 L26 14" fill="none" stroke="{CRIMSON}" stroke-width="2.5"/>'
    f'<rect x="1" y="11" width="6" height="6" fill="{TEXT}"/><rect x="12" y="1" width="6" height="6" fill="{CRIMSON}"/>'
    f'<rect x="23" y="11" width="6" height="6" fill="{TEXT}"/></svg>'
)


def apply() -> None:
    st.markdown(CSS, unsafe_allow_html=True)  # fixed text only, nothing from a file


def header(place, name: str = "", details: str = "") -> None:
    more = f"<br>{escape(details)}" if details else ""
    file = f'<div class="tl-file"><b>{escape(name)}</b>{more}</div>' if name else ""
    place.html(f'<div class="tl-head"><div class="tl-brand"><img src="{LOGO}" width="30" height="18" alt=""><div>TRACE <span>Lite</span></div></div>{file}</div>')


def page(title: str, lead: str) -> None:
    st.html(f'<div class="tl-page"><h2>{escape(title)}</h2><p>{escape(lead)}</p></div>')


def score_head(name: str, value: int, level: str) -> None:
    """The score, its level in words, and where it sits between the two limits."""
    parts = [(LOW, MEDIUM_FROM), (MEDIUM, HIGH_FROM - MEDIUM_FROM), (HIGH, 100 - HIGH_FROM)]
    zones = "".join(
        f'<i style="width:{width}%;background:{COLOR[zone] if zone == level else LINE}"></i>' for zone, width in parts
    )
    ticks = "".join(f'<span style="left:{n}%">{n}</span>' for n in (0, MEDIUM_FROM, HIGH_FROM, 100))
    st.html(
        f'<div class="tl-name">{escape(name)}</div>'
        f'<div class="tl-score"><b>{value}</b><small>из 100</small>'
        f'<span style="color:{COLOR[level]}">{MARK[level]} {level} риск</span></div>'
        f'<div class="tl-scale">{zones}<u style="left:{value}%"></u></div><div class="tl-ticks">{ticks}</div>'
    )


def facts(items: dict[str, str]) -> None:
    rows = "".join(f"<dt>{escape(k)}</dt><dd>{escape(v)}</dd>" for k, v in items.items())
    st.html(f'<div class="tl-fit"><dl class="tl-facts">{rows}</dl></div>')


def steps(items: list[tuple[int, str]], total: int) -> None:
    """How a score adds up, one line for each step."""
    rows = "".join(
        f"<b>{'' if n == 0 else '+' if change >= 0 else '−'}{abs(change)}</b><span>{escape(text)}</span>"
        for n, (change, text) in enumerate(items)
    )
    st.html(f'<div class="tl-steps">{rows}<b class="sum">{total}</b><span class="sum">Итоговая оценка</span></div>')


def path(items: list[tuple[str, str]]) -> None:
    """Steps that really happen one after another."""
    rows = "".join(f"<li><b>{escape(name)}</b> {escape(text)}</li>" for name, text in items)
    st.html(f'<ol class="tl-path">{rows}</ol>')


def case_line(score: int, level: str, title: str, details: str) -> None:
    st.html(
        f'<div class="tl-case"><b class="n"><span style="color:{COLOR[level]};font-size:.8em">{MARK[level]}</span> {score}</b>'
        f"<b>{escape(title)}</b><small>{escape(details)}</small></div>"
    )


def next_step(innocent: str, guess: str, check: str) -> None:
    """A guess and a suggestion, set apart from what was calculated."""
    st.html(
        f'<div class="tl-next"><h5>Возможное обычное объяснение</h5><p>{escape(innocent)}<small>{escape(guess)}</small></p>'
        f"<h5>Что проверить дальше</h5><p>{escape(check)}</p></div>"
    )


def review(status: str, details: str, comment: str) -> None:
    """One entry written by an analyst."""
    text = f"<p>{escape(comment)}</p>" if comment else ""
    st.html(f'<div class="tl-review"><b>{escape(status)}</b><small>{escape(details)}</small>{text}</div>')


def review_line(name: str, status: str) -> None:
    st.html(f'<div class="tl-review-line"><b>{escape(name)}</b> {escape(status)}</div>')


def transfer(sender: str, receiver: str, amount: str) -> None:
    """Who paid whom, in words as well as with an arrow."""
    st.html(
        f'<div class="tl-fit"><div class="tl-pay"><div><small>Отправил деньги</small><b>{escape(sender)}</b></div>'
        f'<i>{escape(amount)} <br>⟶</i><div><small>Получил деньги</small><b>{escape(receiver)}</b></div></div></div>'
    )


MEANING = {
    HIGH: "Есть сильный признак. Проверьте в первую очередь.",
    MEDIUM: "Есть необычное, но этого мало. Стоит посмотреть.",
    LOW: "Заметных признаков риска нет.",
}


def distribution(counts: dict[str, int]) -> None:
    """How many of each level there are, to scale, and what the level means."""
    bar = "".join(f'<i style="flex:{counts[x]} 0 0;background:{COLOR[x]}"></i>' for x in MEANING if counts[x])
    rows = "".join(
        f'<span style="color:{COLOR[x]}">{MARK[x]}</span><div><b>{x}, {RANGE[x]}</b><small>{MEANING[x]}</small></div>'
        f'<b class="n">{counts[x]}</b>' for x in MEANING
    )
    st.html(f'<div class="tl-bar">{bar}</div><div class="tl-levels">{rows}</div>')


def level_key() -> None:
    rows = "".join(
        f'<span style="color:{COLOR[x]}">{MARK[x]}</span><b>{x}, {RANGE[x]}</b><span>{MEANING[x]}</span>' for x in MEANING
    )
    st.html(f'<div class="tl-name">Как читать оценку</div><div class="tl-fit"><div class="tl-key">{rows}</div></div>')
