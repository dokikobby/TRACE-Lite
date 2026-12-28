"""What the graph page shows: which accounts, which transfers, what is highlighted.

Nothing here is estimated. Every arrow is one or more rows of the file, and
every highlighted path is a case the analysis has already found.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass

import networkx as nx

from trace_lite.graph import build_graph
from trace_lite.model import Transaction
from trace_lite.pipeline import Analysis
from trace_lite.scoring import LOW

MAX_STEPS = 6  # transfers with medium and high risk
MAX_STEPS_ALL = 2  # ordinary transfers link almost every account by step 3
MAX_NODES = 40
CROWDED = 17  # accounts in one column before it turns into a zigzag
SPARE_ROWS = 3

ACCOUNT, PAIR = "account", "pair"  # a selection is (ACCOUNT, id) or (PAIR, sender, receiver)


@dataclass(frozen=True)
class View:
    """The network at one position of the slider."""

    levels: dict[str, int]  # shown account -> steps from the anchor
    transactions: tuple[Transaction, ...]
    more_accounts: int  # connected, but further than this step
    more_transactions: int
    crowded_out: int  # near enough, but over MAX_NODES


@dataclass(frozen=True)
class Network:
    """Everything connected to the anchor account, in either direction.

    A transfer belongs to the step that shows the transfers of accounts found
    one step earlier. So step 1 holds only the anchor's own transfers, and
    every step contains the one before it.
    """

    anchor: str
    levels: dict[str, int]
    transactions: tuple[Transaction, ...]
    only_risky: bool
    limit: int

    def step_of(self, tx: Transaction) -> int:
        return min(self.levels[tx.sender], self.levels[tx.receiver]) + 1

    @property
    def reach(self) -> int:
        """Steps needed to show all of it, even if that is over the limit."""
        return max((self.step_of(t) for t in self.transactions), default=0)

    @property
    def steps(self) -> int:
        return min(self.limit, self.reach)

    def at(self, step: int, scores: dict) -> View:
        near = [a for a, level in self.levels.items() if level <= step]
        # Closest first, so no shown account loses the account that leads to it.
        near.sort(key=lambda a: (self.levels[a], -scores[a].value, a))
        levels = {a: self.levels[a] for a in near[:MAX_NODES]}
        reached = [t for t in self.transactions if self.step_of(t) <= step]
        return View(
            levels,
            tuple(t for t in reached if t.sender in levels and t.receiver in levels),
            len(self.levels) - len(near),
            len(self.transactions) - len(reached),
            len(near) - len(levels),
        )


def build_network(analysis: Analysis, anchor: str, ordinary: bool) -> Network:
    """Risky transfers only, unless asked otherwise or the anchor has none."""
    txs = [t for t in analysis.context.txs if t.sender != t.receiver]
    risky = [t for t in txs if analysis.transactions[t.id].level != LOW]
    only_risky = not ordinary and any(anchor in (t.sender, t.receiver) for t in risky)
    graph = build_graph(risky if only_risky else txs)
    levels = {anchor: 0}
    if anchor in graph:
        levels = dict(nx.single_source_shortest_path_length(graph.to_undirected(as_view=True), anchor))
    return Network(
        anchor, levels,
        tuple(t for t in (risky if only_risky else txs) if t.sender in levels),
        only_risky, MAX_STEPS if only_risky else MAX_STEPS_ALL,
    )


def pairs(transactions) -> dict[tuple[str, str], list[Transaction]]:
    """One arrow per direction between two accounts, with every transfer in it."""
    found: dict[tuple[str, str], list[Transaction]] = defaultdict(list)
    for tx in transactions:
        found[tx.sender, tx.receiver].append(tx)
    return dict(found)


def choices(view: View, scores: dict) -> list[tuple]:
    """Everything that can be selected. The list and a click on the chart share it."""
    accounts = sorted(view.levels, key=lambda a: (view.levels[a], -scores[a].value, a))
    return [*((ACCOUNT, a) for a in accounts), *((PAIR, *p) for p in sorted(pairs(view.transactions)))]


def clicked(points, allowed: list[tuple]) -> tuple | None:
    """The account or arrow behind a click, or nothing if it is not on the graph."""
    for point in points or []:
        data = point.get("customdata")
        if isinstance(data, (list, tuple)) and tuple(data) in allowed:
            return tuple(data)
    return None


def case_of(analysis: Analysis, tx_id: str):
    return next((c for c in analysis.cases if tx_id in c.membership), None)


def highlight(analysis: Analysis, view: View, pick: tuple, tx_id: str | None = None):
    """Transfers to emphasise and the cases they come from.

    The cases of the selection if there are any. Otherwise only its own
    transfers: no path is guessed.
    """
    if pick[0] == ACCOUNT:
        cases = [c for c in analysis.cases if pick[1] in c.roles]
        own = {t.id for t in view.transactions if pick[1] in (t.sender, t.receiver)}
    else:
        case = case_of(analysis, tx_id)
        cases = [case] if case else []
        own = {t.id for t in view.transactions if (t.sender, t.receiver) == pick[1:]}
    shown = {t.id for t in view.transactions}
    cases = [c for c in cases if shown & set(c.membership)]
    if cases:
        return shown & {i for c in cases for i in c.membership}, cases
    return own, []


def partners(analysis: Analysis, account: str) -> list[dict]:
    """Every account this one exchanged money with, from the whole file."""
    found: dict[str, dict] = {}
    sides = ((analysis.context.outgoing, "receiver", "sent"), (analysis.context.incoming, "sender", "got"))
    for side, end, name in sides:
        for tx in side.get(account, []):
            other = getattr(tx, end)
            if other != account:
                row = found.setdefault(other, {"account": other, "sent": 0.0, "got": 0.0, "count": 0})
                row[name] += tx.amount
                row["count"] += 1
    return sorted(found.values(), key=lambda r: (-analysis.accounts[r["account"]].value, r["account"]))


def flow_layout(network: Network, view: View) -> dict[str, tuple[float, float]]:
    """Money goes from left to right: whoever pays stands left of whoever receives.

    Made once for the deepest step, so accounts keep their places while the
    slider moves.
    """
    sent = pairs(view.transactions)
    links: dict[str, set[str]] = defaultdict(set)
    for sender, receiver in sent:
        links[sender].add(receiver)
        links[receiver].add(sender)
    column, order, children = {network.anchor: 0}, [], defaultdict(list)
    for account in sorted(view.levels, key=lambda a: (view.levels[a], a)):
        if account != network.anchor:
            parent = min(a for a in links[account] if view.levels[a] < view.levels[account])
            children[parent].append(account)
            column[account] = column[parent] + (1 if (parent, account) in sent else -1)
    stack = [network.anchor]
    while stack:
        order.append(account := stack.pop())
        stack.extend(reversed(children[account]))

    rows: dict[int, list[str]] = defaultdict(list)
    for account in order:
        rows[column[account]].append(account)
    y = {a: n - (len(r) - 1) / 2 for r in rows.values() for n, a in enumerate(r)}
    for _ in range(12):  # pull each account towards the ones it is linked to
        for x in sorted(rows, key=lambda c: (abs(c), c)):
            wish = {}
            for a in rows[x]:
                near = [y[b] for b in links[a] if column[b] != x]
                wish[a] = sum(near) / len(near) if near else y[a]
            rows[x].sort(key=lambda a: (round(wish[a], 6), y[a]))
            placed: list[float] = []
            for a in rows[x]:
                placed.append(max(wish[a], placed[-1] + 1) if placed else wish[a])
            shift = sum(wish[a] - p for a, p in zip(rows[x], placed)) / len(placed)
            for a, p in zip(rows[x], placed):
                y[a] = p + shift
    longest = max(map(len, rows.values()))
    if max(y.values()) - min(y.values()) > longest + SPARE_ROWS:  # too scattered to fit
        y = {a: n - (len(r) - 1) / 2 for r in rows.values() for n, a in enumerate(r)}
    if longest <= CROWDED:
        return {a: (float(column[a]), round(-y[a], 3)) for a in order}
    # Long columns zigzag, which leaves room for the labels in half the height.
    return {
        a: (x + (0.2 if n % 2 else -0.2), round(-y[a] / 2, 3)) for x, r in rows.items() for n, a in enumerate(r)
    }
