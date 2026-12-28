"""Explain finished scores in plain words. Reads results and never changes them.

A possible innocent explanation is a guess that the file cannot confirm, and a
check is a suggestion to a person. Neither one affects any score.
"""

from __future__ import annotations

from dataclasses import dataclass

from .config import Config
from .features import Context
from .model import (
    BURST_RECIPIENT,
    COLLECTOR,
    DEPOSITOR,
    FINAL_RECEIVER,
    INTERMEDIARY,
    RECEIVER,
    ROLE_LABELS,
    SENDER,
    Finding,
    Score,
    plural,
    transfers,
)
from .pipeline import Analysis
from .rules import CONTEXT, PATTERN, REGISTRY
from .scoring import MAX_REASONS, MEDIUM_FROM

GUESS = "Это предположение. По данным файла его нельзя ни подтвердить, ни исключить."


@dataclass(frozen=True)
class Step:
    """One step of the calculation: what happened and the total after it."""

    text: str
    change: int
    total: int


@dataclass(frozen=True)
class Explanation:
    steps: tuple[Step, ...] = ()
    more_signs: tuple[str, ...] = ()  # counted, but beyond the three main reasons
    not_added: tuple[str, ...] = ()  # found, but the same evidence is already counted
    innocent: str = ""
    check: str = ""

    @property
    def formula(self) -> str:
        """For example: 80 + 15 = 95. Empty if there is nothing to add up."""
        if len(self.steps) < 2:
            return ""
        text = str(self.steps[0].change)
        for step in self.steps[1:]:
            text += f" {'+' if step.change >= 0 else '−'} {abs(step.change)}"
        return f"{text} = {self.steps[-1].total}"


def explain_transaction(analysis: Analysis, tx_id: str) -> Explanation:
    score = analysis.transactions[tx_id]
    signs = [c for c in score.contributions if c.rule_id != "limit"]
    findings = [f for f in analysis.findings if tx_id in f.tx_reasons]
    innocent = check = ""
    if signs and score.value >= MEDIUM_FROM:
        main = next(f for f in findings if f.rule_id == signs[0].rule_id and f.tx_reasons[tx_id] == signs[0].reason)
        innocent, check = advice(analysis.context, main)
    return Explanation(
        steps=_steps(score, analysis.config),
        more_signs=tuple(f"{c.title}: {c.reason}" for c in signs[MAX_REASONS:]),
        not_added=_not_added({c.rule_id for c in signs}, {f.rule_id for f in findings}, analysis.config),
        innocent=innocent,
        check=check,
    )


def _steps(score: Score, config: Config) -> tuple[Step, ...]:
    signs = [c for c in score.contributions if c.rule_id != "limit"]
    main = [c for c in signs if REGISTRY[c.rule_id].kind == PATTERN]
    weak = [c for c in signs if REGISTRY[c.rule_id].kind != PATTERN]
    steps: list[Step] = []

    def add(text: str, change: int) -> None:
        steps.append(Step(text, change, change + (steps[-1].total if steps else 0)))

    for n, sign in enumerate(main):
        if n == 0:
            add(f"Основной признак «{sign.title}»", sign.points)
        else:
            add(f"Ещё один основной признак «{sign.title}». Второй и следующие добавляют только "
                f"{_points(sign.points)}", sign.points)
    if weak:
        found = sum(c.points for c in weak)
        limit = int(config.limits["support_with_pattern_max" if main else "support_only_max"])
        listed = ", ".join(f"«{c.title}» {c.points}" for c in weak)
        text = f"Дополнительные признаки: {listed}, вместе {found}" if len(weak) > 1 else f"Дополнительный признак {listed}"
        if found > limit:
            place = "Рядом с основным признаком" if main else "Без основного признака"
            text += f". {place} за дополнительные засчитывается не больше {limit}"
        add(text, min(found, limit))
    if steps and steps[-1].total > score.value:
        if steps[-1].total > 100 and any(REGISTRY[c.rule_id].shows_movement for c in signs):
            text = "Оценка не бывает выше 100"
        else:
            text = (f"Крупная сумма без подозрительного движения денег даёт не больше "
                    f"{config.limits['amount_without_movement_max']}")
        add(text, score.value - steps[-1].total)
    return tuple(steps)


def _not_added(counted: set[str], found: set[str], config: Config) -> tuple[str, ...]:
    notes = []
    for rule_id in (r for r in REGISTRY if r in found - counted):
        rule = REGISTRY[rule_id]
        if rule.kind == CONTEXT:
            continue
        stronger = [r for r in config.suppressed_by.get(rule_id, []) if r in found]
        if not stronger and rule.size_only:
            stronger = [r for r in counted if REGISTRY[r].size_only]
        # Name a sign that is in the score if there is one.
        stronger.sort(key=lambda r: r not in counted)
        if not stronger:
            continue
        other = REGISTRY[stronger[0]]
        if other.kind == CONTEXT:
            notes.append(f"«{rule.title}»: переводы больше похожи на массовую выплату")
        else:
            notes.append(f"«{rule.title}»: о том же уже говорит «{other.title}»")
    return tuple(notes)


def explain_account(analysis: Analysis, account: str) -> Explanation:
    score = analysis.accounts[account]
    signs = [c for c in score.contributions if c.rule_id != "limit"]
    if not signs or signs[0].rule_id != "top_transaction":
        return Explanation()
    tx_id = signs[0].references[0]
    value, role = analysis.transactions[tx_id].value, _role(analysis, account, tx_id)
    weight = analysis.config.role_weights[role]
    text = f"Самая рискованная операция {tx_id} имеет оценку {value}. Роль счёта в ней: {ROLE_LABELS[role]}"
    if weight < 1:
        text += f", поэтому учитывается {weight * 100:.0f}%"
    steps = [Step(text, signs[0].points, signs[0].points)]
    for sign in signs[1:]:
        steps.append(Step(f"Счёт заметен и в другом признаке: «{sign.title}»", sign.points, steps[-1].total + sign.points))
    if steps[-1].total > score.value:
        steps.append(Step("Оценка не бывает выше 100", score.value - steps[-1].total, score.value))

    innocent = check = ""
    if score.value >= MEDIUM_FROM:
        if role == DEPOSITOR:
            innocent = "Владелец мог просто заплатить за товар или общий сбор. Он может быть и пострадавшим."
            check = f"Узнайте у владельца {account}, за что он платил и кто попросил его это сделать."
        elif role == BURST_RECIPIENT:
            innocent = "Этот счёт только получил деньги. Владелец мог не знать, откуда они."
            check = f"Узнайте у владельца {account}, знаком ли он с отправителем и за что получил деньги."
        else:
            top = explain_transaction(analysis, tx_id)
            innocent, check = top.innocent, top.check
    return Explanation(
        steps=tuple(steps),
        more_signs=tuple(f"{c.title}: {c.reason}" for c in signs[MAX_REASONS:]),
        innocent=innocent,
        check=check,
    )


def _role(analysis: Analysis, account: str, tx_id: str) -> str:
    """The role that decided the account's share of this transaction's score."""
    roles = [
        f.roles[account] for f in analysis.findings
        if REGISTRY[f.rule_id].kind == PATTERN and tx_id in f.tx_reasons and account in f.roles
    ]
    if roles:
        return max(roles, key=lambda r: analysis.config.role_weights[r])
    return SENDER if analysis.context.by_id[tx_id].sender == account else RECEIVER


def cap_example(config: Config) -> str:
    """How the limit on weak signs works, in the numbers of the current settings."""
    main = config.rules["chain"].points
    weak = [max(int(p) for _, p in config.rules["unusual_amount"].params["tiers"]),
            config.rules["new_sender"].points, config.rules["new_receiver"].points]
    limit = int(config.limits["support_with_pattern_max"])
    counted = min(sum(weak), limit)
    return (
        f"основной признак «{REGISTRY['chain'].title}» даёт {main}. Дополнительные набрали "
        f"{' + '.join(map(str, weak))} = {sum(weak)}, но рядом с основным за них засчитывается не больше {limit}. "
        f"Итог: {main} + {counted} = {min(100, main + counted)}"
    )


# --- What could be innocent and what to check, by rule ---------------------


def advice(ctx: Context, finding: Finding) -> tuple[str, str]:
    """A possible innocent explanation and the next check for one finding."""
    make = _ADVICE.get(finding.rule_id)
    return make(ctx, finding) if make else ("", "")


def _points(count: int) -> str:
    return plural(count, "балл", "балла", "баллов")


def _with(finding: Finding, *roles: str) -> list[str]:
    return [a for a, role in finding.roles.items() if role in roles]


def _names(accounts: list[str], most: int = 4) -> str:
    rest = len(accounts) - most
    return ", ".join(accounts[:most]) + (f" и ещё {rest}" if rest > 0 else "")


def _ordered(ctx: Context, finding: Finding) -> list:
    return sorted((ctx.by_id[i] for i in finding.tx_reasons), key=lambda t: (t.ts, t.id))


def _where_next(ctx: Context, account: str, after) -> str:
    later = [t for t in ctx.outgoing.get(account, []) if t.ts > after]
    if later:
        return f"Проверьте, куда деньги ушли дальше: после этого {account} отправил {transfers(len(later))}."
    return f"Узнайте, что стало с деньгами на {account}: дальнейших переводов с него в файле нет."


def _chain(ctx, finding):
    last = _ordered(ctx, finding)[-1]
    return (
        "Родственники или партнёры могли по очереди передать общую сумму, например за лечение или учёбу.",
        f"Узнайте, знакомы ли владельцы {_names(_with(finding, INTERMEDIARY))} и зачем каждый переслал деньги. "
        + _where_next(ctx, last.receiver, last.ts),
    )


def _split_merge(ctx, finding):
    end = _with(finding, FINAL_RECEIVER)[0]
    return (
        "Сумму могли разделить из-за лимита на переводы, а потом собрать на общую покупку.",
        f"Узнайте, зачем сумму делили, если она снова собралась на {end}, "
        f"и кто владеет промежуточными счетами {_names(_with(finding, INTERMEDIARY))}.",
    )


def _cycle(ctx, finding):
    first = _ordered(ctx, finding)[0]
    return (
        "Это может быть возврат долга или взаимный расчёт между знакомыми.",
        f"Попросите основание каждого перевода и узнайте, почему деньги вернулись на {first.sender}, "
        f"пройдя через {_names(_with(finding, INTERMEDIARY))}.",
    )


def _collector(ctx, finding):
    box = _with(finding, COLLECTOR)[0]
    last = _ordered(ctx, finding)[-1]
    return (
        "Так может выглядеть сбор на подарок, поездку или аренду, если организатор сразу всё оплатил.",
        f"Спросите нескольких отправителей, за что они платили на {box}: они могут быть пострадавшими. "
        f"Затем узнайте, кто владеет {last.receiver}.",
    )


def _near_limit(ctx, finding):
    txs = _ordered(ctx, finding)
    return (
        "Это могут быть одинаковые покупки по цене чуть ниже круглой суммы.",
        f"Узнайте, есть ли у {txs[0].receiver} товар или услуга по такой цене и почему "
        f"{txs[0].sender} отправил {transfers(len(txs))} вместо одного.",
    )


def _night_burst(ctx, finding):
    txs = _ordered(ctx, finding)
    sender = txs[0].sender
    before = {t.receiver for t in ctx.outgoing.get(sender, []) if t.ts < txs[0].ts}
    people = {t.receiver for t in txs}
    known = len(people & before)
    history = f"раньше он платил {known} из {len(people)}" if known else "раньше он никому из них не платил"
    return (
        "Владелец мог сам разослать деньги ночью, например после смены или в поездке.",
        f"Уточните у владельца {sender}, он ли отправил {transfers(len(txs))} "
        f"{txs[0].ts:%d.%m} с {txs[0].ts:%H:%M} до {txs[-1].ts:%H:%M}. "
        f"Знает ли он получателей: по файлу {history}.",
    )


def _travel(ctx, finding):
    before, after = ctx.by_id[finding.evidence[0]], ctx.by_id[next(iter(finding.tx_reasons))]
    return (
        "Город в данных мог быть указан неточно, или счётом с согласия владельца пользуется близкий человек.",
        f"Уточните у владельца {after.sender}, где он был {after.ts:%d.%m} около {after.ts:%H:%M}, "
        f"и проверьте место обеих операций: {before.id} ({before.city}) и {after.id} ({after.city}).",
    )


def _amount(ctx, finding):
    tx = _ordered(ctx, finding)[0]
    others = len({t.sender for t in ctx.incoming.get(tx.receiver, [])} - {tx.sender, tx.receiver})
    if others:
        payers = plural(others, "другого счёта", "других счетов", "других счетов")
        hint = f"В файле этот получатель получал деньги ещё от {payers}: проверьте, магазин это или компания."
    else:
        hint = "Больше никто в файле ему не платил."
    return (
        "Это может быть редкая крупная покупка: машина, ремонт или учёба.",
        f"Узнайте назначение платежа {tx.id} и кто такой {tx.receiver}. {hint}",
    )


def _transit(ctx, finding):
    source, tx = ctx.by_id[finding.evidence[0]], _ordered(ctx, finding)[0]
    return (
        "Человек мог передать деньги по просьбе близких, например оплатить аренду.",
        f"Узнайте у владельца {tx.sender}, почему он почти сразу переслал деньги от {source.sender} на {tx.receiver}. "
        + _where_next(ctx, tx.receiver, tx.ts),
    )


_ADVICE = {
    "chain": _chain, "split_merge": _split_merge, "cycle": _cycle, "collector": _collector,
    "near_limit": _near_limit, "night_burst": _night_burst, "impossible_travel": _travel,
    "extreme_amount": _amount, "unusual_amount": _amount, "transit": _transit,
}
