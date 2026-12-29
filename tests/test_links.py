"""Accounts shared between cases: navigation only, cautious, and no effect on results."""

import ast
import dataclasses
from pathlib import Path

import networkx as nx
import pytest
from helpers import Builder
from test_app import go, start
from test_rules import NIGHT, chain, collect

from trace_lite.config import load_columns, load_config
from trace_lite.ingest import load_csv
from trace_lite.links import CaseLinks
from trace_lite.pipeline import analyze
from trace_lite.report import audit_json, results_csv
from ui import pages

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture(scope="module")
def demo():
    return analyze(load_csv((ROOT / "transactions.csv").read_bytes(), load_columns(), "transactions.csv"), load_config())


@pytest.fixture(scope="module")
def links(demo):
    return CaseLinks(demo.cases)


def members(case):
    return {a for t in case.transactions for a in (t.sender, t.receiver)}


def test_demo_shared_accounts_and_the_cases_they_connect(links):
    assert {(s.account, a[-3:], b[-3:], s.weak) for a, b, s in links.pairs()} == {
        ("ACC0066", "452", "367", False), ("ACC0188", "689", "212", False),
        ("ACC0205", "142", "212", True), ("ACC0032", "274", "689", True), ("ACC0100", "274", "689", True),
    }


def test_direct_links_are_exactly_the_shared_accounts(demo, links):
    for case in demo.cases:
        expected = {c.id: members(case) & members(c) for c in demo.cases if c is not case and members(case) & members(c)}
        assert {d.case_id: {s.account for s in d.accounts} for d in links.direct(case.id)} == expected


def test_groups_match_connected_components_of_the_case_transfers(demo, links):
    graph = nx.Graph((t.sender, t.receiver) for c in demo.cases for t in c.transactions)
    expected = {
        frozenset(c.id for c in demo.cases if members(c) & part) for part in nx.connected_components(graph)
    }
    assert {frozenset(g) for g in links.groups()} == {g for g in expected if len(g) > 1}


def test_indirect_links_share_no_account_and_every_step_does(demo, links):
    by_id = {c.id: members(c) for c in demo.cases}
    seen = 0
    for case in demo.cases:
        direct = {d.case_id for d in links.direct(case.id)}
        for link in links.indirect(case.id):
            seen += 1
            assert link.case_id not in direct and not by_id[case.id] & by_id[link.case_id]
            assert link.path[0] == case.id and link.path[-1] == link.case_id and len(link.path) > 2
            for a, b, step in zip(link.path, link.path[1:], link.steps):
                assert {s.account for s in step.accounts} == by_id[a] & by_id[b] != set()
        group = next((g for g in links.groups() if case.id in g), (case.id,))
        assert direct | {i.case_id for i in links.indirect(case.id)} == set(group) - {case.id}
    assert seen == 6  # three pairs, seen from both ends


def test_one_weak_step_makes_the_whole_path_weak(links):
    link, = (i for i in links.indirect("CASE-T000689") if i.case_id == "CASE-T000142")
    assert [step.weak for step in link.steps] == [False, True] and link.weak


def test_links_look_the_same_from_both_sides(demo, links):
    for case in demo.cases:
        for link in links.direct(case.id):
            back = next(d for d in links.direct(link.case_id) if d.case_id == case.id)
            assert back.weak == link.weak and {s.account for s in back.accounts} == {s.account for s in link.accounts}


def test_payer_or_recipient_in_both_cases_is_a_weak_link():
    b = Builder().background()
    collect(b)  # PERSON0 pays the collector
    for n in range(5):  # and receives money from an unrelated night series
        b.add("NIGHTOWL", "PERSON0" if n == 0 else f"R{n}", 60000, NIGHT + n * 3)
    result = b.run()
    link, = CaseLinks(result.cases).direct(result.cases[0].id)
    assert [s.account for s in link.accounts] == ["PERSON0"] and link.weak


def test_account_that_passes_money_on_is_a_more_noticeable_link():
    b = Builder().background()
    chain(b, accounts=["P", "PERSON0", "R", "S"])
    for n in range(5):
        b.add("NIGHTOWL", "PERSON0" if n == 0 else f"N{n}", 60000, NIGHT + 9 * 24 * 60 + n * 3)
    result = b.run()
    link, = CaseLinks(result.cases).direct(result.cases[0].id)
    assert [s.account for s in link.accounts] == ["PERSON0"] and not link.weak


def test_leading_account_in_both_cases_is_not_called_weak():
    b = Builder().background()
    for n in range(3):
        b.add("A", "B", 99800, n * 20)
        b.add("A", "C", 49800, 40 * 24 * 60 + n * 20)
    result = b.run()
    link, = CaseLinks(result.cases).direct(result.cases[0].id)
    shared, = link.accounts
    assert shared.account == "A" and not shared.here.passes_money and not shared.there.passes_money and not link.weak


def test_no_cases_and_unlinked_cases():
    assert CaseLinks(()).groups() == CaseLinks(()).pairs() == []
    b = Builder().background()
    chain(b)
    result = b.run()
    links = CaseLinks(result.cases)
    assert links.direct(result.cases[0].id) == links.indirect(result.cases[0].id) == links.groups() == []


# --- no effect on results ---------------------------------------------------

def test_reading_links_changes_no_result(demo):
    before = results_csv(demo), audit_json(demo), [dataclasses.astuple(c) for c in demo.cases]
    links = CaseLinks(demo.cases)
    links.pairs(), links.groups()
    for case in demo.cases:
        links.direct(case.id), links.indirect(case.id)
    assert (results_csv(demo), audit_json(demo), [dataclasses.astuple(c) for c in demo.cases]) == before


def test_no_calculation_or_export_uses_links():
    for path in [*(ROOT / "trace_lite").rglob("*.py"), ROOT / "export_results.py"]:
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.ImportFrom):
                assert "links" not in (node.module or "").split("."), path
                assert "links" not in {n.name for n in node.names}, path
            elif isinstance(node, ast.Import):
                assert not any("links" in n.name.split(".") for n in node.names), path


# --- on the screen ----------------------------------------------------------

def open_case(name):
    app = start()
    app.session_state["case_id"] = name
    return go(app, pages.CASES)


def text_of(app):
    return " ".join(e.value for kind in ("markdown", "caption", "info") for e in getattr(app, kind))


def test_case_page_shows_direct_weak_and_indirect_links_with_the_notice():
    app = open_case("CASE-T000689")
    text = text_of(app)
    assert not app.exception and pages.LINK_NOTE in [i.value for i in app.info]
    for part in ("ACC0188", "ACC0032", "ACC0100", "более заметная связь", "слабая связь", "Косвенные связи",
                 "через ACC0188 к CASE-T000212, затем через ACC0205", "На пути есть слабая связь", "Есть общие счета ещё с 2 делами"):
        assert part in text, part


def test_notice_denies_every_forbidden_conclusion():
    for part in ("не доказывает", "действовали вместе", "один владелец", "нарушение", "случайными", "не влияют"):
        assert part in pages.LINK_NOTE


def test_buttons_open_the_other_case_and_the_graph():
    app = open_case("CASE-T000689")
    app.button(key="linkcase_CASE-T000212").click().run()
    assert app.session_state["case_id"] == "CASE-T000212" and not app.exception
    assert any('tl-name">CASE-T000212<' in block.proto.body for block in app.get("html"))
    app.button(key="linkacc_CASE-T000689_ACC0188").click().run()
    assert app.session_state["page"] == pages.GRAPH and app.selectbox(key="graph_account").value == "ACC0188"


def test_case_without_shared_accounts_says_so():
    app = open_case("CASE-T000552")
    assert "Ни один счёт этого дела не встречается в других делах." in text_of(app)
    assert "Есть общие счета ещё" not in text_of(app)
    assert pages.LINK_NOTE in [i.value for i in app.info]  # beside the table of the whole file


def test_wording_never_claims_coordination(demo):
    for case in demo.cases:
        text = text_of(open_case(case.id)).replace(pages.LINK_NOTE, "").casefold()
        assert not any(word in text for word in ("сговор", "сообщник", "соучаст", "мошен", "преступ", "один владелец", "координир"))
