"""Innocent look-alikes must stay out of High; the real pattern next to them must not."""

import random

import pytest
from helpers import Builder, rules_for
from test_rules import NIGHT, chain, collect, found, split


# --- split and merge -------------------------------------------------------

def test_unrelated_payment_is_not_part_of_the_split():
    b = Builder().background()
    ids = split(b)
    coffee = b.add("HUB", "SHOP1", 4000, 6)
    result = b.run()
    finding, = found(result, "split_merge")
    assert set(finding.tx_reasons) == set(ids) and "SHOP1" not in finding.roles
    assert result.transactions[coffee].level == "низкий"
    assert all(result.transactions[i].level == "высокий" for i in ids)


def test_a_large_part_that_was_held_back_still_counts():
    b = Builder().background()
    ids = [b.add("A", "HUB", 900000, 0)]
    ids += [b.add("HUB", f"M{n}", 290000, 5 + n) for n in range(3)]
    ids += [b.add(f"M{n}", "END", 280000, 20 + n) for n in range(2)]  # M2 keeps its part
    finding, = found(b.run(), "split_merge")
    assert set(finding.tx_reasons) == set(ids) and finding.roles["M2"] == "intermediary"


# --- impossible travel -----------------------------------------------------

def travel(channels, cities=("Астана", "Шымкент")):
    b = Builder().background()
    ids = [
        b.add("A", f"SHOP{n}", 7000, n * 20, city=city, channel=channel)
        for n, (channel, city) in enumerate(zip(channels, cities))
    ]
    return ids, found(b.run(), "impossible_travel")


@pytest.mark.parametrize("channels", [("web", "card"), ("card", "web"), ("web", "web"), (" WEB ", "card")])
def test_online_payment_from_another_city_is_not_travel(channels):
    assert not travel(channels)[1]


@pytest.mark.parametrize("channels", [("card", "card"), ("atm", "card"), ("mobile", "mobile"), (None, None)])
def test_other_channels_still_show_impossible_travel(channels):
    ids, findings = travel(channels)
    finding, = findings
    assert list(finding.tx_reasons) == [ids[1]]


def test_online_payment_does_not_hide_a_real_jump():
    ids, findings = travel(("card", "web", "card"), ("Астана", "Алматы", "Шымкент"))
    finding, = findings
    assert list(finding.tx_reasons) == [ids[2]] and finding.evidence == (ids[0],)


@pytest.mark.parametrize("cities", [("Астана", "Шымкент"), ("Актобе", "Алматы"), ("Актобе", "Шымкент")])
@pytest.mark.parametrize("minutes", [0, 1, 15, 45])
@pytest.mark.parametrize("channel", ["card", "atm", "mobile", None])
def test_impossible_travel_alone_is_never_high(cities, minutes, channel):
    """City must not be the only reason for a High score."""
    b = Builder().background()
    b.add("A", "SHOP1", 7000, 0, city=cities[0], channel=channel)
    second = b.add("A", "SHOP2", 7000, minutes, city=cities[1], channel=channel)
    result = b.run()
    score = result.transactions[second]
    assert [(c.rule_id, c.points) for c in score.contributions] == [("impossible_travel", 60)]
    assert (score.value, score.level) == (60, "средний")
    assert {s.level for s in result.transactions.values()} == {"низкий", "средний"}
    assert "высокий" not in {s.level for s in result.accounts.values()}


def test_repeated_impossible_travel_alone_is_never_high():
    b = Builder().background()
    ids = [b.add("A", f"SHOP{n}", 7000, n * 20, city=("Астана", "Шымкент")[n % 2], channel="card") for n in range(2)]
    ids += [b.add("A", f"SHOP{n}", 7000, 3000 + n * 20, city=("Актобе", "Алматы")[n % 2], channel="card") for n in range(2)]
    result = b.run()
    assert len(found(result, "impossible_travel")) == 2
    assert max(result.transactions[i].value for i in ids) == 60
    assert result.accounts["A"].level == "средний"


# --- night burst -----------------------------------------------------------

def night(amount, people=5):
    b = Builder().background()
    ids = [b.add("PERSON1", f"BAR{n}", amount, NIGHT + n * 9, channel="card") for n in range(people)]
    result = b.run()
    return found(result, "night_burst"), {result.transactions[i].level for i in ids}


def test_evening_out_is_not_a_night_burst():
    assert night(6000) == ([], {"низкий"})


@pytest.mark.parametrize("amount, expected", [(9999, 0), (10000, 1), (60000, 1)])
def test_night_burst_starts_at_a_total_of_50000(amount, expected):
    findings, levels = night(amount)
    assert len(findings) == expected and ("высокий" in levels) == bool(expected)


# --- every strong pattern still works --------------------------------------

def _cycle(b, k):
    return [b.add("A", "B", 200000 * k, 0), b.add("B", "C", 198000 * k, 300), b.add("C", "A", 196000 * k, 700)]


def _near_limit(b, k):
    return [b.add("A", "B", a, n * 30) for n, a in enumerate((49900, 49700, 49800))]


def _night_burst(b, k):
    return [b.add("A", f"R{n}", 20000 * k, NIGHT + n * 3) for n in range(5)]


def _travel(b, k):
    b.add("A", "SHOP1", 5000, 0, city="Астана", channel="card")
    return [b.add("A", "SHOP2", 7000 * k, 20, city="Шымкент", channel="card")]


PATTERNS = {
    "chain": lambda b, k: chain(b, tuple(round(a * k) for a in (300000, 290000, 280000))),
    "split_merge": lambda b, k: split(b),
    "cycle": _cycle,
    "collector": lambda b, k: collect(b),
    "near_limit": _near_limit,
    "night_burst": _night_burst,
    "impossible_travel": _travel,
}


@pytest.mark.parametrize("seed", range(3))
@pytest.mark.parametrize("rule_id", PATTERNS)
def test_all_seven_strong_patterns_are_still_flagged(rule_id, seed):
    """Six are High alone. Impossible travel rests on the city, so alone it is Medium."""
    expected = "средний" if rule_id == "impossible_travel" else "высокий"
    b = Builder().background()
    ids = PATTERNS[rule_id](b, random.Random(seed).uniform(0.7, 1.6))
    result = b.run()
    for tx_id in ids:
        assert rule_id in rules_for(result, tx_id)
        assert result.transactions[tx_id].level == expected
    others = [s for i, s in result.transactions.items() if i not in ids]
    assert {s.level for s in others} == {"низкий"}
