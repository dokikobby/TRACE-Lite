"""The graph page shows only what is in the file and what the analysis found."""

import csv
from collections import defaultdict
from pathlib import Path

import pytest
from helpers import Builder
from streamlit.testing.v1 import AppTest

from trace_lite.config import load_columns, load_config
from trace_lite.ingest import load_csv
from trace_lite.model import money
from trace_lite.pipeline import analyze
from trace_lite.scoring import LOW
from ui import graph_view, network, pages
from ui.network import ACCOUNT, PAIR

ROOT = Path(__file__).resolve().parent.parent
DEMO = (ROOT / "transactions.csv").read_bytes()
ROWS = {r["transaction_id"]: r for r in csv.DictReader(DEMO.decode("utf-8-sig").splitlines())}


@pytest.fixture(scope="module")
def demo():
    return analyze(load_csv(DEMO, load_columns(), "transactions.csv"), load_config())


def views(analysis, anchor, ordinary):
    net = network.build_network(analysis, anchor, ordinary)
    return net, [net.at(n, analysis.accounts) for n in range(1, net.steps + 1)]


# --- depth -------------------------------------------------------------

@pytest.mark.parametrize("ordinary", [False, True])
def test_every_step_of_every_account_holds_only_real_transfers(demo, ordinary):
    for anchor in demo.accounts:
        net, steps = views(demo, anchor, ordinary)
        assert 1 <= net.steps <= (network.MAX_STEPS if net.only_risky else network.MAX_STEPS_ALL)
        assert all(anchor in (t.sender, t.receiver) for t in steps[0].transactions)
        for view in steps:
            assert len(view.levels) <= network.MAX_NODES and view.levels[anchor] == 0
            for t in view.transactions:
                row = ROWS[t.id]
                assert (t.sender, t.receiver, t.amount) == (
                    row["sender_account"], row["receiver_account"], float(row["amount"]))
                assert {t.sender, t.receiver} <= set(view.levels)
            # Every shown account is linked to one a step closer to the anchor.
            near = defaultdict(set)
            for t in view.transactions:
                near[t.sender].add(view.levels[t.receiver])
                near[t.receiver].add(view.levels[t.sender])
            assert all(level == 0 or level - 1 in near[a] for a, level in view.levels.items())
        for first, second in zip(steps, steps[1:]):
            assert set(first.levels) <= set(second.levels)
            assert set(first.transactions) <= set(second.transactions)


@pytest.mark.parametrize("ordinary", [False, True])
def test_what_is_left_out_is_counted(demo, ordinary):
    for anchor in demo.accounts:
        net, steps = views(demo, anchor, ordinary)
        for view in steps:
            assert len(view.levels) + view.more_accounts + view.crowded_out == len(net.levels)
            if not view.crowded_out:
                assert len(view.transactions) + view.more_transactions == len(net.transactions)
        assert (steps[-1].more_transactions > 0) == (net.reach > net.limit)


def test_steps_follow_a_chain_and_stop_at_the_limit():
    b = Builder()
    for n in range(9):
        b.add(f"A{n}", f"A{n + 1}", 500000 - n * 5000, n * 10)
    analysis = b.run()
    net, steps = views(analysis, "A0", False)
    assert net.steps == network.MAX_STEPS and net.reach == 9
    assert [len(v.levels) for v in steps] == [2, 3, 4, 5, 6, 7]
    assert steps[-1].more_accounts == 3 and steps[-1].more_transactions == 3


def test_transfers_between_neighbours_wait_for_the_next_step():
    b = Builder()
    b.add("A", "B", 100), b.add("A", "C", 100, 1), b.add("B", "C", 100, 2)
    _, (one, two) = views(b.run(), "A", True)
    assert len(one.transactions) == 2 and len(two.transactions) == 3
    assert set(one.levels) == set(two.levels) == {"A", "B", "C"}


def test_account_without_risky_transfers_shows_ordinary_ones(demo):
    risky = {a for t in demo.context.txs if demo.transactions[t.id].level != LOW for a in (t.sender, t.receiver)}
    quiet = next(a for a in demo.accounts if a not in risky)
    assert not network.build_network(demo, quiet, False).only_risky


# --- layout and drawing --------------------------------------------------

@pytest.mark.parametrize("ordinary", [False, True])
def test_accounts_keep_their_place_and_never_overlap(demo, ordinary):
    for anchor in demo.accounts:
        net, steps = views(demo, anchor, ordinary)
        places = network.flow_layout(net, steps[-1])
        assert set(places) == set(steps[-1].levels)
        assert len(set(places.values())) == len(places)
        assert places == network.flow_layout(net, steps[-1])


def test_money_goes_left_to_right_through_a_split_and_a_merge():
    b = Builder()
    for n, name in enumerate("BCD"):
        b.add("A", name, 1000, n)
        b.add(name, "E", 900, 10 + n)
    net, steps = views(b.run(), "A", True)
    x = {a: p[0] for a, p in network.flow_layout(net, steps[-1]).items()}
    assert x["A"] < x["B"] == x["C"] == x["D"] < x["E"]


def draw(analysis, anchor, step=99, pick=None, tx_id=None, ordinary=False):
    net, steps = views(analysis, anchor, ordinary)
    view = steps[min(step, net.steps) - 1]
    layout = network.flow_layout(net, steps[-1])
    visible = network.highlight(analysis, view, pick, tx_id)[0] if pick else None
    figure = graph_view.network_figure(
        analysis, list(view.transactions), {a: layout[a] for a in view.levels},
        focus=anchor, visible=visible, pick=pick, clickable=True)
    return view, figure, layout


@pytest.mark.parametrize("anchor", ["ACC0023", "ACC0188", "ACC0206", "ACC0109"])
def test_every_arrow_points_from_sender_to_receiver(demo, anchor):
    view, figure, layout = draw(demo, anchor)
    pairs = network.pairs(view.transactions)
    heads = [(a.x, a.y) for a in figure.layout.annotations if a.showarrow]
    assert heads == [layout[receiver] for _, receiver in pairs]
    targets = {tuple(d) for t in figure.data if t.customdata is not None for d in t.customdata}
    assert targets == set(network.choices(view, demo.accounts))


def test_two_way_transfers_are_drawn_apart():
    b = Builder()
    b.add("A", "B", 100), b.add("B", "A", 90, 5)
    view, figure, layout = draw(b.run(), "A", ordinary=True)
    bends = graph_view.bends(network.pairs(view.transactions), layout)
    middle = [graph_view.curve(layout[s], layout[r], bend)[30] for (s, r), bend in bends.items()]
    assert abs(middle[0][1] - middle[1][1]) > 0.3


def test_amounts_never_cover_each_other(demo):
    for anchor in demo.accounts:
        net, steps = views(demo, anchor, False)
        layout, taken = network.flow_layout(net, steps[-1]), []
        for (sender, receiver), txs in network.pairs(steps[-1].transactions).items():
            graph_view.free_spot(graph_view.curve(layout[sender], layout[receiver], 0), money(txs[0].amount), taken)
        for n, (x, y, half) in enumerate(taken):
            assert all(abs(x - a) > half + other or abs(y - b) > 18 for a, b, other in taken[n + 1:])


def test_highlight_fades_but_keeps_everything(demo):
    view, plain, _ = draw(demo, "ACC0188")
    _, picked, _ = draw(demo, "ACC0188", pick=(ACCOUNT, "ACC0007"))
    def names(figure):
        return {tuple(d) for t in figure.data if t.customdata is not None for d in t.customdata}
    def arrows(figure):
        return sum(bool(a.showarrow) for a in figure.layout.annotations)
    assert names(plain) == names(picked) and arrows(plain) == arrows(picked)


# --- selection -------------------------------------------------------------

def test_highlight_is_exactly_the_known_case(demo):
    for case in demo.cases:
        for account in case.roles:
            net, steps = views(demo, account, False)
            if not net.only_risky:
                continue
            ids, cases = network.highlight(demo, steps[-1], (ACCOUNT, account))
            shown = {t.id for t in steps[-1].transactions}
            assert ids == shown & {i for c in cases for i in c.membership}
            assert all(account in c.roles for c in cases)


def test_nothing_is_guessed_outside_cases(demo):
    inside = {a for c in demo.cases for a in c.roles}
    account = next(a for a in demo.accounts if a not in inside)
    _, steps = views(demo, account, True)
    ids, cases = network.highlight(demo, steps[-1], (ACCOUNT, account))
    assert cases == [] and ids == {t.id for t in demo.context.txs if account in (t.sender, t.receiver)}


@pytest.mark.parametrize("points,expected", [
    ([{"customdata": [ACCOUNT, "A"]}], (ACCOUNT, "A")),
    ([{"customdata": [PAIR, "A", "B"]}], (PAIR, "A", "B")),
    ([{"customdata": [PAIR, "B", "A"]}], None),  # no such transfer
    ([{"customdata": [ACCOUNT, "Z"]}], None),
    ([{"customdata": "A"}], None), ([{}], None), ([], None), (None, None),
])
def test_only_what_is_on_the_graph_can_be_selected(points, expected):
    assert network.clicked(points, [(ACCOUNT, "A"), (ACCOUNT, "B"), (PAIR, "A", "B")]) == expected


def test_partners_match_the_file(demo):
    for account in demo.accounts:
        found = {p["account"]: (p["sent"], p["got"], p["count"]) for p in network.partners(demo, account)}
        expected = defaultdict(lambda: [0.0, 0.0, 0])
        for r in ROWS.values():
            if r["sender_account"] == account:
                expected[r["receiver_account"]][0] += float(r["amount"])
                expected[r["receiver_account"]][2] += 1
            if r["receiver_account"] == account:
                expected[r["sender_account"]][1] += float(r["amount"])
                expected[r["sender_account"]][2] += 1
        assert found == {k: tuple(v) for k, v in expected.items()}


# --- the page ----------------------------------------------------------------

def graph(account, **state):
    app = AppTest.from_file(str(ROOT / "app.py"), default_timeout=30).run()
    app.file_uploader(key="upload").set_value(("transactions.csv", DEMO, "text/csv")).run()
    app.session_state["page"] = pages.GRAPH
    app.session_state["graph_account"] = account
    for key, value in state.items():
        app.session_state[key] = value
    return app.run()


def text(app):
    html = " ".join(block.proto.body for block in app.get("html"))
    return " ".join([html, *(m.value for m in app.markdown), *(c.value for c in app.caption)]).replace("\u00a0", " ")


def test_slider_reveals_the_chain_step_by_step():
    app = graph("ACC0054", graph_steps=1)
    assert app.slider(key="graph_steps").max == 5
    for step in range(1, 6):
        app.slider(key="graph_steps").set_value(step).run()
        assert not app.exception
        assert f"Показано: {step + 1} " in text(app)
        assert ("Показана не вся сеть" in text(app)) == (step < 5)


def test_selected_account_shows_its_own_numbers_role_and_case():
    app = graph("ACC0023")
    app.selectbox(key="graph_pick").select((ACCOUNT, "ACC0150")).run()
    shown = text(app)
    sent = sum(float(r["amount"]) for r in ROWS.values() if r["sender_account"] == "ACC0150")
    assert f"{sent:,.0f}".replace(",", " ") in shown
    assert "Роль в CASE-T000552" in shown and "посредник" in shown
    next(b for b in app.button if b.label == "Открыть дело CASE-T000552").click().run()
    assert app.session_state["page"] == pages.CASES and app.session_state["case_id"] == "CASE-T000552"
    app.session_state["page"] = pages.GRAPH  # coming back keeps the place
    app.run()
    assert app.session_state["graph_account"] == "ACC0023"
    assert app.session_state["graph_pick"] == (ACCOUNT, "ACC0150")


def test_each_transfer_of_a_shared_arrow_can_be_inspected():
    app = graph("ACC0205")
    app.selectbox(key="graph_pick").select((PAIR, "ACC0210", "ACC0205")).run()
    ids = [i for i, r in ROWS.items() if (r["sender_account"], r["receiver_account"]) == ("ACC0210", "ACC0205")]
    assert len(app.selectbox(key="graph_tx").options) == len(ids) == 6
    with (ROOT / "results.csv").open(encoding="utf-8") as source:
        scores = {r["transaction_id"]: r["risk_score"] for r in csv.DictReader(source)}
    for tx_id in ids:
        app.selectbox(key="graph_tx").select(tx_id).run()
        shown = text(app)
        assert not app.exception
        assert f'<div class="tl-name">{tx_id}</div><div class="tl-score"><b>{scores[tx_id]}</b>' in shown
        assert "Отправил деньги</small><b>ACC0210" in shown and "Получил деньги</small><b>ACC0205" in shown
        assert f"{float(ROWS[tx_id]['amount']):,.0f}".replace(",", " ") in shown
        day, clock = ROWS[tx_id]["timestamp"].replace("T", " ").split(" ")
        assert ".".join(reversed(day.split("-"))) in shown and clock[:5] in shown


def test_reset_and_another_account_clear_the_selection():
    app = graph("ACC0023")
    assert app.button(key="graph_reset").disabled
    app.selectbox(key="graph_pick").select((ACCOUNT, "ACC0150")).run()
    app.button(key="graph_reset").click().run()
    assert app.session_state["graph_pick"] is None and "Выделены" not in text(app)
    app.selectbox(key="graph_pick").select((ACCOUNT, "ACC0150")).run()
    app.button(key="graph_center").click().run()
    assert app.session_state["graph_account"] == "ACC0150" and app.session_state["graph_pick"] is None


def test_another_file_clears_the_selection():
    app = graph("ACC0023")
    app.selectbox(key="graph_pick").select((ACCOUNT, "ACC0150")).run()
    other = DEMO.replace(b"ACC0204,ACC0109,4200000", b"ACC0204,ACC0109,4100000")
    app.file_uploader(key="upload").set_value(("other.csv", other, "text/csv")).run()
    assert not app.exception and app.session_state["graph_pick"] is None


def test_a_selection_outside_the_step_is_dropped():
    app = graph("ACC0054", graph_steps=3)
    app.selectbox(key="graph_pick").select((ACCOUNT, "ACC0150")).run()
    app.slider(key="graph_steps").set_value(1).run()
    assert not app.exception and app.session_state["graph_pick"] is None


def test_names_from_a_file_are_escaped():
    b = Builder()
    bad = "<img src=x onerror=alert(1)>"
    b.add(bad, "B", 100), b.add(bad, "C", 100, 1)
    _, figure, _ = draw(b.run(), bad, pick=(PAIR, bad, "B"), tx_id="X00001", ordinary=True)
    drawn = [x for t in figure.data for x in [*(t.text or ()), *(t.hovertext or ())]]
    assert any("&lt;img" in x for x in drawn) and not any("<img" in x for x in drawn)
