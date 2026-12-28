"""Normalized internal data model.

Every input adapter produces these objects, and every engine consumes only
these objects. Nothing outside ingest.py knows about source column names.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime


@dataclass(frozen=True)
class Transaction:
    id: str
    ts: datetime
    sender: str
    receiver: str
    amount: float
    channel: str | None = None
    city: str | None = None
    sender_age_days: int | None = None


@dataclass(frozen=True)
class RowIssue:
    """A row that could not be accepted, with a reason for the user."""

    line: int
    transaction_id: str
    message: str


@dataclass(frozen=True)
class Dataset:
    """Accepted transactions in input order, plus what was rejected and why."""

    transactions: tuple[Transaction, ...]
    fingerprint: str
    source_name: str = ""
    issues: tuple[RowIssue, ...] = ()
    warnings: tuple[str, ...] = ()

    @property
    def accounts(self) -> set[str]:
        return {t.sender for t in self.transactions} | {t.receiver for t in self.transactions}

    @property
    def total_amount(self) -> float:
        return sum(t.amount for t in self.transactions)


# Roles an account can play inside a finding.
INITIATOR = "initiator"
INTERMEDIARY = "intermediary"
FINAL_RECEIVER = "final_receiver"
COLLECTOR = "collector"
DEPOSITOR = "depositor"
SERIES_SENDER = "series_sender"
SERIES_RECEIVER = "series_receiver"
BURST_RECIPIENT = "burst_recipient"
SENDER = "sender"
RECEIVER = "receiver"

ROLE_LABELS = {
    INITIATOR: "начальный счёт",
    INTERMEDIARY: "посредник",
    FINAL_RECEIVER: "конечный получатель",
    COLLECTOR: "сборный счёт",
    DEPOSITOR: "плательщик (возможно, пострадавший)",
    SERIES_SENDER: "отправитель серии",
    SERIES_RECEIVER: "получатель серии",
    BURST_RECIPIENT: "получатель из серии",
    SENDER: "отправитель",
    RECEIVER: "получатель",
}

# Accounts that drive a pattern. Only these may join two findings into one
# case; a payer or a one-off recipient is not evidence of a connection.
KEY_ROLES = frozenset(
    {INITIATOR, INTERMEDIARY, FINAL_RECEIVER, COLLECTOR, SERIES_SENDER, SERIES_RECEIVER}
)


@dataclass(frozen=True)
class Finding:
    """One detected occurrence of one rule."""

    rule_id: str
    summary: str
    tx_reasons: dict[str, str]  # scored transaction id -> plain-language reason
    roles: dict[str, str] = field(default_factory=dict)  # account -> role
    evidence: tuple[str, ...] = ()  # related transactions that are not scored
    points: int | None = None  # overrides the rule's points (tiered rules)


@dataclass(frozen=True)
class Contribution:
    """One line of a score calculation. A score is the sum of its lines."""

    rule_id: str
    title: str
    points: int
    reason: str
    references: tuple[str, ...] = ()


@dataclass(frozen=True)
class Score:
    subject: str
    value: int
    level: str
    reasons: tuple[str, ...]
    contributions: tuple[Contribution, ...]


def plural(count: int, one: str, few: str, many: str) -> str:
    """Russian plural form with the number: 1 счёт, 3 счёта, 11 счетов."""
    if count % 10 == 1 and count % 100 != 11:
        word = one
    elif count % 10 in (2, 3, 4) and count % 100 not in (12, 13, 14):
        word = few
    else:
        word = many
    return f"{count} {word}"


def accounts_text(count: int) -> str:
    return plural(count, "счёт", "счёта", "счетов")


def transfers_of(count: int) -> str:
    """After «один из ...»."""
    return plural(count, "перевода", "переводов", "переводов")


def transfers(count: int) -> str:
    return plural(count, "перевод", "перевода", "переводов")


def money(value: float) -> str:
    text = f"{value:,.0f}" if float(value).is_integer() else f"{value:,.2f}"
    return text.replace(",", "\u00a0").replace(".", ",") + "\u00a0₸"


def duration(seconds: float) -> str:
    minutes = max(1, round(seconds / 60))
    if minutes < 120:
        return f"{minutes} мин"
    hours = minutes / 60
    if hours < 48:
        return f"{hours:.1f}".replace(".", ",").removesuffix(",0") + " ч"
    return f"{round(hours / 24)} дн."
