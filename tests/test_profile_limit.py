"""City, account age and channel never make a score High, alone or together."""

import itertools

import pytest
from helpers import Builder, rules_for
from test_rules import NIGHT

from trace_lite.config import load_config
from trace_lite.model import Finding
from trace_lite.rules import REGISTRY
from trace_lite.scoring import _score_one

PROFILE = {"impossible_travel", "new_sender", "new_receiver"}


def history(b, account, amount, age):
    """Make `amount` the usual one for the account."""
    for n in range(4):
        b.add(account, f"SHOP{n}", amount, -9000 + n * 1500, age=age)


def city_jump(age=20, amount=120000, usual=None, minute=0, new_receiver=False, channel="card"):
    """Two payments of one account, 20 minutes and about 1290 km apart."""
    b = Builder().background()
    history(b, "A", usual or amount, age)
    if new_receiver:
        history(b, "FRESH", 9000, 10)
    b.add("A", "SHOP7", amount, minute, "Актобе", age, channel)
    receiver = "FRESH" if new_receiver else "SHOP8"
    return b, b.add("A", receiver, amount, minute + 20, "Шымкент", age, channel)


# --- ordinary explanations stay below High ---------------------------------

@pytest.mark.parametrize("channel", ["card", "atm", "mobile", None])
@pytest.mark.parametrize(
    "age,new_receiver,uncapped", [(800, False, 60), (20, False, 70), (800, True, 65), (20, True, 75)]
)
def test_city_and_age_together_are_never_high(age, new_receiver, uncapped, channel):
    b, tx = city_jump(age, new_receiver=new_receiver, channel=channel)
    result = b.run()
    score = result.transactions[tx]
    assert {c.rule_id for c in score.contributions if c.points > 0} <= PROFILE
    assert (score.value, score.level) == (min(uncapped, 69), "средний")
    assert result.accounts["A"].level == "средний"
    assert score.value == sum(c.points for c in score.contributions)
    assert (score.contributions[-1].rule_id == "limit") == (uncapped > 69)


def test_payout_of_a_new_company_from_two_cities_is_not_high():
    b = Builder().background()
    history(b, "A", 120000, 20)
    ids = [
        b.add("A", f"WORKER{n}", 120000, n * 3, "Актобе" if n < 5 else "Шымкент", 20, "card")
        for n in range(10)
    ]
    result = b.run()
    assert {"payout_batch", "impossible_travel", "new_sender"} <= rules_for(result, ids[5])
    assert max(result.transactions[i].value for i in ids) == 69
    assert result.accounts["A"].level == "средний"


def test_new_accounts_and_an_online_city_stay_low():
    b, tx = city_jump(new_receiver=True, channel="web")
    assert b.run().transactions[tx].value == 15


def test_a_larger_weight_cannot_lift_the_limit():
    b, tx = city_jump(new_receiver=True)
    result = b.run(rules={"impossible_travel": {"points": 100}})
    assert result.transactions[tx].value == 69


# --- an independent sign still gives High ----------------------------------

@pytest.mark.parametrize(
    "rule_id,story", [("unusual_amount", {"usual": 30000}), ("night", {"minute": NIGHT})]
)
def test_unusual_amount_or_night_still_gives_high(rule_id, story):
    b, tx = city_jump(**story)
    result = b.run()
    assert rule_id in rules_for(result, tx)
    assert (result.transactions[tx].value, result.transactions[tx].level) == (75, "высокий")


def test_series_still_gives_high():
    b = Builder().background()
    history(b, "A", 120000, 20)
    ids = [
        b.add("A", f"SHOP{n}", 120000, n * 3, ("Актобе", "Шымкент")[n % 2], 20, "card") for n in range(4)
    ]
    result = b.run()
    assert "rapid_series" in rules_for(result, ids[1])
    assert result.transactions[ids[1]].value == 75


def test_transit_and_chain_still_give_high():
    b = Builder().background()
    history(b, "A", 300000, 20)
    b.add("A", "SHOP5", 300000, -5, "Актобе", 20, "card")
    b.add("P", "A", 300000, 0)
    passed_on = b.add("A", "Q", 295000, 20, "Шымкент", 20, "card")
    result = b.run()
    assert "transit" in rules_for(result, passed_on)
    assert result.transactions[passed_on].value == 75
    b.add("Q", "Z", 290000, 40)
    result = b.run()
    assert "chain" in rules_for(result, passed_on)
    assert result.transactions[passed_on].value >= 85


# --- every combination -----------------------------------------------------

def test_no_combination_of_rules_breaks_the_limit():
    config = load_config()
    for size in range(1, len(REGISTRY) + 1):
        for rules in itertools.combinations(REGISTRY, size):
            score = _score_one("T", [Finding(r, r, {"T": r}) for r in rules], config)
            assert score.value == sum(c.points for c in score.contributions)
            if score.level == "высокий":
                assert {c.rule_id for c in score.contributions if c.points > 0} - PROFILE, rules
