"""Load and validate settings. Missing values fall back to safe defaults."""

from __future__ import annotations

import copy
import hashlib
import json
from dataclasses import dataclass
from pathlib import Path

from . import APP_VERSION, model
from .rules import PATTERN, REGISTRY

CONFIG_DIR = Path(__file__).resolve().parent.parent / "config"

DEFAULTS = {
    "rules_version": "1.3.1",
    "limits": {
        "support_only_max": 60,
        "support_with_pattern_max": 15,
        "extra_pattern_points": 5,
        "amount_without_movement_max": 69,
    },
    "suppressed_by": {
        "transit": ["chain", "split_merge", "cycle", "collector"],
        "unusual_amount": ["extreme_amount"],
        "night": ["night_burst"],
        "rapid_series": ["night_burst", "split_merge", "payout_batch"],
    },
    "role_weights": {
        model.INITIATOR: 0.9,
        model.INTERMEDIARY: 1.0,
        model.FINAL_RECEIVER: 0.9,
        model.COLLECTOR: 1.0,
        model.DEPOSITOR: 0.55,
        model.SERIES_SENDER: 1.0,
        model.SERIES_RECEIVER: 0.95,
        model.BURST_RECIPIENT: 0.55,
        model.SENDER: 1.0,
        model.RECEIVER: 0.3,
    },
    "cases": {"max_gap_days": 14},
}

# Without a strong pattern these totals must stay below the High level (70).
CAPPED_BELOW_HIGH = ("support_only_max", "amount_without_movement_max")


class ConfigError(ValueError):
    """Settings are unusable. The message says which value is wrong."""


@dataclass(frozen=True)
class RuleSettings:
    enabled: bool
    points: int
    params: dict


@dataclass(frozen=True)
class Config:
    rules_version: str
    limits: dict
    suppressed_by: dict
    role_weights: dict
    cases: dict
    rules: dict[str, RuleSettings]
    cities: dict[str, list[float]]
    fingerprint: str


def load_config(directory: Path | None = None) -> Config:
    directory = directory or CONFIG_DIR
    return build_config(
        _read(directory / "scoring.json", {}), _read(directory / "cities.json", {})
    )


def load_columns(directory: Path | None = None) -> dict:
    from .ingest import OPTIONAL, REQUIRED

    raw = _read((directory or CONFIG_DIR) / "columns.json", {})
    columns = _section(raw, "columns", {f: [f] for f in REQUIRED + OPTIONAL})
    for field, names in columns.items():
        if not isinstance(names, list) or not all(isinstance(n, str) and n for n in names):
            raise ConfigError(f"columns.{field}: нужен список названий")
    formats = raw.get("timestamp_formats", [])
    if not isinstance(formats, list) or not all(isinstance(f, str) for f in formats):
        raise ConfigError("timestamp_formats: нужен список строк")
    max_rows = raw.get("max_rows", 200000)
    _number("max_rows", max_rows, 1, 10_000_000)
    return {"columns": columns, "timestamp_formats": formats, "max_rows": int(max_rows)}


def build_config(raw: dict, cities: dict | None = None) -> Config:
    known = {*DEFAULTS, "rules"}
    unknown = set(raw) - known
    if unknown:
        raise ConfigError("Неизвестные разделы настроек: " + ", ".join(sorted(unknown)))

    version = raw.get("rules_version", DEFAULTS["rules_version"])
    if not isinstance(version, str) or not version.strip():
        raise ConfigError("rules_version: нужна непустая строка")

    limits = _section(raw, "limits", DEFAULTS["limits"])
    for name, value in limits.items():
        # Weak signs alone must never reach the High level (70).
        _number(f"limits.{name}", value, 0, 69 if name in CAPPED_BELOW_HIGH else 100)
        _whole(f"limits.{name}", value)

    weights = _section(raw, "role_weights", DEFAULTS["role_weights"])
    for name, value in weights.items():
        _number(f"role_weights.{name}", value, 0, 1)

    cases = _section(raw, "cases", DEFAULTS["cases"])
    _number("cases.max_gap_days", cases["max_gap_days"], 0, 3650)

    suppressed = raw.get("suppressed_by", DEFAULTS["suppressed_by"])
    if not isinstance(suppressed, dict):
        raise ConfigError("suppressed_by: нужен раздел с настройками")
    for rule_id, others in suppressed.items():
        if rule_id not in REGISTRY or not isinstance(others, list) or set(others) - set(REGISTRY):
            raise ConfigError(f"suppressed_by.{rule_id}: неизвестное правило")

    rules = _rules(raw.get("rules", {}))
    cities = _cities(cities or {})
    resolved = {
        "app": APP_VERSION,
        "rules_version": version,
        "limits": limits,
        "suppressed_by": suppressed,
        "role_weights": weights,
        "cases": cases,
        "rules": {k: [v.enabled, v.points, v.params] for k, v in rules.items()},
        "cities": cities,
    }
    text = json.dumps(resolved, sort_keys=True, ensure_ascii=False)
    return Config(
        version, limits, copy.deepcopy(suppressed), weights, cases, rules, cities,
        hashlib.sha256(text.encode()).hexdigest(),
    )


def _rules(raw: dict) -> dict[str, RuleSettings]:
    if not isinstance(raw, dict):
        raise ConfigError("rules: нужен раздел с настройками")
    unknown = set(raw) - set(REGISTRY)
    if unknown:
        raise ConfigError("Неизвестные правила: " + ", ".join(sorted(unknown)))
    result = {}
    for rule_id, rule in REGISTRY.items():
        item = raw.get(rule_id, {})
        if not isinstance(item, dict) or set(item) - {"enabled", "points", "params"}:
            raise ConfigError(f"rules.{rule_id}: допустимы только enabled, points, params")
        enabled = item.get("enabled", True)
        if not isinstance(enabled, bool):
            raise ConfigError(f"rules.{rule_id}.enabled: нужно true или false")
        points = item.get("points", rule.points)
        # Weak signs and the size of a transfer alone must never reach High (70).
        strong = rule.kind == PATTERN and not rule.size_only
        _number(f"rules.{rule_id}.points", points, 0, 100 if strong else 69)
        _whole(f"rules.{rule_id}.points", points)
        params = _section(item, "params", rule.params, f"rules.{rule_id}.params")
        for name, value in params.items():
            _param(f"rules.{rule_id}.params.{name}", name, value)
        result[rule_id] = RuleSettings(enabled, int(points), params)
    return result


def _param(path: str, name: str, value) -> None:
    if name == "tiers":
        if not isinstance(value, list) or not value:
            raise ConfigError(f"{path}: нужен список пар [кратность, баллы]")
        for pair in value:
            if not isinstance(pair, list) or len(pair) != 2:
                raise ConfigError(f"{path}: нужен список пар [кратность, баллы]")
            _number(path, pair[0], 1, 1e6)
            _number(path, pair[1], 0, 69)
            _whole(path, pair[1])
    elif name == "limits":
        if not isinstance(value, list) or not value:
            raise ConfigError(f"{path}: нужен список чисел")
        for item in value:
            _number(path, item, 0.01, 1e15)
    elif name == "ignore_channels":
        if not isinstance(value, list) or not all(isinstance(v, str) and v.strip() for v in value):
            raise ConfigError(f"{path}: нужен список каналов")
    elif name.endswith("_share"):
        _number(path, value, 0, 1)
    elif name.endswith("_hour"):
        _number(path, value, 0, 24)
    elif name in ("min_history", "min_intermediaries", "min_transfers", "min_senders",
                  "min_receivers", "max_steps"):
        _number(path, value, 1, 1000)
        _whole(path, value)
    elif name == "max_age_days":
        _number(path, value, 0, 36500)
    else:
        _number(path, value, 0.01, 1e15)


def _cities(raw: dict) -> dict:
    if not isinstance(raw, dict):
        raise ConfigError("cities.json: нужен список городов с координатами")
    for city, point in raw.items():
        if not isinstance(point, list) or len(point) != 2:
            raise ConfigError(f"cities.{city}: нужны широта и долгота")
        _number(f"cities.{city}", point[0], -90, 90)
        _number(f"cities.{city}", point[1], -180, 180)
    return raw


def _section(raw: dict, name: str, defaults: dict, path: str = "") -> dict:
    values = raw.get(name, {})
    path = path or name
    if not isinstance(values, dict):
        raise ConfigError(f"{path}: нужен раздел с настройками")
    unknown = set(values) - set(defaults)
    if unknown:
        raise ConfigError(f"{path}: неизвестные настройки: " + ", ".join(sorted(unknown)))
    return copy.deepcopy({**defaults, **values})


def _number(path: str, value, low: float, high: float) -> None:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not low <= value <= high:
        raise ConfigError(f"{path}: нужно число от {low} до {high}, получено {value!r}")


def _whole(path: str, value) -> None:
    if value != int(value):
        raise ConfigError(f"{path}: нужно целое число, получено {value!r}")


def _read(path: Path, default):
    if not path.exists():
        return default
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise ConfigError(f"Не удалось прочитать {path.name}: {error}") from error
    if not isinstance(data, dict):
        raise ConfigError(f"{path.name}: ожидался объект JSON")
    return data
