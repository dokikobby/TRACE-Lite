"""The contract every rule follows."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field

from ..features import Context
from ..model import Finding

PATTERN = "pattern"  # a strong pattern: can take a score to the High level
SUPPORT = "support"  # a weak sign: adds points, never enough alone for High
CONTEXT = "context"  # explains ordinary-looking activity: no points


@dataclass(frozen=True)
class Rule:
    id: str
    title: str
    description: str
    kind: str
    points: int
    detect: Callable[[Context, dict], list[Finding]]
    params: dict = field(default_factory=dict)  # safe defaults
    links_cases: bool = False  # may join transactions into a case
    original: bool = False  # not among the organizers' examples
    size_only: bool = False  # looks only at the amount: never enough alone for High
    profile_only: bool = False  # rests on the city or account age: never enough for High
    relay: bool = False  # a weak sign, but it shows money being passed on

    @property
    def shows_movement(self) -> bool:
        """Says how money or an account moved, not only how much, when or how new."""
        return self.relay or (self.kind == PATTERN and not self.size_only)
