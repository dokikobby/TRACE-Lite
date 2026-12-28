"""The one path from a dataset to results. The app and the export both use it."""

from __future__ import annotations

from dataclasses import dataclass

from . import APP_VERSION
from .cases import Case, build_cases
from .config import Config
from .features import Context
from .model import Dataset, Finding, Score
from .rules import REGISTRY
from .scoring import score_accounts, score_transactions


@dataclass(frozen=True)
class Analysis:
    dataset: Dataset
    config: Config
    context: Context
    findings: tuple[Finding, ...]
    transactions: dict[str, Score]
    accounts: dict[str, Score]
    cases: tuple[Case, ...]

    @property
    def versions(self) -> dict[str, str]:
        return {
            "app_version": APP_VERSION,
            "rules_version": self.config.rules_version,
            "config_sha256": self.config.fingerprint,
            "data_sha256": self.dataset.fingerprint,
        }


def analyze(dataset: Dataset, config: Config) -> Analysis:
    ctx = Context(dataset, config.cities)
    findings: list[Finding] = []
    for rule_id, rule in REGISTRY.items():
        settings = config.rules[rule_id]
        if settings.enabled:
            findings.extend(rule.detect(ctx, settings.params))
    scores = score_transactions(dataset, findings, config)
    return Analysis(
        dataset,
        config,
        ctx,
        tuple(findings),
        scores,
        score_accounts(dataset, findings, scores, config),
        tuple(build_cases(ctx, findings, scores, config)),
    )
