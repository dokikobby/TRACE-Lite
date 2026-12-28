"""Exports: results.csv, the audit trail and the account report."""

from __future__ import annotations

import csv
import io
import json

from .model import ROLE_LABELS
from .pipeline import Analysis

DISCLAIMER = (
    "Оценка риска — подсказка, что проверить внимательнее. Она не доказывает нарушение. "
    "Решение принимает человек."
)


def results_csv(analysis: Analysis) -> str:
    """Exactly two columns, one row per input transaction, in input order."""
    if analysis.dataset.issues:
        raise ValueError(
            f"В файле есть нечитаемые строки ({len(analysis.dataset.issues)}). "
            "Исправьте их: results.csv должен содержать все операции."
        )
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(["transaction_id", "risk_score"])
    for tx in analysis.dataset.transactions:
        writer.writerow([tx.id, analysis.transactions[tx.id].value])
    return out.getvalue()


def audit_json(analysis: Analysis) -> str:
    """Versions plus the full calculation behind every score."""

    def lines(score):
        return {
            "score": score.value,
            "level": score.level,
            "contributions": [
                {
                    "rule": c.rule_id,
                    "points": c.points,
                    "explanation": c.reason,
                    "references": list(c.references),
                }
                for c in score.contributions
            ],
        }

    return json.dumps(
        {
            "versions": analysis.versions,
            "note": DISCLAIMER,
            "transactions": {k: lines(v) for k, v in analysis.transactions.items()},
            "accounts": {k: lines(v) for k, v in analysis.accounts.items()},
            "cases": {
                c.id: {
                    "score": c.score,
                    "transactions": {k: list(v) for k, v in c.membership.items()},
                    "joins": list(c.joins),
                }
                for c in analysis.cases
            },
        },
        ensure_ascii=False,
        indent=1,
    )


def account_transactions(analysis: Analysis, account: str) -> list:
    return [t for t in analysis.context.txs if account in (t.sender, t.receiver)]


def account_summary(analysis: Analysis, account: str) -> str:
    """A short factual note built from calculated values only. No AI model."""
    ctx, score = analysis.context, analysis.accounts[account]
    sent, got = ctx.outgoing.get(account, []), ctx.incoming.get(account, [])
    parts = [
        f"Счёт {account}: оценка {score.value} из 100, уровень {score.level}.",
        f"Отправил переводов: {len(sent)}, получил: {len(got)}.",
        "Почему: " + "; ".join(score.reasons) + ".",
    ]
    cases = [c for c in analysis.cases if account in c.roles]
    for case in cases:
        roles = ", ".join(ROLE_LABELS[r] for r in case.roles[account])
        parts.append(f"Входит в дело {case.id} ({case.title}), роль: {roles}.")
    return " ".join(parts)


def account_report_csv(analysis: Analysis, account: str) -> str:
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(["Отчёт по счёту", account])
    writer.writerow(["Справка", account_summary(analysis, account)])
    writer.writerow(["Важно", DISCLAIMER])
    for name, value in analysis.versions.items():
        writer.writerow([name, value])
    writer.writerow([])
    writer.writerow(
        ["Операция", "Время", "Отправитель", "Получатель", "Сумма, ₸", "Канал", "Город",
         "Оценка", "Уровень", "Причины"]
    )
    for tx in account_transactions(analysis, account):
        score = analysis.transactions[tx.id]
        writer.writerow(
            [tx.id, f"{tx.ts:%Y-%m-%d %H:%M:%S}", tx.sender, tx.receiver, f"{tx.amount:.2f}",
             _safe(tx.channel), _safe(tx.city), score.value, score.level, "; ".join(score.reasons)]
        )
    return "\ufeff" + out.getvalue()  # the mark makes Excel read Cyrillic correctly


def _safe(text: str | None) -> str:
    """Stop a spreadsheet from running a value from the file as a formula."""
    text = text or ""
    return "'" + text if text[:1] in ("=", "+", "-", "@", "\t", "\r") else text
