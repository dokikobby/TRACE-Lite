"""Each rule: a scenario it must find and a similar one it must not."""

import pytest
from helpers import Builder, rules_for

NIGHT = 15 * 60  # START is 12:00, so this is 03:00


def found(analysis, rule_id):
    return [f for f in analysis.findings if f.rule_id == rule_id]


def chain(b, amounts=(300000, 290000, 280000), gap=20, accounts="ABCDEFG", age=900):
    return [b.add(accounts[n], accounts[n + 1], a, n * gap, age=age) for n, a in enumerate(amounts)]


def test_chain_is_found_with_every_step_and_role():
    b = Builder().background()
    ids = chain(b)
    finding, = found(b.run(), "chain")
    assert list(finding.tx_reasons) == ids
    assert finding.roles == {"A": "initiator", "B": "intermediary", "C": "intermediary", "D": "final_receiver"}


@pytest.mark.parametrize("change", [
    dict(gap=90),                               # too slow
    dict(amounts=(300000, 150000, 75000)),      # half is kept at each step
    dict(amounts=(300000, 310000, 320000)),     # more goes out than came in
    dict(amounts=(300000, 290000)),             # only one intermediary
    dict(amounts=(9000, 8900, 8800)),           # small everyday sums
])
def test_chain_near_misses(change):
    b = Builder().background()
    chain(b, **change)
    assert not found(b.run(), "chain")


def test_chain_respects_time_order():
    b = Builder().background()
    b.add("A", "B", 300000, 40)
    b.add("B", "C", 290000, 20)
    b.add("C", "D", 280000, 0)
    assert not found(b.run(), "chain")


def split(b, regroup=True):
    ids = [b.add("A", "HUB", 900000, 0)]
    ids += [b.add("HUB", f"M{n}", 290000, 5 + n) for n in range(3)]
    if regroup:
        ids += [b.add(f"M{n}", "END", 280000, 20 + n) for n in range(3)]
    return ids


def test_split_and_regroup():
    b = Builder().background()
    ids = split(b)
    finding, = found(b.run(), "split_merge")
    assert set(finding.tx_reasons) == set(ids)


def test_split_without_regrouping_is_not_a_pattern():
    b = Builder().background()
    split(b, regroup=False)
    assert not found(b.run(), "split_merge")


def test_cycle_and_plain_refund():
    b = Builder().background()
    ids = [b.add("A", "B", 200000, 0), b.add("B", "C", 198000, 300), b.add("C", "A", 196000, 700)]
    finding, = found(b.run(), "cycle")
    assert list(finding.tx_reasons) == ids
    refund = Builder().background()
    refund.add("A", "B", 200000, 0)
    refund.add("B", "A", 200000, 300)
    assert not found(refund.run(), "cycle")


def collect(b, people=6, forward=True, amount=20000):
    ids = [b.add(f"PERSON{n}", "BOX", amount, n * 60) for n in range(people)]
    if forward:
        ids.append(b.add("BOX", "BOSS", people * amount * 0.95, people * 60 + 30, age=5))
    return ids


def test_collector():
    b = Builder().background()
    ids = collect(b)
    finding, = found(b.run(), "collector")
    assert set(finding.tx_reasons) == set(ids)
    assert finding.roles["BOX"] == "collector" and finding.roles["PERSON0"] == "depositor"


@pytest.mark.parametrize("change", [dict(forward=False), dict(people=3)])
def test_collector_near_misses(change):
    b = Builder().background()
    collect(b, **change)
    assert not found(b.run(), "collector")


def test_near_limit():
    b = Builder().background()
    ids = [b.add("A", "B", a, n * 30) for n, a in enumerate((49900, 49700, 49800))]
    finding, = found(b.run(), "near_limit")
    assert set(finding.tx_reasons) == set(ids)


@pytest.mark.parametrize("amounts, receivers", [
    ((49900, 49800), "BB"), ((50000, 50000, 50000), "BBB"),
    ((45000, 45000, 45000), "BBB"), ((49900, 49800, 49700), "BCD"),
])
def test_near_limit_near_misses(amounts, receivers):
    b = Builder().background()
    for n, (amount, receiver) in enumerate(zip(amounts, receivers)):
        b.add("A", receiver, amount, n * 30)
    assert not found(b.run(), "near_limit")


def test_night_burst_and_same_burst_by_day():
    for start, expected in ((NIGHT, 1), (0, 0)):
        b = Builder().background()
        for n in range(5):
            b.add("A", f"R{n}", 60000, start + n * 3)
        assert len(found(b.run(), "night_burst")) == expected


def test_single_night_payment_stays_low():
    b = Builder().background()
    tx = b.add("PERSON1", "SHOP1", 9000, NIGHT)
    score = b.run().transactions[tx]
    assert score.level == "низкий" and "03:00" in score.reasons[0]


def test_impossible_travel_marks_only_the_second_operation():
    b = Builder().background()
    first = b.add("A", "SHOP1", 5000, 0, city="Астана")
    second = b.add("A", "SHOP2", 7000, 20, city="Шымкент")
    result = b.run()
    finding, = found(result, "impossible_travel")
    assert list(finding.tx_reasons) == [second] and finding.evidence == (first,)
    assert result.transactions[first].level == "низкий"


@pytest.mark.parametrize("minutes, city", [(600, "Шымкент"), (20, "Астана"), (20, "Неизвестный")])
def test_possible_or_unknown_travel_is_ignored(minutes, city):
    b = Builder().background()
    b.add("A", "SHOP1", 5000, 0, city="Астана")
    b.add("A", "SHOP2", 7000, minutes, city=city)
    assert not found(b.run(), "impossible_travel")


def test_amounts_follow_the_senders_own_habits():
    b = Builder().background()
    b.ordinary("RICH", (700000, 800000, 750000, 720000))
    usual = b.add("RICH", "SHOP1", 760000, 0)
    unusual = b.add("PERSON1", "SHOP1", 760000, 0)
    result = b.run()
    assert rules_for(result, usual) == set()
    assert "extreme_amount" in rules_for(result, unusual)


def test_payroll_is_context_but_pass_through_payout_is_not():
    b = Builder().background()
    for n in range(12):
        b.add("FIRM", f"PERSON{n}", 250000, n * 4)
    assert found(b.run(), "payout_batch")
    b = Builder().background()
    b.add("A", "FIRM", 3000000, -30)
    for n in range(12):
        b.add("FIRM", f"PERSON{n}", 240000, n * 4)
    assert not found(b.run(), "payout_batch")


def test_missing_optional_columns_do_not_break_rules():
    b = Builder().background()
    chain(b, age=None)
    b.add("A", "SHOP1", 5000, 0, city=None)
    assert found(b.run(), "chain")


def test_self_transfers_do_not_create_patterns():
    b = Builder().background()
    for n in range(6):
        b.add("A", "A", 300000, n * 5)
    assert not [f for f in b.run().findings if f.rule_id in {"chain", "cycle", "split_merge", "collector"}]
