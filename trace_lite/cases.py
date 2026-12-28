"""Case intelligence: group connected suspicious transactions.

Two findings belong to one case only if they share a transaction, or if the
same key account (not a payer or a one-off recipient) drives both of them
within a limited time. Every join is recorded so it can be explained.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

from .config import Config
from .features import Context
from .model import KEY_ROLES, Finding, Score, Transaction
from .rules import REGISTRY
from .scoring import level


@dataclass(frozen=True)
class Case:
    id: str
    title: str
    score: int
    level: str
    transactions: tuple[Transaction, ...]  # in time order
    membership: dict[str, tuple[str, ...]]  # transaction id -> why it is here
    roles: dict[str, tuple[str, ...]]  # account -> roles in this case
    findings: tuple[Finding, ...]
    joins: tuple[str, ...]  # why separate patterns form one case

    @property
    def start(self) -> datetime:
        return self.transactions[0].ts

    @property
    def end(self) -> datetime:
        return self.transactions[-1].ts

    @property
    def turnover(self) -> float:
        """Sum of all steps. The same money is counted at every step."""
        return sum(t.amount for t in self.transactions)


def build_cases(
    ctx: Context, findings: list[Finding], scores: dict[str, Score], config: Config
) -> list[Case]:
    parts = [f for f in findings if REGISTRY[f.rule_id].links_cases]
    spans = [_span(ctx, f) for f in parts]
    parent = list(range(len(parts)))
    joins: dict[int, list[str]] = {}

    def root(i: int) -> int:
        while parent[i] != i:
            i = parent[i]
        return i

    gap = timedelta(days=config.cases["max_gap_days"])
    for i in range(len(parts)):
        for j in range(i + 1, len(parts)):
            a, b = root(i), root(j)
            if a == b:
                continue
            reason = _connection(parts[i], parts[j], spans[i], spans[j], gap)
            if reason:
                keep, drop = min(a, b), max(a, b)
                parent[drop] = keep
                joins[keep] = [*joins.get(keep, []), *joins.pop(drop, []), reason]

    groups: dict[int, list[Finding]] = {}
    for i, finding in enumerate(parts):
        groups.setdefault(root(i), []).append(finding)
    cases = [_make(ctx, g, joins.get(r, []), scores) for r, g in groups.items()]
    cases = [c for c in cases if len(c.transactions) >= 2]
    return sorted(cases, key=lambda c: (-c.score, -len(c.transactions), c.id))


def _span(ctx: Context, finding: Finding) -> tuple[datetime, datetime]:
    times = [ctx.by_id[t].ts for t in finding.tx_reasons]
    return min(times), max(times)


def _connection(a: Finding, b: Finding, span_a, span_b, gap: timedelta) -> str | None:
    shared = sorted(set(a.tx_reasons) & set(b.tx_reasons))
    titles = f"«{REGISTRY[a.rule_id].title}» и «{REGISTRY[b.rule_id].title}»"
    if shared:
        return f"{titles}: общая операция {shared[0]}"
    if max(span_a[0], span_b[0]) - min(span_a[1], span_b[1]) > gap:
        return None
    keys = [{acc for acc, role in f.roles.items() if role in KEY_ROLES} for f in (a, b)]
    common = sorted(keys[0] & keys[1])
    return f"{titles}: общий ключевой счёт {', '.join(common)}" if common else None


def _make(ctx: Context, group: list[Finding], joins: list[str], scores: dict[str, Score]) -> Case:
    membership: dict[str, list[str]] = {}
    roles: dict[str, list[str]] = {}
    for finding in group:
        for tx_id, reason in finding.tx_reasons.items():
            membership.setdefault(tx_id, []).append(f"{REGISTRY[finding.rule_id].title}: {reason}")
        for account, role in finding.roles.items():
            if role not in roles.setdefault(account, []):
                roles[account].append(role)
    txs = sorted((ctx.by_id[i] for i in membership), key=lambda t: (t.ts, t.id))
    titles = list(dict.fromkeys(REGISTRY[f.rule_id].title for f in group))
    value = max(scores[t.id].value for t in txs)
    return Case(
        id=f"CASE-{txs[0].id}",
        title=" + ".join(titles),
        score=value,
        level=level(value),
        transactions=tuple(txs),
        membership={t.id: tuple(membership[t.id]) for t in txs},
        roles={a: tuple(r) for a, r in sorted(roles.items())},
        findings=tuple(group),
        joins=tuple(joins),
    )
