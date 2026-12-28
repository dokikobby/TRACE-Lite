"""Shared measurements over a dataset. Rules read these; they never score."""

from __future__ import annotations

import math
from bisect import bisect_left, bisect_right
from collections import defaultdict
from datetime import date, datetime, timedelta
from functools import cached_property
from statistics import median

from .model import Dataset, Transaction


class Context:
    """Read-only view of the dataset, indexed for the rules."""

    def __init__(self, dataset: Dataset, cities: dict[str, list[float]] | None = None):
        self.dataset = dataset
        self.cities = cities or {}
        self.txs = sorted(dataset.transactions, key=lambda t: (t.ts, t.id))
        self.by_id = {t.id: t for t in self.txs}
        self.outgoing: dict[str, list[Transaction]] = defaultdict(list)
        self.incoming: dict[str, list[Transaction]] = defaultdict(list)
        for tx in self.txs:
            self.outgoing[tx.sender].append(tx)
            self.incoming[tx.receiver].append(tx)
        self._out_times = {a: [t.ts for t in v] for a, v in self.outgoing.items()}
        self._in_times = {a: [t.ts for t in v] for a, v in self.incoming.items()}

    @cached_property
    def typical_amount(self) -> float:
        return median(t.amount for t in self.txs)

    def sent_after(self, account: str, start: datetime, window: timedelta) -> list[Transaction]:
        """Outgoing transfers strictly after `start`, up to `start + window`."""
        times = self._out_times.get(account)
        if not times:
            return []
        return self.outgoing[account][bisect_right(times, start) : bisect_right(times, start + window)]

    def sent_from(self, account: str, start: datetime, window: timedelta) -> list[Transaction]:
        """Outgoing transfers from `start` inclusive, up to `start + window`."""
        times = self._out_times.get(account)
        if not times:
            return []
        return self.outgoing[account][bisect_left(times, start) : bisect_right(times, start + window)]

    def received_before(self, account: str, end: datetime, window: timedelta) -> list[Transaction]:
        """Incoming transfers from `end - window` up to, but not including, `end`."""
        times = self._in_times.get(account)
        if not times:
            return []
        return self.incoming[account][bisect_left(times, end - window) : bisect_left(times, end)]

    def usual_amount(self, tx: Transaction, min_history: int) -> tuple[float, bool]:
        """What this sender normally sends, excluding `tx` itself.

        Returns (amount, is_personal). With too little history the file-wide
        median is used as a floor, so one small payment cannot make an
        ordinary second payment look extreme.
        """
        others = [t.amount for t in self.outgoing[tx.sender] if t.id != tx.id]
        if len(others) >= min_history:
            return median(others), True
        return max([self.typical_amount, *([median(others)] if others else [])]), False

    @cached_property
    def opened(self) -> dict[str, date]:
        """Opening date of every account that ever sends, from the sender age.

        The file gives an age only for senders. Date minus age is constant
        per account, so the date can also be used when the account receives.
        """
        found: dict[str, date] = {}
        for tx in self.txs:
            if tx.sender_age_days is not None and tx.sender not in found:
                try:
                    found[tx.sender] = tx.ts.date() - timedelta(days=tx.sender_age_days)
                except OverflowError:
                    continue
        return found

    def receiver_age(self, tx: Transaction) -> int | None:
        opened = self.opened.get(tx.receiver)
        if opened is None:
            return None
        age = (tx.ts.date() - opened).days
        return age if age >= 0 else None

    def distance_km(self, first: str | None, second: str | None) -> float | None:
        if first not in self.cities or second not in self.cities:
            return None
        lat1, lon1, lat2, lon2 = map(math.radians, (*self.cities[first], *self.cities[second]))
        h = (
            math.sin((lat2 - lat1) / 2) ** 2
            + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
        )
        return 2 * 6371 * math.asin(math.sqrt(h))
