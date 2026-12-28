"""Accounts shared between cases. For navigation only.

Nothing here changes a score, a case or an export, and the pipeline does not
import this module. A shared account is a place to look, not proof that people
acted together.

The graph has cases and shared accounts as points. A case is connected to
every shared account that appears in its transfers. Two cases are linked
directly when they have a shared account, and indirectly when only a longer
path through other cases joins them.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from itertools import combinations

import networkx as nx

from .cases import Case
from .model import KEY_ROLES, Transaction


@dataclass(frozen=True)
class Side:
    """What one account did in one case."""

    case_id: str
    roles: tuple[str, ...]
    sent: tuple[Transaction, ...]
    received: tuple[Transaction, ...]

    @property
    def key(self) -> bool:
        return any(role in KEY_ROLES for role in self.roles)

    @property
    def passes_money(self) -> bool:
        return bool(self.sent and self.received)


@dataclass(frozen=True)
class SharedAccount:
    account: str
    here: Side
    there: Side

    @property
    def weak(self) -> bool:
        """The account only sent or only received in each case.

        The exception is an account that led the suspicious pattern in both.
        """
        one_way = not (self.here.passes_money or self.there.passes_money)
        return one_way and not (self.here.key and self.there.key)


@dataclass(frozen=True)
class DirectLink:
    case_id: str
    accounts: tuple[SharedAccount, ...]  # more noticeable first

    @property
    def weak(self) -> bool:
        return all(a.weak for a in self.accounts)


@dataclass(frozen=True)
class IndirectLink:
    case_id: str
    path: tuple[str, ...]  # case ids, from the chosen case to this one
    steps: tuple[DirectLink, ...]  # one for each move along the path

    @property
    def weak(self) -> bool:
        """A path is only as good as its weakest step."""
        return any(step.weak for step in self.steps)


class CaseLinks:
    def __init__(self, cases: Sequence[Case]):
        self._order = {c.id: n for n, c in enumerate(cases)}
        self._sides: dict[str, dict[str, Side]] = {}  # account -> case id -> side
        for case in cases:
            for account in sorted({a for t in case.transactions for a in (t.sender, t.receiver)}):
                self._sides.setdefault(account, {})[case.id] = Side(
                    case.id,
                    case.roles.get(account, ()),
                    tuple(t for t in case.transactions if t.sender == account),
                    tuple(t for t in case.transactions if t.receiver == account),
                )
        self.shared = tuple(sorted(a for a, sides in self._sides.items() if len(sides) > 1))
        self._graph = nx.Graph()
        self._graph.add_nodes_from(("case", c.id) for c in cases)
        for account in self.shared:
            self._graph.add_edges_from((("case", c), ("account", account)) for c in self._sides[account])

    def groups(self) -> list[tuple[str, ...]]:
        """Connected components with more than one case, in case order."""
        found = [
            tuple(sorted((name for kind, name in part if kind == "case"), key=self._order.__getitem__))
            for part in nx.connected_components(self._graph)
        ]
        return sorted((g for g in found if len(g) > 1), key=lambda g: self._order[g[0]])

    def pairs(self) -> list[tuple[str, str, SharedAccount]]:
        """Every shared account with each pair of cases it appears in."""
        return [
            (a, b, SharedAccount(account, self._sides[account][a], self._sides[account][b]))
            for account in self.shared
            for a, b in combinations(self._sides[account], 2)
        ]

    def direct(self, case_id: str) -> list[DirectLink]:
        near = {
            other
            for _, account in self._graph[("case", case_id)]
            for other in self._sides[account] if other != case_id
        }
        links = [self._link(case_id, other) for other in near]
        return sorted(links, key=lambda link: (link.weak, self._order[link.case_id]))

    def indirect(self, case_id: str) -> list[IndirectLink]:
        paths = nx.single_source_shortest_path(self._graph, ("case", case_id))
        found = []
        for (kind, name), path in paths.items():
            cases = tuple(n for k, n in path if k == "case")
            if kind == "case" and len(cases) > 2:
                steps = tuple(self._link(a, b) for a, b in zip(cases, cases[1:]))
                found.append(IndirectLink(name, cases, steps))
        return sorted(found, key=lambda link: (len(link.path), self._order[link.case_id]))

    def _link(self, here: str, there: str) -> DirectLink:
        both = set(self._graph[("case", here)]) & set(self._graph[("case", there)])
        shared = [SharedAccount(a, self._sides[a][here], self._sides[a][there]) for _, a in both]
        return DirectLink(there, tuple(sorted(shared, key=lambda a: (a.weak, a.account))))
