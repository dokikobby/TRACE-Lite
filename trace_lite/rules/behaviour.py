"""Patterns in how one account behaves."""

from __future__ import annotations

from collections import defaultdict
from datetime import timedelta

from ..model import (
    BURST_RECIPIENT,
    RECEIVER,
    SENDER,
    SERIES_RECEIVER,
    SERIES_SENDER,
    Finding,
    duration,
    money,
    plural,
    transfers,
    transfers_of,
)
from .base import CONTEXT, PATTERN, SUPPORT, Rule


def _times(value: float) -> str:
    """«в N раз» with the right ending: 3,6 раза, 22 раза, 28 раз."""
    if value >= 10 or f"{value:.1f}".endswith(".0"):
        return plural(round(value), "раз", "раза", "раз")
    return f"{value:.1f}".replace(".", ",") + " раза"


def _windows(txs, window):
    """Maximal groups of `txs` that fit inside `window`."""
    last_end = 0
    end = 0
    for start, tx in enumerate(txs):
        end = max(end, start)
        while end < len(txs) and txs[end].ts - tx.ts <= window:
            end += 1
        if end > last_end:
            yield txs[start:end]
            last_end = end


def _merge(groups):
    """Join overlapping groups so each transaction is reported once."""
    merged = []
    for group in groups:
        if merged and group[0].ts <= merged[-1][-1].ts:
            known = {t.id for t in merged[-1]}
            merged[-1].extend(t for t in group if t.id not in known)
        else:
            merged.append(list(group))
    return merged


def detect_near_limit(ctx, p):
    pairs = defaultdict(list)
    for tx in ctx.txs:
        if tx.sender != tx.receiver:
            pairs[tx.sender, tx.receiver].append(tx)
    findings = []
    window = timedelta(hours=p["window_hours"])
    for (sender, receiver), txs in sorted(pairs.items()):
        for limit in p["limits"]:
            close = [t for t in txs if limit * (1 - p["margin_share"]) <= t.amount < limit]
            groups = _merge(g for g in _windows(close, window) if len(g) >= p["min_transfers"])
            for group in groups:
                total = sum(t.amount for t in group)
                span = duration((group[-1].ts - group[0].ts).total_seconds())
                text = (
                    f"один из {transfers_of(len(group))} чуть ниже {money(limit)} одному получателю "
                    f"за {span}, всего {money(total)}"
                )
                findings.append(
                    Finding(
                        "near_limit",
                        f"{sender} → {receiver}: {transfers(len(group))} чуть ниже {money(limit)}, "
                        f"всего {money(total)}",
                        {t.id: text for t in group},
                        {sender: SERIES_SENDER, receiver: SERIES_RECEIVER},
                    )
                )
    return findings


def detect_night_burst(ctx, p):
    window = timedelta(minutes=p["window_minutes"])
    findings = []
    for account in sorted(ctx.outgoing):
        night = [
            t
            for t in ctx.outgoing[account]
            if p["from_hour"] <= t.ts.hour < p["to_hour"] and t.receiver != account
        ]
        groups = _merge(
            g for g in _windows(night, window) if len({t.receiver for t in g}) >= p["min_receivers"]
        )
        for group in groups:
            if sum(t.amount for t in group) < p["min_total"]:
                continue  # an evening out, not money being moved away
            people = len({t.receiver for t in group})
            span = duration((group[-1].ts - group[0].ts).total_seconds())
            reasons = {
                t.id: f"перевод в {t.ts:%H:%M} ночи, один из {len(group)} за {span}; "
                f"разных получателей: {people}"
                for t in group
            }
            roles = {t.receiver: BURST_RECIPIENT for t in group}
            roles[account] = SERIES_SENDER
            findings.append(
                Finding(
                    "night_burst",
                    f"{account}: {transfers(len(group))} за {span} ночью {group[0].ts:%d.%m}, "
                    f"всего {money(sum(t.amount for t in group))}",
                    reasons,
                    roles,
                )
            )
    return findings


def detect_impossible_travel(ctx, p):
    """Online payments are left out first: a VPN can show any city.

    They must not hide a jump between the two payments around them.
    """
    ignored = {channel.casefold() for channel in p["ignore_channels"]}
    findings = []
    for account in sorted(ctx.outgoing):
        txs = [t for t in ctx.outgoing[account] if (t.channel or "").strip().casefold() not in ignored]
        for prev, tx in zip(txs, txs[1:]):
            if prev.city == tx.city:
                continue
            km = ctx.distance_km(prev.city, tx.city)
            if km is None or km < p["min_km"]:
                continue
            seconds = (tx.ts - prev.ts).total_seconds()
            if seconds > 0 and km / (seconds / 3600) <= p["max_kmh"]:
                continue
            text = (
                f"за {duration(seconds)} до этого операция была в другом городе, "
                f"до него около {round(km, -1):.0f} км: {prev.city} → {tx.city}"
            )
            findings.append(
                Finding(
                    "impossible_travel",
                    f"{account}: {prev.city} → {tx.city} за {duration(seconds)}",
                    {tx.id: text},
                    {account: SENDER},
                    (prev.id,),
                )
            )
    return findings


def _ratio(ctx, tx, min_history):
    usual, personal = ctx.usual_amount(tx, min_history)
    return tx.amount / usual, "обычной для этого счёта" if personal else "типичной по файлу"


def detect_extreme_amount(ctx, p):
    findings = []
    for tx in ctx.txs:
        if tx.amount < p["min_amount"]:
            continue
        ratio, basis = _ratio(ctx, tx, p["min_history"])
        if ratio >= p["min_ratio"]:
            text = f"очень крупная сумма {money(tx.amount)}: в {_times(ratio)} выше {basis}"
            findings.append(
                Finding("extreme_amount", text, {tx.id: text}, {tx.sender: SENDER, tx.receiver: RECEIVER})
            )
    return findings


def detect_unusual_amount(ctx, p):
    findings = []
    tiers = sorted(p["tiers"], reverse=True)
    for tx in ctx.txs:
        ratio, basis = _ratio(ctx, tx, p["min_history"])
        for threshold, points in tiers:
            if ratio >= threshold:
                text = f"сумма в {_times(ratio)} выше {basis}"
                findings.append(Finding("unusual_amount", text, {tx.id: text}, points=int(points)))
                break
    return findings


def detect_night(ctx, p):
    return [
        Finding("night", text, {t.id: text})
        for t in ctx.txs
        if p["from_hour"] <= t.ts.hour < p["to_hour"]
        for text in [f"перевод в {t.ts:%H:%M} ночи"]
    ]


def detect_new_sender(ctx, p):
    return [
        Finding("new_sender", text, {t.id: text})
        for t in ctx.txs
        if t.sender_age_days is not None
        and t.sender_age_days <= p["max_age_days"]
        and t.amount >= p["min_amount"]
        for text in [f"крупный перевод с нового счёта: ему {t.sender_age_days} дн."]
    ]


def detect_new_receiver(ctx, p):
    findings = []
    for tx in ctx.txs:
        age = ctx.receiver_age(tx)
        if age is not None and age <= p["max_age_days"] and tx.amount >= p["min_amount"]:
            text = f"получатель {tx.receiver} открыт недавно: ему около {age} дн."
            findings.append(Finding("new_receiver", text, {tx.id: text}))
    return findings


def detect_rapid_series(ctx, p):
    window = timedelta(minutes=p["window_minutes"])
    findings = []
    for account in sorted(ctx.outgoing):
        for group in _merge(
            g for g in _windows(ctx.outgoing[account], window) if len(g) >= p["min_transfers"]
        ):
            span = duration((group[-1].ts - group[0].ts).total_seconds())
            text = f"серия: {transfers(len(group))} с одного счёта за {span}"
            findings.append(Finding("rapid_series", f"{account}: {text}", {t.id: text for t in group}))
    return findings


def detect_payout_batch(ctx, p):
    """Many daytime payments from an account that was not funded just before."""
    window = timedelta(minutes=p["window_minutes"])
    findings = []
    for account in sorted(ctx.outgoing):
        day = [t for t in ctx.outgoing[account] if p["from_hour"] <= t.ts.hour < p["to_hour"]]
        for group in _merge(
            g for g in _windows(day, window) if len({t.receiver for t in g}) >= p["min_receivers"]
        ):
            total = sum(t.amount for t in group)
            funding = ctx.received_before(account, group[0].ts, timedelta(hours=p["funding_hours"]))
            if sum(t.amount for t in funding) >= total * p["max_funding_share"]:
                continue  # money came in and went straight out: not a payroll
            people = len({t.receiver for t in group})
            text = f"похоже на массовую выплату (например, зарплату): получателей днём: {people}"
            findings.append(Finding("payout_batch", f"{account}: {text}", {t.id: text for t in group}))
    return findings


RULES = [
    Rule(
        "near_limit", "Серия чуть ниже порога",
        "Несколько похожих сумм чуть ниже круглого порога одному и тому же получателю.",
        PATTERN, 75, detect_near_limit,
        {"window_hours": 24, "margin_share": 0.02, "min_transfers": 3,
         "limits": [50000, 100000, 200000, 500000, 1000000]},
        links_cases=True,
    ),
    Rule(
        "night_burst", "Ночная серия",
        "За короткое время ночью счёт рассылает заметную сумму разным получателям.",
        PATTERN, 75, detect_night_burst,
        {"window_minutes": 60, "min_receivers": 4, "min_total": 50000, "from_hour": 0, "to_hour": 6},
        links_cases=True,
    ),
    Rule(
        "impossible_travel", "Невозможное перемещение",
        "Две операции одного счёта в городах, между которыми нельзя успеть добраться. "
        "Оплата через web не учитывается: там город может быть неточным.",
        PATTERN, 60, detect_impossible_travel,
        {"max_kmh": 900, "min_km": 200, "ignore_channels": ["web"]},
        original=True, profile_only=True,
    ),
    Rule(
        "extreme_amount", "Исключительно крупная сумма",
        "Сумма велика сама по себе и во много раз выше обычной для счёта.",
        PATTERN, 60, detect_extreme_amount,
        {"min_ratio": 25, "min_amount": 500000, "min_history": 3},
        size_only=True,
    ),
    Rule(
        "unusual_amount", "Необычная сумма",
        "Сумма заметно выше обычной для этого счёта.",
        SUPPORT, 45, detect_unusual_amount,
        {"min_history": 3, "tiers": [[3, 10], [5, 20], [10, 45]]},
        size_only=True,
    ),
    Rule(
        "night", "Ночное время", "Операция ночью.",
        SUPPORT, 10, detect_night, {"from_hour": 0, "to_hour": 6},
    ),
    Rule(
        "new_sender", "Новый счёт с крупной суммой",
        "Недавно открытый счёт отправляет крупную сумму.",
        SUPPORT, 10, detect_new_sender, {"max_age_days": 31, "min_amount": 100000},
        profile_only=True,
    ),
    Rule(
        "new_receiver", "Недавно открытый получатель",
        "Возраст получателя вычислен по его собственным переводам.",
        SUPPORT, 5, detect_new_receiver, {"max_age_days": 31, "min_amount": 100000},
        profile_only=True,
    ),
    Rule(
        "rapid_series", "Серия за несколько минут",
        "Несколько переводов с одного счёта почти подряд.",
        SUPPORT, 15, detect_rapid_series, {"window_minutes": 10, "min_transfers": 3},
    ),
    Rule(
        "payout_batch", "Похоже на массовую выплату",
        "Пояснение, а не признак риска: дневная рассылка многим получателям.",
        CONTEXT, 0, detect_payout_batch,
        {"window_minutes": 60, "min_receivers": 8, "from_hour": 8, "to_hour": 20,
         "funding_hours": 24, "max_funding_share": 0.5},
    ),
]
