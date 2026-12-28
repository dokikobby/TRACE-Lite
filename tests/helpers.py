"""Builders for small, fully invented datasets."""

from __future__ import annotations

from datetime import datetime, timedelta

from trace_lite.config import build_config, load_config
from trace_lite.model import Dataset, Transaction
from trace_lite.pipeline import Analysis, analyze

START = datetime(2031, 3, 4, 12, 0)


class Builder:
    """Adds transfers at minute offsets from START."""

    def __init__(self):
        self.txs: list[Transaction] = []

    def add(self, sender, receiver, amount, minute=0.0, city="Астана", age=900, channel="mobile"):
        tx_id = f"X{len(self.txs) + 1:05d}"
        self.txs.append(
            Transaction(tx_id, START + timedelta(minutes=minute), sender, receiver, float(amount),
                        channel, city, age)
        )
        return tx_id

    def ordinary(self, sender, amounts=(9000, 11000, 10000, 12000), first_minute=-20000):
        """Give an account a normal payment history."""
        return [
            self.add(sender, f"SHOP{n}", amount, first_minute + n * 1500)
            for n, amount in enumerate(amounts)
        ]

    def background(self, accounts=12):
        for n in range(accounts):
            self.ordinary(f"PERSON{n}", first_minute=-30000 + n * 7)
        return self

    def run(self, **raw_config) -> Analysis:
        config = load_config()
        if raw_config:
            config = build_config(raw_config, config.cities)
        return analyze(Dataset(tuple(self.txs), "synthetic"), config)


def rules_for(analysis: Analysis, tx_id: str) -> set[str]:
    return {f.rule_id for f in analysis.findings if tx_id in f.tx_reasons}
