"""Rule registry. To add a rule, append it to a module's RULES list."""

from . import behaviour, network
from .base import CONTEXT, PATTERN, SUPPORT, Rule

REGISTRY: dict[str, Rule] = {rule.id: rule for rule in (*network.RULES, *behaviour.RULES)}

__all__ = ["CONTEXT", "PATTERN", "REGISTRY", "SUPPORT", "Rule"]
