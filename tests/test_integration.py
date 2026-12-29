"""The organizer file end to end, plus files the rules were not tuned on."""

import csv
import dataclasses
import io
import json
import random
from collections import Counter
from pathlib import Path

import pytest
from helpers import Builder

import export_results
from trace_lite.config import load_columns, load_config
from trace_lite.graph import build_graph, neighbourhood
from trace_lite.ingest import load_csv
from trace_lite.model import Dataset
from trace_lite.pipeline import analyze
from trace_lite.report import account_report_csv, audit_json, results_csv
from trace_lite.rules import REGISTRY

ROOT = Path(__file__).resolve().parent.parent
DEMO = ROOT / "transactions.csv"


@pytest.fixture(scope="module")
def demo():
    return analyze(load_csv(DEMO.read_bytes(), load_columns()), load_config())


def test_results_file_format(demo):
    text = results_csv(demo)
    assert text.splitlines()[0] == "transaction_id,risk_score"
    rows = list(csv.reader(io.StringIO(text)))[1:]
    with DEMO.open(encoding="utf-8") as source:
        expected = [row["transaction_id"] for row in csv.DictReader(source)]
    assert [row[0] for row in rows] == expected
    assert len(rows) == len(set(expected)) == 1000
    assert all(len(row) == 2 and 0 <= int(row[1]) <= 100 for row in rows)


def test_committed_results_are_current(demo):
    """Regression: any scoring change must be re-exported on purpose."""
    assert (ROOT / "results.csv").read_text(encoding="utf-8") == results_csv(demo)


def test_demo_patterns_match_the_data_audit(demo):
    counts = Counter(rule for rule, _ in {(f.rule_id, i) for f in demo.findings for i in f.tx_reasons})
    expected = {"chain": 22, "split_merge": 7, "cycle": 7, "collector": 24, "near_limit": 16,
                "night_burst": 15, "impossible_travel": 4, "payout_batch": 48}
    assert {k: counts[k] for k in expected} == expected


def test_demo_likely_ordinary_groups_are_not_flagged(demo):
    txs = demo.dataset.transactions
    payroll = [t for t in txs if t.sender in {"ACC0094", "ACC0056", "ACC0033"}]
    gift = [t for t in txs if t.receiver == "ACC0058" and t.amount == 5000]
    assert len(payroll) == 48 and len(gift) == 13
    assert {demo.transactions[t.id].level for t in payroll + gift} == {"низкий"}


@pytest.mark.parametrize("tx_id", ["T000277", "T000357", "T000868", "T000927"])
def test_demo_large_transfers_without_other_evidence_are_medium(demo, tx_id):
    score = demo.transactions[tx_id]
    assert (score.value, score.level) == (60, "средний")
    assert [(c.rule_id, c.points) for c in score.contributions] == [("extreme_amount", 60)]
    assert demo.accounts[demo.context.by_id[tx_id].sender].level == "средний"
    assert f"{tx_id},60" in (ROOT / "results.csv").read_text(encoding="utf-8").splitlines()


def test_demo_city_jump_without_other_evidence_is_medium(demo):
    """City must not be the only reason for a High score."""
    score = demo.transactions["T000800"]
    assert (score.value, score.level) == (60, "средний")
    assert [(c.rule_id, c.points) for c in score.contributions] == [("impossible_travel", 60)]
    assert (demo.accounts["ACC0026"].value, demo.accounts["ACC0026"].level) == (60, "средний")
    assert "T000800,60" in (ROOT / "results.csv").read_text(encoding="utf-8").splitlines()
    for score in demo.transactions.values():
        if score.level == "высокий":
            assert {c.rule_id for c in score.contributions if c.points > 0} != {"impossible_travel"}


def test_demo_travel_weight_changes_only_travel_scores(demo):
    """Rules 1.3.0 lowered impossible travel from 72 to 60 and nothing else.

    Since 1.3.1 a city jump alone is limited to 69, whatever its weight.
    """
    config = load_config()
    old_rule = dataclasses.replace(config.rules["impossible_travel"], points=72)
    config = dataclasses.replace(config, rules={**config.rules, "impossible_travel": old_rule})
    old = analyze(demo.dataset, config)

    def changed(name):
        before, after = getattr(old, name), getattr(demo, name)
        return {k: (before[k].value, after[k].value) for k in after if before[k] != after[k]}

    assert changed("transactions") == {
        "T000181": (82, 70), "T000386": (82, 70), "T000583": (82, 70), "T000800": (69, 60)}
    assert changed("accounts") == {
        "ACC0026": (69, 60), "ACC0058": (82, 70), "ACC0069": (82, 70), "ACC0206": (82, 70),
        "ACC0021": (21, 18), "ACC0109": (25, 21), "ACC0145": (25, 21), "ACC0225": (25, 21)}
    assert old.cases == demo.cases and len(demo.cases) == 13


def test_demo_every_high_score_has_evidence_other_than_size(demo):
    levels = Counter(s.level for s in demo.transactions.values())
    assert levels == {"высокий": 94, "средний": 11, "низкий": 895}
    for score in demo.transactions.values():
        if score.level == "высокий":
            assert any(c.points > 0 and not REGISTRY[c.rule_id].size_only
                       for c in score.contributions if c.rule_id != "limit")


def test_same_input_gives_identical_audit(demo):
    again = analyze(load_csv(DEMO.read_bytes(), load_columns()), load_config())
    assert audit_json(again) == audit_json(demo)
    assert set(json.loads(audit_json(demo))["versions"]) == {
        "app_version", "rules_version", "config_sha256", "data_sha256"}


def test_row_order_does_not_matter(demo):
    rows = list(demo.dataset.transactions)
    random.Random(7).shuffle(rows)
    shuffled = analyze(Dataset(tuple(rows), "x"), demo.config)
    assert shuffled.transactions == demo.transactions
    assert shuffled.accounts == demo.accounts


def test_neighbourhood_steps(demo):
    graph = build_graph(demo.dataset.transactions)
    assert graph.number_of_edges() == 1000 and graph.number_of_nodes() == 205
    one, two = (neighbourhood(graph, "ACC0127", n) for n in (1, 2))
    assert one == {"ACC0214", "ACC0127", "ACC0108"} and one < two
    assert neighbourhood(graph, "missing", 2) == set()


def test_export_command(tmp_path, capsys):
    out, audit = tmp_path / "r.csv", tmp_path / "a.json"
    assert export_results.main([str(DEMO), "-o", str(out), "--audit", str(audit)]) == 0
    assert out.read_text(encoding="utf-8") == (ROOT / "results.csv").read_text(encoding="utf-8")
    assert json.loads(audit.read_text(encoding="utf-8"))["cases"]


def test_export_refuses_incomplete_files_and_overwriting(tmp_path, capsys):
    lines = DEMO.read_text(encoding="utf-8").splitlines()
    broken = tmp_path / "broken.csv"
    broken.write_text("\n".join([*lines[:20], "T999999,oops"]), encoding="utf-8")
    out = tmp_path / "r.csv"
    assert export_results.main([str(broken), "-o", str(out)]) == 1 and not out.exists()
    assert export_results.main([str(broken), "-o", str(broken)]) == 1
    assert "oops" in broken.read_text(encoding="utf-8")


def test_account_report(demo):
    text = account_report_csv(demo, "ACC0127")
    assert "T000435" in text and "Решение принимает человек" in text


def invented_file(seed):
    """Ordinary noise plus planted scenarios with random sizes and gaps."""
    rng = random.Random(seed)
    b = Builder()
    for n in range(80):
        for _ in range(rng.randint(2, 9)):
            minute = rng.randint(-40, 0) * 1440 + rng.randint(-240, 600)
            b.add(f"P{n}", f"SHOP{rng.randint(0, 20)}" if rng.random() < 0.6 else f"P{rng.randint(80, 140)}",
                  round(rng.lognormvariate(9.2, 0.6), -1) + 10, minute)
    planted = set()
    for c in range(3):  # chains
        amount, minute = rng.randint(150, 900) * 1000, c * 1440
        for step in range(rng.randint(3, 6)):
            planted.add(b.add(f"C{c}_{step}", f"C{c}_{step + 1}", amount, minute, age=rng.randint(3, 40)))
            amount, minute = round(amount * rng.uniform(0.92, 0.99), -2), minute + rng.randint(5, 50)
    base, amount = 5 * 1440, rng.randint(100, 400) * 1000  # circle
    for step in range(4):
        planted.add(b.add(f"R{step}", f"R{(step + 1) % 4}", amount * 0.98**step, base + step * 200))
    people, total = rng.randint(6, 14), 0  # collector
    for n in range(people):
        part = rng.randint(10, 50) * 1000
        total += part
        planted.add(b.add(f"P{n}", "BOX", part, 8 * 1440 + n * 70))
    planted.add(b.add("BOX", "BOSS", round(total * 0.9), 8 * 1440 + people * 70 + 45, age=6))
    for n in range(4):  # just below a limit
        planted.add(b.add("S1", "S2", 100000 - rng.randint(1, 15) * 100, 11 * 1440 + n * 40))
    ordinary_batch = {b.add("FIRM", f"P{n}", rng.randint(120, 400) * 1000, 12 * 1440 + n * 3) for n in range(20)}
    return b, planted, ordinary_batch


@pytest.mark.parametrize("seed", range(10))
def test_invented_files_with_other_accounts_and_sizes(seed):
    b, planted, batch = invented_file(seed)
    high = {i for i, s in b.run().transactions.items() if s.level == "высокий"}
    assert planted <= high, f"missed {len(planted - high)}"
    assert not batch & high
    assert len(high - planted) <= 2, f"false alarms: {len(high - planted)}"
