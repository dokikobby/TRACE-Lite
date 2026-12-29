"""Turn results into display tables."""

from __future__ import annotations

import pandas as pd

from trace_lite.model import ROLE_LABELS, duration, plural
from trace_lite.pipeline import Analysis
from trace_lite.scoring import HIGH, LOW, MEDIUM

from . import theme

LEVEL_MARK = {level: f"{theme.MARK[level]} {level}" for level in (HIGH, MEDIUM, LOW)}


def _reasons(score) -> str:
    """The main reasons, and how many more counted signs there are."""
    more = sum(c.rule_id != "limit" for c in score.contributions) - len(score.reasons)
    extra = [f"и ещё {plural(more, 'признак', 'признака', 'признаков')}"] if more > 0 else []
    return "; ".join([*score.reasons, *extra])


def raw_table(analysis: Analysis) -> pd.DataFrame:
    return pd.DataFrame(
        [
            {
                "Операция": t.id, "Время": t.ts, "Отправитель": t.sender, "Получатель": t.receiver,
                "Сумма, ₸": t.amount, "Канал": t.channel, "Город": t.city,
                "Возраст счёта, дн.": t.sender_age_days,
            }
            for t in analysis.dataset.transactions
        ]
    )


def transaction_table(analysis: Analysis) -> pd.DataFrame:
    case_of = {t.id: c.id for c in analysis.cases for t in c.transactions}
    rows = []
    for t in analysis.context.txs:
        score = analysis.transactions[t.id]
        rows.append(
            {
                "Оценка": score.value, "Уровень": LEVEL_MARK[score.level], "Операция": t.id,
                "Причины": _reasons(score), "Сумма, ₸": t.amount, "Время": t.ts,
                "Отправитель": t.sender, "Получатель": t.receiver, "Дело": case_of.get(t.id, ""),
            }
        )
    frame = pd.DataFrame(rows)
    return frame.sort_values("Оценка", ascending=False, kind="stable").reset_index(drop=True)


def account_table(analysis: Analysis) -> pd.DataFrame:
    ctx = analysis.context
    rows = [
        {
            "Оценка": s.value, "Уровень": LEVEL_MARK[s.level], "Счёт": account,
            "Причины": _reasons(s),
            "Отправлено": len(ctx.outgoing.get(account, [])),
            "Получено": len(ctx.incoming.get(account, [])),
        }
        for account, s in analysis.accounts.items()
    ]
    frame = pd.DataFrame(rows)
    return frame.sort_values("Оценка", ascending=False, kind="stable").reset_index(drop=True)


def contribution_table(score) -> pd.DataFrame:
    """Every counted sign with its own points, before the limits."""
    return pd.DataFrame(
        [
            {
                "Признак": c.title, "Баллы": c.points, "Объяснение": c.reason,
                "Связанные операции": ", ".join(c.references),
            }
            for c in score.contributions if c.rule_id != "limit"
        ]
    )


def case_table(analysis: Analysis) -> pd.DataFrame:
    """One row for each case, in the order the analysis put them."""
    return pd.DataFrame(
        [
            {
                "Оценка": c.score, "Уровень": LEVEL_MARK[c.level], "Схема": c.title, "Операций": len(c.transactions),
                "Счетов": len(c.roles), "Оборот, ₸": c.turnover, "Начало": c.start, "Дело": c.id,
            }
            for c in analysis.cases
        ]
    )


def timeline_table(analysis: Analysis, case, reviews: dict[str, str]) -> pd.DataFrame:
    """Every step of a case, why it belongs here and the newest opinion about it."""
    rows, previous = [], None
    for n, t in enumerate(case.transactions, start=1):
        rows.append(
            {
                "Шаг": n, "Время": t.ts,
                "После предыдущей": duration((t.ts - previous).total_seconds()) if previous else "",
                "Операция": t.id, "Отправитель": t.sender, "Получатель": t.receiver,
                "Сумма, ₸": t.amount, "Оценка": analysis.transactions[t.id].value,
                "Мнение": reviews.get(t.id, ""), "Почему в деле": "; ".join(case.membership[t.id]),
            }
        )
        previous = t.ts
    return pd.DataFrame(rows)


def case_account_table(analysis: Analysis, case) -> pd.DataFrame:
    rows = [
        {
            "Оценка": analysis.accounts[a].value, "Уровень": LEVEL_MARK[analysis.accounts[a].level],
            "Счёт": a, "Роль в деле": ", ".join(ROLE_LABELS[r] for r in roles),
        }
        for a, roles in case.roles.items()
    ]
    return pd.DataFrame(rows).sort_values("Оценка", ascending=False, kind="stable").reset_index(drop=True)


def shared_account_table(pairs, strength) -> pd.DataFrame:
    """Every account found in two cases, one row for each pair of cases."""
    def side(s) -> str:
        return ", ".join(ROLE_LABELS[r] for r in s.roles)

    return pd.DataFrame(
        [
            {
                "Общий счёт": shared.account, "Связь": strength(shared.weak), "Дело 1": a, "Дело 2": b,
                "Роль в деле 1": side(shared.here), "Роль в деле 2": side(shared.there),
            }
            for a, b, shared in pairs
        ]
    )


def partner_table(analysis: Analysis, partners: list[dict]) -> pd.DataFrame:
    """Accounts one account exchanged money with, riskiest first."""
    return pd.DataFrame(
        [
            {
                "Оценка": analysis.accounts[p["account"]].value,
                "Уровень": LEVEL_MARK[analysis.accounts[p["account"]].level], "Счёт": p["account"],
                "Отправлено ему, ₸": p["sent"], "Получено от него, ₸": p["got"], "Переводов": p["count"],
            }
            for p in partners
        ],
        columns=["Оценка", "Уровень", "Счёт", "Отправлено ему, ₸", "Получено от него, ₸", "Переводов"],
    )
