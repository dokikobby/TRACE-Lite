"""Draw a transaction network with Plotly. No analysis happens here."""

from __future__ import annotations

import html
import math
from collections import defaultdict

import numpy as np
import plotly.graph_objects as go

from trace_lite.model import ROLE_LABELS, Transaction, money, transfers
from trace_lite.pipeline import Analysis
from trace_lite.scoring import HIGH, LOW, MEDIUM

from . import theme
from .network import ACCOUNT, PAIR

SCALE = (150, 56)  # about how many pixels one unit takes, to keep arrows off accounts
CLEARANCE = 24


def flow_positions(transactions: list[Transaction]) -> dict[str, tuple[float, float]]:
    """Left to right in the order money moved."""
    column: dict[str, int] = {}
    for tx in transactions:
        column.setdefault(tx.sender, 0)
        column.setdefault(tx.receiver, column[tx.sender] + 1)
    rows = defaultdict(list)
    for account, x in column.items():
        rows[x].append(account)
    return {
        account: (float(x), (len(accounts) - 1) / 2 - n + (0.12 if x % 2 else 0.0))
        for x, accounts in rows.items()
        for n, account in enumerate(accounts)
    }


def cycle_positions(
    transactions: list[Transaction], ring: list[str]
) -> dict[str, tuple[float, float]]:
    """The loop as a circle, everything else fanned out beside its origin."""
    points = {
        account: (math.cos(math.pi - 2 * math.pi * n / len(ring)),
                  math.sin(math.pi - 2 * math.pi * n / len(ring)))
        for n, account in enumerate(ring)
    }
    rest = [a for t in transactions for a in (t.sender, t.receiver) if a not in points]
    rest = list(dict.fromkeys(rest))
    for n, account in enumerate(rest):
        points[account] = (-2.3, (len(rest) - 1) / 2 * 0.55 - n * 0.55)
    return points


def case_positions(case) -> dict[str, tuple[float, float]]:
    for finding in case.findings:
        if finding.rule_id == "cycle":
            ids = set(finding.tx_reasons)
            ring = [t.sender for t in case.transactions if t.id in ids]
            return cycle_positions(list(case.transactions), ring)
    return flow_positions(list(case.transactions))


def curve(start, end, bend: float, points: int = 61) -> list[tuple[float, float]]:
    """Points from start to end. `bend` moves the middle aside, as a share of the length."""
    ax, ay = start[0] * SCALE[0], start[1] * SCALE[1]
    bx, by = end[0] * SCALE[0], end[1] * SCALE[1]
    found = []
    for n in range(points):
        t = n / (points - 1)
        aside = bend * 4 * t * (1 - t)
        found.append(((ax + (bx - ax) * t - (by - ay) * aside) / SCALE[0],
                      (ay + (by - ay) * t + (bx - ax) * aside) / SCALE[1]))
    return found


def bends(pairs, positions) -> dict[tuple[str, str], float]:
    """Which arrows must curve: two-way pairs, and any that would cross another account."""
    names = list(positions)
    spots = np.array([positions[a] for a in names]) * SCALE
    found = {}
    for sender, receiver in pairs:
        others = spots[[a not in (sender, receiver) for a in names]]

        def gap(bend):
            line = np.array(curve(positions[sender], positions[receiver], bend, 41)) * SCALE
            return np.hypot(*(line[:, None] - others[None]).T).min() if len(others) else math.inf

        # In a two-way pair both arrows bend to their own left, so they separate.
        options = (0.12, 0.2, 0.3) if (receiver, sender) in pairs else (0.0, 0.15, -0.15, 0.25, -0.25, 0.4, -0.4)
        gaps = []
        for bend in options:
            gaps.append(gap(bend))
            if gaps[-1] >= CLEARANCE:
                break
        best = max(range(len(gaps)), key=lambda n: min(gaps[n], CLEARANCE))
        found[sender, receiver] = options[best]
    return found


def free_spot(line, label: str, taken: list) -> tuple[float, float] | None:
    """Where on the arrow a label covers no other label. Remembers the place it gives."""
    half = len(label) * 3.6 + 4
    for share in (0.5, 0.38, 0.62, 0.28, 0.72):
        x, y = line[round(share * (len(line) - 1))]
        px, py = x * SCALE[0], y * SCALE[1]
        if all(abs(px - a) > half + other or abs(py - b) > 18 for a, b, other in taken):
            taken.append((px, py, half))
            return x, y
    return None


def network_figure(
    analysis: Analysis,
    transactions: list[Transaction],
    positions: dict[str, tuple[float, float]],
    *,
    focus: str | None = None,
    visible: set[str] | None = None,
    roles: dict[str, tuple[str, ...]] | None = None,
    label_amounts: bool = False,
    height: int = 520,
    clickable: bool = False,
    pick: tuple | None = None,
) -> go.Figure:
    """`visible` limits which transfers are drawn strongly; others are faded.

    `clickable` makes accounts and arrows report clicks, `pick` marks the
    selected one. The cases page uses neither.
    """
    fig = go.Figure()
    pairs: dict[tuple[str, str], list[Transaction]] = defaultdict(list)
    for tx in transactions:
        if tx.sender != tx.receiver:
            pairs[tx.sender, tx.receiver].append(tx)

    bend = bends(pairs, positions) if clickable else {}
    hover_x, hover_y, hover_text, hover_data = [], [], [], []
    labels: list[tuple[float, float, float]] = []
    for (sender, receiver), txs in pairs.items():
        shown = [t for t in txs if visible is None or t.id in visible]
        top = max((analysis.transactions[t.id] for t in shown or txs), key=lambda s: s.value)
        color = theme.LINE if not shown else (theme.QUIET if top.level == LOW else theme.COLOR[top.level])
        (x0, y0), (x1, y1) = positions[sender], positions[receiver]
        width = 1.2 if top.level == LOW or not shown else 2.4
        line = curve((x0, y0), (x1, y1), bend.get((sender, receiver), 0))
        if pick == (PAIR, sender, receiver):  # a white edge around the selected arrow
            fig.add_trace(go.Scatter(x=[p[0] for p in line], y=[p[1] for p in line], mode="lines", hoverinfo="skip",
                                     showlegend=False, line=dict(color=theme.TEXT, width=width + 5)))
        tail, gap = (x0, y0), 11
        if bend.get((sender, receiver)):  # the curve is a line, only its end is an arrow
            last = next(n for n in range(len(line) - 2, -1, -1) if n == 0 or math.hypot(
                (line[n][0] - x1) * SCALE[0], (line[n][1] - y1) * SCALE[1]) >= 45)
            tail, gap = line[last], 0
            fig.add_trace(go.Scatter(x=[p[0] for p in line[:last + 2]], y=[p[1] for p in line[:last + 2]], mode="lines",
                                     hoverinfo="skip", showlegend=False, line=dict(color=color, width=width)))
        fig.add_annotation(
            x=x1, y=y1, ax=tail[0], ay=tail[1], xref="x", yref="y", axref="x", ayref="y",
            showarrow=True, arrowhead=2, arrowsize=1.1, arrowcolor=color,
            arrowwidth=width, standoff=13, startstandoff=gap, text="",
        )
        mx, my = x0 + (x1 - x0) * 0.5, y0 + (y1 - y0) * 0.5
        if bend.get((sender, receiver)):
            mx, my = line[len(line) // 2]
        lines = [
            f"{t.id}: {money(t.amount)}, {t.ts:%d.%m %H:%M}, оценка {analysis.transactions[t.id].value}"
            for t in txs[:8]
        ]
        if len(txs) > 8:
            lines.append(f"и ещё {len(txs) - 8}")
        # Several points along a clickable arrow, so it can be hit anywhere but its ends.
        for x, y in line[15:-14:5] if clickable else [(mx, my)]:
            hover_x.append(x)
            hover_y.append(y)
            hover_text.append(html.escape(f"{sender} → {receiver}") + "<br>" + "<br>".join(map(html.escape, lines)))
            hover_data.append([PAIR, sender, receiver])
        if label_amounts and shown:
            count = f"{len(shown)} × ≈ " if len(shown) > 1 else ""
            label = count + money(shown[-1].amount)
            if clickable and len(shown) > 1:  # amounts may differ here, so show their sum
                label = f"{transfers(len(shown))}, {money(sum(t.amount for t in shown))}"
            if clickable:
                spot = free_spot(line, label, labels)
                if spot is None:  # better none than two amounts on top of each other
                    continue
                mx, my = spot
            fig.add_annotation(
                x=mx, y=my, text=label, showarrow=False, yshift=16 if pick == (PAIR, sender, receiver) else 11,
                font=dict(size=12, color=theme.TEXT), bgcolor="rgba(0,0,0,0.85)",
            )
    fig.add_trace(
        go.Scatter(
            x=hover_x, y=hover_y, mode="markers", marker=dict(size=16, color="rgba(0,0,0,0)"),
            hovertext=hover_text, hoverinfo="text", showlegend=False,
            customdata=hover_data if clickable else None,
        )
    )
    if pick and pick[0] == ACCOUNT:  # a ring around the selected account
        x, y = positions[pick[1]]
        fig.add_trace(go.Scatter(x=[x], y=[y], mode="markers", hoverinfo="skip", showlegend=False,
                                 marker=dict(size=38, symbol="circle-open", color=theme.TEXT, line=dict(width=2.5))))

    active = {a for t in transactions if visible is None or t.id in visible for a in (t.sender, t.receiver)}
    # Labels go outward, so arrows between accounts do not cross them.
    middle = sum(y for _, y in positions.values()) / max(1, len(positions))
    for name in (LOW, MEDIUM, HIGH):
        color, symbol = theme.COLOR[name], theme.SHAPE[name]
        nodes = [a for a in positions if analysis.accounts[a].level == name]
        if not nodes:  # keep all three levels in the legend
            fig.add_trace(go.Scatter(x=[None], y=[None], mode="markers", name=f"{name} риск",
                                     showlegend=False if clickable else None, marker=dict(size=14, color=color, symbol=symbol)))
            continue
        texts = []
        for account in nodes:
            score = analysis.accounts[account]
            role = ", ".join(ROLE_LABELS[r] for r in (roles or {}).get(account, ()))
            parts = [f"{account}: {score.value} из 100, риск {name}", role, *score.reasons]
            texts.append("<br>".join(html.escape(_wrap(p)).replace("\n", "<br>") for p in parts if p))
        fig.add_trace(
            go.Scatter(
                x=[positions[a][0] for a in nodes], y=[positions[a][1] for a in nodes],
                mode="markers+text", name=f"{name} риск",
                text=[f"{html.escape(a)}<br>{analysis.accounts[a].value}" for a in nodes],
                textposition=["top center" if positions[a][1] > middle + 0.3 else "bottom center" for a in nodes],
                textfont=dict(size=12, color=theme.TEXT),
                hovertext=texts, hoverinfo="text", customdata=nodes,
                marker=dict(
                    size=[24 if a == focus else 17 for a in nodes], color=color, symbol=symbol,
                    opacity=[1.0 if a in active or a == focus else 0.3 for a in nodes],
                    line=dict(width=[3 if a == focus else 1.5 for a in nodes],
                              color=[theme.TEXT if a == focus else theme.BLACK for a in nodes]),
                ),
            )
        )
        if clickable:
            fig.data[-1].update(
                showlegend=False,
                marker_opacity=[1.0 if a in active or a == focus else 0.45 for a in nodes],
                customdata=[[ACCOUNT, a] for a in nodes],
                textfont=dict(color=[theme.TEXT if a in active or a == focus else theme.MUTED for a in nodes]),
            )
    if clickable:
        for name in (LOW, MEDIUM, HIGH):  # the legend must not fade together with the accounts
            fig.add_trace(go.Scatter(x=[None], y=[None], mode="markers", name=f"{name} риск", hoverinfo="skip",
                                     marker=dict(size=14, color=theme.COLOR[name], symbol=theme.SHAPE[name])))
        # Plotly would dim everything that was not clicked; the highlight is ours.
        keep = dict(marker=dict(opacity=1), textfont=dict(color=theme.TEXT))
        for trace in fig.data:
            if trace.customdata is not None:
                trace.update(selected=keep, unselected=keep)
        fig.update_layout(clickmode="event+select", hoverdistance=16, legend=dict(itemclick=False, itemdoubleclick=False))
    xs, ys = [p[0] for p in positions.values()], [p[1] for p in positions.values()]
    pad_x = max(0.35, (max(xs) - min(xs)) * 0.1)
    pad_y = max(0.6, (max(ys) - min(ys)) * 0.14)
    if focus and focus in positions and max(ys) - min(ys) < 3:
        pad_y = min(pad_y, 0.6)
    if clickable:
        pad_y = 1.0
    fig.update_layout(
        height=height, margin=dict(l=0, r=0, t=30, b=0), plot_bgcolor=theme.BLACK, paper_bgcolor=theme.BLACK,
        font=dict(family=theme.FONT),  # newer Streamlit does not pass its font to charts
        legend=dict(orientation="h", y=1.07, x=0, font=dict(color=theme.TEXT, size=13)),
        hoverlabel=dict(bgcolor=theme.RAISED, bordercolor=theme.QUIET, font=dict(color=theme.TEXT, size=13), align="left"), dragmode="pan",
        xaxis=dict(visible=False, range=[min(xs) - pad_x, max(xs) + pad_x]),
        yaxis=dict(visible=False, range=[min(ys) - pad_y, max(ys) + pad_y]),
    )
    return fig


def _wrap(text: str, width: int = 70) -> str:
    lines, current = [], ""
    for word in text.split(" "):
        if current and len(current) + len(word) + 1 > width:
            lines.append(current)
            current = word
        else:
            current = f"{current} {word}".strip()
    return "\n".join([*lines, current])
