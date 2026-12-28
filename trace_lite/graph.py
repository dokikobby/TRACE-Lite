"""Directed transaction network: chains, splits, cycles and neighbourhoods.

All searches respect time: money can only be forwarded after it arrived.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import timedelta

import networkx as nx

from .features import Context
from .model import Transaction


def build_graph(transactions) -> nx.MultiDiGraph:
    """Accounts are nodes; every transfer is its own arrow."""
    graph = nx.MultiDiGraph()
    for tx in transactions:
        graph.add_edge(tx.sender, tx.receiver, key=tx.id, amount=tx.amount, ts=tx.ts)
    return graph


def neighbourhood(graph: nx.MultiDiGraph, account: str, steps: int) -> set[str]:
    """Accounts within `steps` transfers of `account`, in either direction."""
    if account not in graph:
        return set()
    return set(
        nx.single_source_shortest_path_length(graph.to_undirected(as_view=True), account, steps)
    )


def relay_links(
    ctx: Context, minutes: float, min_share: float, min_amount: float
) -> dict[str, str]:
    """Map each transfer to the one that forwarded the same money.

    Every transfer is used at most once on each side; the closest in time
    wins, then the closest amount, then the identifier.
    """
    candidates = []
    for tx in ctx.txs:
        if tx.amount < min_amount or tx.sender == tx.receiver:
            continue
        for nxt in ctx.sent_after(tx.receiver, tx.ts, timedelta(minutes=minutes)):
            if nxt.receiver != nxt.sender and min_share <= nxt.amount / tx.amount <= 1:
                gap = (nxt.ts - tx.ts).total_seconds()
                candidates.append((gap, tx.amount - nxt.amount, tx.id, nxt.id))
    links: dict[str, str] = {}
    used: set[str] = set()
    for _, _, source, target in sorted(candidates):
        if source not in links and target not in used:
            links[source] = target
            used.add(target)
    return links


def find_chains(ctx: Context, links: dict[str, str], min_intermediaries: int) -> list[list[Transaction]]:
    """Longest runs of linked transfers through distinct accounts."""
    targets = set(links.values())
    chains = []
    for start in links:
        if start in targets:
            continue
        path = [ctx.by_id[start]]
        while path[-1].id in links:
            path.append(ctx.by_id[links[path[-1].id]])
        accounts = [path[0].sender, *(t.receiver for t in path)]
        if len(path) - 1 >= min_intermediaries and len(set(accounts)) == len(accounts):
            chains.append(path)
    return sorted(chains, key=lambda p: (p[0].ts, p[0].id))


@dataclass(frozen=True)
class SplitMerge:
    source: Transaction
    parts: tuple[Transaction, ...]
    merged: tuple[Transaction, ...]


def find_split_merges(
    ctx: Context, minutes: float, min_share: float, min_amount: float
) -> list[SplitMerge]:
    """One sum divided between accounts that then send it to a single account."""
    window = timedelta(minutes=minutes)
    found = []
    for tx in ctx.txs:
        if tx.amount < min_amount or tx.sender == tx.receiver:
            continue
        parts = [p for p in ctx.sent_after(tx.receiver, tx.ts, window) if p.receiver != p.sender]
        total = sum(p.amount for p in parts)
        if len({p.receiver for p in parts}) < 2 or not min_share <= total / tx.amount <= 1:
            continue
        ends: dict[str, list[tuple[Transaction, Transaction]]] = defaultdict(list)
        for part in parts:
            for nxt in ctx.sent_after(part.receiver, part.ts, window):
                if nxt.receiver != nxt.sender and min_share <= nxt.amount / part.amount <= 1:
                    ends[nxt.receiver].append((part, nxt))
        for _, pairs in sorted(ends.items()):
            merged = {n.id: n for _, n in pairs}
            if len({p.receiver for p, _ in pairs}) >= 2:
                forwarded = {p.id for p, _ in pairs}
                # A small payment that never reaches `end` is not part of the split.
                # A large one is kept: someone may have held back their share.
                small = (1 - min_share) * tx.amount
                found.append(
                    SplitMerge(
                        tx,
                        tuple(p for p in parts if p.id in forwarded or p.amount >= small),
                        tuple(sorted(merged.values(), key=lambda t: (t.ts, t.id))),
                    )
                )
    return found


def find_cycles(
    ctx: Context, hours: float, min_share: float, min_amount: float, max_steps: int
) -> list[list[Transaction]]:
    """Money that returns to its origin through at least two other accounts."""
    window = timedelta(hours=hours)
    found: list[list[Transaction]] = []
    used: set[str] = set()
    for start in ctx.txs:
        if start.amount < min_amount or start.sender == start.receiver or start.id in used:
            continue
        stack = [[start]]
        best: list[Transaction] | None = None
        while stack:
            path = stack.pop()
            last = path[-1]
            left = start.ts + window - last.ts
            for nxt in reversed(ctx.sent_after(last.receiver, last.ts, left)):
                if nxt.id in used or not min_share <= nxt.amount / last.amount <= 1:
                    continue
                if nxt.receiver == start.sender:
                    if len(path) >= 2:
                        candidate = [*path, nxt]
                        if best is None or (len(candidate), candidate[-1].ts) < (len(best), best[-1].ts):
                            best = candidate
                elif len(path) + 1 < max_steps and nxt.receiver not in {
                    a for t in path for a in (t.sender, t.receiver)
                }:
                    stack.append([*path, nxt])
        if best:
            found.append(best)
            used.update(t.id for t in best)
    return found
