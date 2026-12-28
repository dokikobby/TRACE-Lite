import json

import pytest

from trace_lite.config import CONFIG_DIR, ConfigError, build_config, load_config


def test_shipped_file_matches_safe_defaults():
    cities = json.loads((CONFIG_DIR / "cities.json").read_text(encoding="utf-8"))
    assert load_config().fingerprint == build_config({}, cities).fingerprint


def test_missing_files_fall_back_to_defaults(tmp_path):
    assert load_config(tmp_path).rules["chain"].points == 80


def test_fingerprint_changes_with_any_setting():
    assert build_config({}).fingerprint != build_config({"rules": {"chain": {"points": 81}}}).fingerprint


@pytest.mark.parametrize("raw", [
    {"unknown": 1},
    {"rules_version": ""},
    {"rules": {"no_such_rule": {}}},
    {"rules": {"chain": {"points": 101}}},
    {"rules": {"chain": {"points": "80"}}},
    {"rules": {"chain": {"points": True}}},
    {"rules": {"chain": {"points": float("nan")}}},
    {"rules": {"chain": {"enabled": "yes"}}},
    {"rules": {"chain": {"params": {"min_share": 1.5}}}},
    {"rules": {"chain": {"params": {"typo": 1}}}},
    {"rules": {"near_limit": {"params": {"limits": []}}}},
    {"rules": {"unusual_amount": {"params": {"tiers": [[3, 90]]}}}},
    {"rules": {"transit": {"points": 70}}},
    {"rules": {"extreme_amount": {"points": 70}}},
    {"limits": {"support_only_max": 70}},
    {"limits": {"amount_without_movement_max": 70}},
    {"rules": {"impossible_travel": {"params": {"ignore_channels": "web"}}}},
    {"rules": {"impossible_travel": {"params": {"ignore_channels": [""]}}}},
    {"rules": {"night_burst": {"params": {"min_total": -1}}}},
    {"suppressed_by": {"transit": ["no_such_rule"]}},
    {"role_weights": {"sender": 2}},
])
def test_invalid_settings_are_rejected(raw):
    with pytest.raises(ConfigError):
        build_config(raw)


def test_broken_json_is_reported(tmp_path):
    (tmp_path / "scoring.json").write_text("{broken", encoding="utf-8")
    with pytest.raises(ConfigError, match="scoring.json"):
        load_config(tmp_path)
