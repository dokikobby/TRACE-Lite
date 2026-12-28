"""Patterns in how money moves between accounts."""

from __future__ import annotations

from datetime import timedelta

from .. import graph
from ..model import (
    COLLECTOR,
    DEPOSITOR,
    FINAL_RECEIVER,
    INITIATOR,
    INTERMEDIARY,
    Finding,
    accounts_text,
    duration,
    money,
    plural,
    transfers_of,
)
from .base import PATTERN, SUPPORT, Rule


def _share(value: float) -> str:
    return f"{value * 100:.0f}%"


def _path(txs) -> str:
    return " → ".join([txs[0].sender, *(t.receiver for t in txs)])


def _span(txs) -> str:
    return duration((txs[-1].ts - txs[0].ts).total_seconds())


def detect_chains(ctx, p):
    links = graph.relay_links(ctx, p["window_minutes"], p["min_share"], p["min_amount"])
    findings = []
    for chain in graph.find_chains(ctx, links, p["min_intermediaries"]):
        steps, between = len(chain), len(chain) - 1
        reasons = {
            chain[0].id: f"начало цепочки посредников: деньги прошли через "
            f"{accounts_text(between)} за {_span(chain)}"
        }
        for n, (prev, tx) in enumerate(zip(chain, chain[1:]), start=2):
            reasons[tx.id] = (
                f"шаг {n} из {steps} в цепочке посредников: {tx.sender} получил {money(prev.amount)} "
                f"и через {duration((tx.ts - prev.ts).total_seconds())} переслал дальше "
                f"{_share(tx.amount / prev.amount)}"
            )
        roles = {t.receiver: INTERMEDIARY for t in chain[:-1]}
        roles[chain[0].sender] = INITIATOR
        roles[chain[-1].receiver] = FINAL_RECEIVER
        findings.append(
            Finding("chain", f"{_path(chain)}: {money(chain[0].amount)} за {_span(chain)}", reasons, roles)
        )
    return findings


def detect_split_merge(ctx, p):
    findings = []
    for item in graph.find_split_merges(ctx, p["window_minutes"], p["min_share"], p["min_amount"]):
        hub, end = item.source.receiver, item.merged[0].receiver
        count = len({t.sender for t in item.merged})
        reasons = {
            item.source.id: f"{hub} сразу разделил эту сумму между счетами, а те собрали её на {end}"
        }
        roles = {item.source.sender: INITIATOR, hub: INTERMEDIARY}
        for tx in item.parts:
            reasons[tx.id] = f"часть суммы {money(item.source.amount)}, которую {hub} разделил за короткое время"
            roles[tx.receiver] = INTERMEDIARY
        for tx in item.merged:
            reasons[tx.id] = f"разделённые деньги снова собираются на {end}: так сделали {accounts_text(count)}"
        roles[end] = FINAL_RECEIVER
        findings.append(
            Finding(
                "split_merge",
                f"{item.source.sender} → {hub} → {accounts_text(count)} → {end}: {money(item.source.amount)}",
                reasons,
                roles,
            )
        )
    return findings


def detect_cycles(ctx, p):
    findings = []
    for cycle in graph.find_cycles(
        ctx, p["window_hours"], p["min_share"], p["min_amount"], p["max_steps"]
    ):
        origin, last = cycle[0].sender, cycle[-1]
        back = _share(last.amount / cycle[0].amount)
        reasons = {
            tx.id: f"шаг {n} из {len(cycle)} в круговом переводе: через {_span(cycle)} на {origin} "
            f"вернулось {back} суммы"
            for n, tx in enumerate(cycle, start=1)
        }
        roles = {t.receiver: INTERMEDIARY for t in cycle[:-1]}
        roles[origin] = INITIATOR
        findings.append(
            Finding("cycle", f"{_path(cycle)}: {money(cycle[0].amount)} за {_span(cycle)}", reasons, roles)
        )
    return findings


def detect_collectors(ctx, p):
    findings = []
    window = timedelta(hours=p["window_hours"])
    for account in sorted(ctx.incoming):
        used: set[str] = set()
        for out in ctx.outgoing.get(account, []):
            if out.receiver == account or out.amount < p["min_amount"]:
                continue
            deposits = [
                t
                for t in ctx.received_before(account, out.ts, window)
                if t.id not in used and t.sender != account
            ]
            # Longest run of latest deposits that this transfer accounts for.
            total, running, first = 0.0, 0.0, None
            for n in range(len(deposits) - 1, -1, -1):
                running += deposits[n].amount
                if out.amount / running < p["min_share"]:
                    break
                if out.amount <= running:
                    first, total = n, running
            if first is None:
                continue
            group = deposits[first:]
            if len({t.sender for t in group}) < p["min_senders"]:
                continue
            used.update(t.id for t in group)
            people = len({t.sender for t in group})
            senders = plural(people, "счёта", "счетов", "счетов")
            reasons = {
                t.id: f"один из {transfers_of(len(group))} от разных счетов ({people}) на {account}; "
                f"затем {_share(out.amount / total)} собранного ушло дальше"
                for t in group
            }
            reasons[out.id] = (
                f"{account} собрал {money(total)} от {senders} и через "
                f"{duration((out.ts - group[-1].ts).total_seconds())} отправил дальше "
                f"{_share(out.amount / total)}"
            )
            roles = {t.sender: DEPOSITOR for t in group}
            roles[out.receiver] = FINAL_RECEIVER
            roles[account] = COLLECTOR
            findings.append(
                Finding(
                    "collector",
                    f"{accounts_text(people)} → {account} → {out.receiver}: собрано {money(total)}",
                    reasons,
                    roles,
                )
            )
    return findings


def detect_transit(ctx, p):
    """A single quick relay. On its own this is only a weak sign."""
    links = graph.relay_links(ctx, p["window_minutes"], p["min_share"], p["min_amount"])
    findings = []
    for source, target in sorted(links.items()):
        a, b = ctx.by_id[source], ctx.by_id[target]
        text = (
            f"{b.sender} получил {money(a.amount)} и через "
            f"{duration((b.ts - a.ts).total_seconds())} переслал {_share(b.amount / a.amount)}"
        )
        findings.append(Finding("transit", text, {b.id: text}, {b.sender: INTERMEDIARY}, (a.id,)))
    return findings


RULES = [
    Rule(
        "chain", "Цепочка посредников",
        "Деньги быстро и почти целиком проходят через несколько счетов подряд.",
        PATTERN, 80, detect_chains,
        {"window_minutes": 60, "min_share": 0.9, "min_amount": 50000, "min_intermediaries": 2},
        links_cases=True,
    ),
    Rule(
        "split_merge", "Разделение и сбор",
        "Сумму делят между несколькими счетами, и те сразу собирают её на одном.",
        PATTERN, 80, detect_split_merge,
        {"window_minutes": 60, "min_share": 0.9, "min_amount": 50000},
        links_cases=True, original=True,
    ),
    Rule(
        "cycle", "Круговой перевод",
        "Деньги возвращаются на исходный счёт через другие счета почти без потерь.",
        PATTERN, 75, detect_cycles,
        {"window_hours": 72, "min_share": 0.9, "min_amount": 50000, "max_steps": 6},
        links_cases=True, original=True,
    ),
    Rule(
        "collector", "Сбор и пересылка",
        "Много разных отправителей платят на один счёт, и он сразу пересылает собранное.",
        PATTERN, 75, detect_collectors,
        {"window_hours": 48, "min_share": 0.8, "min_amount": 50000, "min_senders": 5},
        links_cases=True,
    ),
    Rule(
        "transit", "Быстрый транзит",
        "Счёт получил деньги и почти все переслал в течение часа.",
        SUPPORT, 50, detect_transit,
        {"window_minutes": 60, "min_share": 0.9, "min_amount": 100000},
        relay=True,
    ),
]
