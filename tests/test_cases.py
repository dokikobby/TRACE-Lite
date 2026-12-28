from helpers import Builder
from test_rules import NIGHT, chain, collect


def test_chain_becomes_one_explained_case_in_time_order():
    b = Builder().background()
    ids = chain(b)
    case, = b.run().cases
    assert [t.id for t in case.transactions] == ids
    assert set(case.membership) == set(ids) and all(case.membership.values())
    assert set(case.roles) == {"A", "B", "C", "D"}
    assert case.level == "высокий" and not case.joins


def two_series(gap_minutes):
    b = Builder().background()
    for n in range(3):
        b.add("A", "B", 99800, n * 20)
        b.add("B", "C", 49800, gap_minutes + n * 20)
    return b.run().cases


def test_patterns_with_a_shared_key_account_are_joined_with_a_reason():
    case, = two_series(3 * 24 * 60)
    assert len(case.transactions) == 6
    assert len(case.joins) == 1 and "B" in case.joins[0]


def test_distant_patterns_stay_separate():
    assert len(two_series(40 * 24 * 60)) == 2


def test_a_shared_payer_does_not_join_cases():
    b = Builder().background()
    collect(b)
    chain(b, accounts=["PERSON0", "Q", "R", "S"])
    for n in range(5):
        b.add("NIGHTOWL", "PERSON0" if n == 0 else f"R{n}", 60000, NIGHT + n * 3)
    assert len(b.run().cases) == 3


def test_transaction_belongs_to_one_case_only():
    b = Builder().background()
    collect(b)
    chain(b, accounts=["BOSS", "Q", "R", "S"])
    ids = [t.id for c in b.run().cases for t in c.transactions]
    assert len(ids) == len(set(ids))


def test_single_signals_are_not_cases():
    b = Builder().background()
    b.add("PERSON1", "SHOP1", 5000000, 0)
    assert not b.run().cases
