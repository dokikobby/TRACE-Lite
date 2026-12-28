import pytest
from helpers import Builder, rules_for
from test_rules import NIGHT, chain, collect, split

from trace_lite.rules import REGISTRY
from trace_lite.scoring import level


@pytest.mark.parametrize("value, name", [
    (0, "низкий"), (39, "низкий"), (40, "средний"), (69, "средний"), (70, "высокий"), (100, "высокий"),
])
def test_exact_level_boundaries(value, name):
    assert level(value) == name


def everything():
    b = Builder().background()
    chain(b, age=5)
    split(b)
    collect(b)
    for n in range(5):
        b.add("NIGHTOWL", f"R{n}", 60000, NIGHT + n * 3)
    return b


def test_every_score_is_explained_and_adds_up():
    result = everything().run()
    for score in (*result.transactions.values(), *result.accounts.values()):
        assert 0 <= score.value <= 100
        assert score.value == sum(c.points for c in score.contributions)
        assert score.level == level(score.value)
        assert 1 <= len(score.reasons) <= 3 and all(score.reasons)


def test_ordinary_transactions_stay_low():
    result = Builder().background(30).run()
    assert {s.level for s in result.transactions.values()} == {"низкий"}
    assert {s.level for s in result.accounts.values()} == {"низкий"}
    assert not result.cases


def test_all_weak_signs_together_never_reach_high():
    b = Builder().background()
    b.add("A", "NEW", 450000, NIGHT, age=2)
    b.add("NEW", "SHOP1", 440000, NIGHT + 10, age=2)
    result = b.run()
    last = result.transactions[b.txs[-1].id]
    assert len(rules_for(result, last.subject)) >= 4
    assert last.value == 60 and last.level == "средний"


def test_overlapping_patterns_add_little_and_are_capped():
    b = Builder().background()
    ids = chain(b, (900000, 890000, 880000), age=3)
    score = b.run().transactions[ids[1]]
    points = {c.rule_id: c.points for c in score.contributions}
    assert points["chain"] == 80 and points["extreme_amount"] == 5
    assert "transit" not in points and "unusual_amount" not in points
    assert score.value <= 100


def test_one_large_purchase_below_the_extreme_limit_is_medium():
    """A car or tuition payment needs a look, not an alarm."""
    b = Builder().background()
    tx = b.add("PERSON1", "DEALER", 400000, 0)
    assert b.run().transactions[tx].level == "средний"


def test_payroll_and_group_gift_are_not_flagged():
    b = Builder().background(20)
    pay = [b.add("FIRM", f"PERSON{n}", 150000 + n * 9000, n * 3) for n in range(16)]
    gift = [b.add(f"PERSON{n}", "FRIEND", 5000, 3000 + n * 40) for n in range(12)]
    result = b.run()
    assert {result.transactions[i].level for i in pay + gift} == {"низкий"}
    assert "выплату" in result.transactions[pay[0]].reasons[0]


def test_payer_is_not_scored_like_the_collector():
    b = Builder().background()
    collect(b)
    accounts = b.run().accounts
    assert accounts["BOX"].level == "высокий"
    assert accounts["PERSON0"].level == "средний"
    assert "пострадавший" in accounts["PERSON0"].reasons[0]


def test_receiver_of_a_risky_payment_is_not_high():
    b = Builder().background()
    b.add("PERSON1", "SHOP1", 5000000, 0)
    assert b.run().accounts["SHOP1"].level == "низкий"


@pytest.mark.parametrize("rule_id", ["chain", "split_merge", "collector", "night_burst"])
def test_disabling_a_rule_changes_only_its_own_transactions(rule_id):
    before = everything().run()
    after = everything().run(rules={rule_id: {"enabled": False}})
    touched = {t for f in before.findings if f.rule_id == rule_id for t in f.tx_reasons}
    changed = {i for i, s in before.transactions.items() if after.transactions[i].value != s.value}
    assert changed and changed <= touched


def test_weights_come_from_config():
    b = Builder().background()
    ids = chain(b, (120000, 118000, 116000))
    low = b.run(rules={"chain": {"points": 10}}).transactions[ids[0]].value
    assert b.run().transactions[ids[0]].value - low == 70


# The strongest size settings the config accepts, with its own overlap list removed.
STRONGEST_SIZE = {
    "rules": {"extreme_amount": {"points": 69}, "unusual_amount": {"params": {"tiers": [[3, 69]]}}},
    "suppressed_by": {},
}


def size_lines(score):
    return [c for c in score.contributions if c.rule_id != "limit" and REGISTRY[c.rule_id].size_only]


@pytest.mark.parametrize("settings", [{}, STRONGEST_SIZE])
@pytest.mark.parametrize("amount", [500000, 5000000, 10**12])
def test_size_alone_is_never_high(amount, settings):
    b = Builder().background()
    tx = b.add("PERSON1", "DEALER", amount, 0)
    result = b.run(**settings)
    score = result.transactions[tx]
    assert score.level == "средний" and len(size_lines(score)) == 1
    assert "высокий" not in {s.level for s in result.accounts.values()}


@pytest.mark.parametrize("evidence", [{"minute": NIGHT}, {"age": 5}, {"minute": NIGHT, "age": 5}])
def test_size_with_night_or_a_new_account_is_never_high(evidence):
    """A car can be bought at night or from a new account."""
    b = Builder().background()
    tx = b.add("PERSON1", "DEALER", 5000000, **evidence)
    result = b.run()
    score = result.transactions[tx]
    assert score.value == 69 and score.level == "средний"
    assert len(size_lines(score)) == 1 and score.contributions[-1].rule_id == "limit"
    assert score.value == sum(c.points for c in score.contributions)
    assert "высокий" not in {s.level for s in result.accounts.values()}


def test_size_with_fast_forwarding_can_still_be_high():
    b = Builder().background()
    b.add("PERSON1", "MULE", 5000000, 0)
    passed_on = b.add("MULE", "NEXT", 4900000, 15, age=5)
    result = b.run()
    assert rules_for(result, passed_on) >= {"transit", "extreme_amount", "new_sender"}
    assert result.transactions[passed_on].level == "высокий"


def test_size_is_counted_once_next_to_a_pattern():
    b = Builder().background()
    ids = chain(b, (900000, 890000, 880000))
    result = b.run(**STRONGEST_SIZE)
    for tx in ids:
        assert {"extreme_amount", "unusual_amount"} <= rules_for(result, tx)
        assert len(size_lines(result.transactions[tx])) == 1
