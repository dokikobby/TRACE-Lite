"""Turn findings into 0-100 scores for transactions and accounts.

Every score equals the sum of its contributions, so it can be audited.
"""

from __future__ import annotations

from collections import defaultdict

from .config import Config
from .model import RECEIVER, ROLE_LABELS, SENDER, Contribution, Dataset, Finding, Score
from .rules import CONTEXT, PATTERN, REGISTRY

# Boundaries fixed by the task: Low 0-39, Medium 40-69, High 70-100.
MEDIUM_FROM = 40
HIGH_FROM = 70
LOW, MEDIUM, HIGH = "низкий", "средний", "высокий"
MAX_REASONS = 3
NO_SIGNS = "признаков риска не найдено"


def level(value: int) -> str:
    if value >= HIGH_FROM:
        return HIGH
    return MEDIUM if value >= MEDIUM_FROM else LOW


def score_transactions(
    dataset: Dataset, findings: list[Finding], config: Config
) -> dict[str, Score]:
    by_tx: dict[str, list[Finding]] = defaultdict(list)
    for finding in findings:
        for tx_id in finding.tx_reasons:
            by_tx[tx_id].append(finding)
    return {
        tx.id: _score_one(tx.id, by_tx.get(tx.id, []), config) for tx in dataset.transactions
    }


def _score_one(tx_id: str, findings: list[Finding], config: Config) -> Score:
    present = {f.rule_id for f in findings}
    best: dict[str, Finding] = {}
    for finding in findings:
        rule_id = finding.rule_id
        if present & set(config.suppressed_by.get(rule_id, [])):
            continue  # the same evidence is already counted by a stronger rule
        if rule_id not in best or _points(finding, config) > _points(best[rule_id], config):
            best[rule_id] = finding

    # Rules about the amount describe one fact, so only the strongest counts.
    # Each is limited to 69 points, so size alone can never be High.
    by_size = [f for f in best.values() if REGISTRY[f.rule_id].size_only]
    for finding in sorted(by_size, key=lambda f: (_points(f, config), f.rule_id))[:-1]:
        del best[finding.rule_id]

    def ordered(kind_is_pattern: bool) -> list[Finding]:
        chosen = [
            f
            for f in best.values()
            if REGISTRY[f.rule_id].kind != CONTEXT
            and (REGISTRY[f.rule_id].kind == PATTERN) == kind_is_pattern
        ]
        return sorted(chosen, key=lambda f: (-_points(f, config), f.rule_id))

    lines: list[Contribution] = []

    def add(finding: Finding, points: int) -> None:
        references = [t for t in (*finding.tx_reasons, *finding.evidence) if t != tx_id]
        lines.append(
            Contribution(
                finding.rule_id,
                REGISTRY[finding.rule_id].title,
                points,
                finding.tx_reasons[tx_id],
                tuple(references),
            )
        )

    limits = config.limits
    patterns, supports = ordered(True), ordered(False)
    for n, finding in enumerate(patterns):
        add(finding, _points(finding, config) if n == 0 else int(limits["extra_pattern_points"]))
    for finding in supports:
        add(finding, _points(finding, config))

    support_total = sum(_points(f, config) for f in supports)
    ceiling = int(limits["support_with_pattern_max" if patterns else "support_only_max"])
    if support_total > ceiling:
        text = f"дополнительные признаки дают не больше {ceiling} баллов"
        lines.append(Contribution("limit", "Ограничение", ceiling - support_total, text))
    total = sum(line.points for line in lines)
    # A large amount at night or from a new account is still only an amount.
    # It needs a sign of how the money moves to reach the High level.
    ceiling = int(limits["amount_without_movement_max"])
    if total > ceiling and not any(REGISTRY[rule_id].shows_movement for rule_id in best):
        text = f"крупная сумма без подозрительного движения денег даёт не больше {ceiling} баллов"
        lines.append(Contribution("limit", "Ограничение", ceiling - total, text))
        total = ceiling
    # City and account age may support a suspicion, but never make it High themselves.
    counted = [line.rule_id for line in lines if line.points > 0]
    if total >= HIGH_FROM and all(REGISTRY[rule_id].profile_only for rule_id in counted):
        ceiling = HIGH_FROM - 1
        text = f"город и возраст счёта без других признаков дают не больше {ceiling} баллов"
        lines.append(Contribution("limit", "Ограничение", ceiling - total, text))
        total = ceiling
    if total > 100:
        lines.append(Contribution("limit", "Ограничение", 100 - total, "оценка не выше 100"))
        total = 100

    reasons = [line.reason for line in lines if line.rule_id != "limit"][:MAX_REASONS]
    for finding in best.values():
        if REGISTRY[finding.rule_id].kind == CONTEXT and len(reasons) < MAX_REASONS:
            reasons.append(finding.tx_reasons[tx_id])
    return Score(tx_id, total, level(total), tuple(reasons or [NO_SIGNS]), tuple(lines))


def _points(finding: Finding, config: Config) -> int:
    if finding.points is not None:
        return finding.points
    return config.rules[finding.rule_id].points


def score_accounts(
    dataset: Dataset, findings: list[Finding], scores: dict[str, Score], config: Config
) -> dict[str, Score]:
    """An account inherits its riskiest transaction, weighted by its role.

    A payer into a collecting account may be a victim, so the role matters
    as much as the transaction itself.
    """
    weights = config.role_weights
    patterns = [f for f in findings if REGISTRY[f.rule_id].kind == PATTERN]
    by_tx: dict[str, list[Finding]] = defaultdict(list)
    by_account: dict[str, list[Finding]] = defaultdict(list)
    for finding in patterns:
        for tx_id in finding.tx_reasons:
            by_tx[tx_id].append(finding)
        for account in finding.roles:
            by_account[account].append(finding)

    best: dict[str, tuple[int, str, str]] = {}  # account -> (points, tx id, role)
    # Time order, so ties never depend on the order of rows in the file.
    for tx in sorted(dataset.transactions, key=lambda t: (t.ts, t.id)):
        value = scores[tx.id].value
        for account, default in ((tx.sender, SENDER), (tx.receiver, RECEIVER)):
            roles = [f.roles[account] for f in by_tx.get(tx.id, []) if account in f.roles]
            role = max(roles, key=lambda r: weights[r]) if roles else default
            points = int(value * weights[role] + 0.5)
            if account not in best or points > best[account][0]:
                best[account] = (points, tx.id, role)

    result = {}
    for account in sorted(best):
        points, tx_id, role = best[account]
        lines = []
        if points:
            text = f"{ROLE_LABELS[role]} в операции {tx_id}: {scores[tx_id].reasons[0]}"
            lines.append(Contribution("top_transaction", "Самая рискованная операция", points, text, (tx_id,)))
        rule_ids = {}
        for finding in by_account.get(account, []):
            if weights[finding.roles[account]] >= 0.9:
                rule_ids.setdefault(finding.rule_id, finding)
        main = {f.rule_id for f in by_tx.get(tx_id, []) if account in f.roles}
        for rule_id, finding in sorted(rule_ids.items()):
            if rule_id not in main:
                lines.append(
                    Contribution(
                        rule_id,
                        REGISTRY[rule_id].title,
                        int(config.limits["extra_pattern_points"]),
                        f"{ROLE_LABELS[finding.roles[account]]}, другой признак: {finding.summary}",
                        tuple(finding.tx_reasons),
                    )
                )
        total = sum(line.points for line in lines)
        if total > 100:
            lines.append(Contribution("limit", "Ограничение", 100 - total, "оценка не выше 100"))
            total = 100
        reasons = [line.reason for line in lines if line.rule_id != "limit"][:MAX_REASONS]
        result[account] = Score(account, total, level(total), tuple(reasons or [NO_SIGNS]), tuple(lines))
    return result
