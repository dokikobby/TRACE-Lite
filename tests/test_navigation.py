"""One place for each action, and buttons that lead to it."""

import csv
import io
import threading
import time
from types import SimpleNamespace

import pytest
from test_app import DEMO, go, go_accounts, open_demo, start
from test_feedback import add, html, review, saved, sha_of_demo, sidebar

from feedback import store
from feedback.store import CASE, NEEDS_REVIEW, NO_ISSUE, SUSPICIOUS, TRANSACTION
from trace_lite.config import load_columns, load_config
from trace_lite.ingest import load_csv
from trace_lite.pipeline import analyze
from ui import feedback_view, network, pages
from ui.network import ACCOUNT, PAIR


@pytest.fixture(scope="module")
def demo():
    return analyze(load_csv(DEMO, load_columns(), "transactions.csv"), load_config())


CASE_IDS = [c.id for c in analyze(load_csv(DEMO, load_columns(), "x"), load_config()).cases]
CHAIN = "CASE-T000552"
CALCULATION = ("Расчёт: ", "Как посчитана оценка")


def labels(app):
    return [b.label for b in app.button] + [d.proto.label for d in app.get("download_button")]


def open_case(name=CHAIN):
    app = start()
    app.session_state["case_id"] = name
    return go(app, pages.CASES)


def on_graph(pick, account="ACC0141"):
    app = start()
    app.session_state["graph_account"] = account
    app = go(app, pages.GRAPH)
    app.session_state["graph_pick"] = pick
    return app.run()


def shown_name(app):
    """The transaction or account whose score is on the screen."""
    return html(app.main).split('tl-name">')[1].split("<")[0]


def form_name(app):
    key = next(r.key for r in app.radio)
    return key.removesuffix("_status").rsplit("_", 1)[1]


# --- one place for each action ----------------------------------------------

def every_view():
    yield "data", go(start(), pages.OVERVIEW)
    yield "case", open_case()
    yield "graph", go(start(), pages.GRAPH)
    yield "graph, account", on_graph((ACCOUNT, "ACC0023"))
    yield "graph, transfer", on_graph((PAIR, "ACC0141", "ACC0023"))
    yield "about", go(start(), pages.ABOUT)
    yield "accounts", go_accounts(start())


def test_the_review_form_is_only_on_the_risk_page():
    for name, app in every_view():
        assert not app.exception and not app.radio and not app.text_area, name
        assert "Сохранить мнение" not in labels(app), name
    app = go(start(), pages.RISKS)
    assert labels(app).count("Сохранить мнение") == len(app.radio) == len(app.text_area) == 1


def test_the_calculation_the_report_and_quick_marks_are_not_repeated_on_the_graph():
    for app in (on_graph((ACCOUNT, "ACC0023")), on_graph((PAIR, "ACC0141", "ACC0023"))):
        assert not any(e.label.startswith(CALCULATION) for e in app.expander)
        assert not {"Скачать отчёт (CSV)", "Отметить для проверки"} & set(labels(app))
        assert "Возможное обычное объяснение" not in html(app) and "Что проверить дальше" not in html(app)
        assert "Почему это связано" in [s.value for s in app.subheader]  # a short reason instead
    app = go_accounts(start())
    assert any(e.label.startswith(CALCULATION) for e in app.expander)
    assert {"Скачать отчёт (CSV)", "Отметить для проверки"} <= set(labels(app))


def test_a_case_has_its_own_chart_but_no_controls_of_the_whole_network():
    app = open_case()
    keys = {w.key for kind in ("selectbox", "slider", "toggle") for w in getattr(app, kind)}
    assert len(app.get("plotly_chart")) == 1 and f"step_{CHAIN}" in keys
    assert not {k for k in keys if k.startswith("graph_")}


def test_no_view_repeats_a_button():
    for name, app in [*every_view(), ("risks", go(start(), pages.RISKS))]:
        assert len(labels(app)) == len(set(labels(app))), name


# --- from a case to the review ----------------------------------------------

@pytest.mark.parametrize("name", [CHAIN, "CASE-T000689", "CASE-T000396"])
def test_every_transaction_of_a_case_opens_at_its_own_form(demo, name):
    case = next(c for c in demo.cases if c.id == name)
    app = open_case(name)
    for tx in case.transactions:
        app.selectbox(key=f"case_tx_{name}").select(tx.id).run()
        app.button(key="case_to_risks").click().run()
        assert not app.exception and app.session_state["page"] == pages.RISKS
        assert shown_name(app) == form_name(app) == tx.id
        assert "Показать весь список" in labels(app)
        app.button(key="tx_case").click().run()  # and back
        assert app.session_state["page"] == pages.CASES and app.session_state["case_id"] == name


def test_a_review_made_from_a_case_is_saved_once_and_shown_in_the_case(journal):
    app = open_case()
    app.selectbox(key=f"case_tx_{CHAIN}").select("T000554").run()
    app.button(key="case_to_risks").click().run()
    review(app, SUSPICIOUS, "из дела")
    assert saved(journal) == [(TRANSACTION, "T000554", SUSPICIOUS, "из дела", 100)]
    app.button(key="tx_case").click().run()
    assert "из дела" in html(app.main) and "Есть у 1 из 5 операций" in " ".join(c.value for c in app.caption)
    assert any("T000554" in o and "есть мнение" in o for o in app.selectbox(key=f"case_tx_{CHAIN}").options)
    assert len(saved(journal)) == 1


def test_clearing_the_search_brings_the_whole_list_back():
    app = open_case()
    app.button(key="case_to_risks").click().run()
    opened = shown_name(app)
    assert len(app.dataframe[0].value) == 1
    app.button(key="risk_all").click().run()
    assert len(app.dataframe[0].value) == 105 and shown_name(app) == form_name(app) == opened  # still the same one


def test_a_longer_number_is_not_taken_for_the_right_one():
    app = start(DEMO.replace(b"T000435,", b"T0004370,"))
    app.session_state["risk_query"] = "T000437"
    go(app, pages.RISKS)
    assert list(app.dataframe[0].value["Операция"]) == ["T0004370", "T000437"]
    assert shown_name(app) == form_name(app) == "T000437"


# --- what is already written ------------------------------------------------

def test_a_case_shows_reviews_of_its_own_transactions_only(journal):
    sha = sha_of_demo()
    add(journal, NEEDS_REVIEW, "старое", dataset=sha, name="T000554")
    add(journal, NO_ISSUE, "новое", dataset=sha, name="T000554")
    add(journal, SUSPICIOUS, "чужое", dataset=sha, name="T000435")
    app = open_case()
    assert "новое" in html(app.main) and "чужое" not in html(app.main) and "старое" not in html(app.main)
    app.selectbox(key=f"case_tx_{CHAIN}").select("T000554").run()
    app.button(key="case_to_risks").click().run()
    assert "новое" in html(app.main) and "старое" in html(app.main)  # the whole history is next to the form


def test_more_reviews_than_fit_are_still_all_there(journal):
    ids = ["T000552", "T000554", "T000555", "T000556", "T000558"]
    for n, tx in enumerate(ids):
        add(journal, dataset=sha_of_demo(), name=tx, comment=f"запись {n}")
    app = open_case()
    assert all(f"запись {n}" in html(app.main) for n in range(5))
    assert any(e.label == "Мнения о других операциях дела: 2" for e in app.expander)


def test_earlier_reviews_of_whole_cases_are_kept_shown_and_exported(journal):
    sha = sha_of_demo()
    add(journal, NEEDS_REVIEW, "первое о деле", dataset=sha, kind=CASE, name=CHAIN, score=100)
    add(journal, SUSPICIOUS, "второе о деле", dataset=sha, kind=CASE, name=CHAIN, score=100)
    before = journal.read_bytes()
    app = open_case()
    assert "первое о деле" in html(app.main) and "второе о деле" in html(app.main)
    assert f"{CHAIN}</b> Подозрительно" in sidebar(app)
    rows = list(csv.reader(io.StringIO(store.journal_csv(store.entries(journal, sha), feedback_view.LABELS).lstrip("\ufeff"))))
    assert [r[1:5] for r in rows[1:]] == [["дело", CHAIN, "Нужна проверка", "первое о деле"],
                                          ["дело", CHAIN, "Подозрительно", "второе о деле"]]
    for page in pages.PAGES:
        go(app, page)
    assert journal.read_bytes() == before


def test_the_graph_shows_the_newest_review_without_a_form(journal):
    add(journal, SUSPICIOUS, "видно на графе", dataset=sha_of_demo(), name="T000554")
    app = on_graph((PAIR, "ACC0141", "ACC0023"))
    assert "видно на графе" in html(app.main) and not app.radio


# --- one record for one action ----------------------------------------------

def test_a_double_click_writes_one_record(journal):
    app = review(go(open_demo(), pages.RISKS), SUSPICIOUS, "один раз")
    review(app, SUSPICIOUS, "один раз")  # the browser sent the same form again
    next(b for b in app.button if b.label == "Сохранить мнение").click().run()  # or an already empty one
    assert not app.warning and [s.value for s in app.success] == ["Сохранено."]
    assert [row[3] for row in saved(journal)] == ["один раз"]


def test_a_second_click_that_interrupts_the_first_writes_one_record(journal, monkeypatch):
    """In a browser the second click stops the first run right after the journal is written."""
    class Stopped(Exception):
        pass

    class State(dict):
        def __setitem__(self, key, value):
            if journal.exists() and not self.get("second"):
                raise Stopped
            super().__setitem__(key, value)

    state = State(s=SUSPICIOUS, c="")
    monkeypatch.setattr(feedback_view, "st", SimpleNamespace(session_state=state))
    analysis = SimpleNamespace(dataset=SimpleNamespace(fingerprint="a" * 64), config=SimpleNamespace(fingerprint="b" * 64))
    arguments = analysis, TRANSACTION, "T1", 80, ("s", "c", "n")
    with pytest.raises(Stopped):
        feedback_view._save(*arguments)
    dict.__setitem__(state, "second", True)
    feedback_view._save(*arguments)
    assert state["n"] == "" and state["s"] is None  # the visitor sees that it is saved
    assert len(saved(journal)) == 1


def test_two_clicks_handled_at_the_same_moment_write_one_record(journal, monkeypatch):
    """What a real double click does: Streamlit runs both in parallel threads of one session."""
    state = {"s": SUSPICIOUS, "c": "вместе"}
    monkeypatch.setattr(feedback_view, "st", SimpleNamespace(session_state=state))
    write = store.add

    def slow_write(*args, **kwargs):
        time.sleep(0.1)
        return write(*args, **kwargs)

    monkeypatch.setattr(store, "add", slow_write)
    analysis = SimpleNamespace(dataset=SimpleNamespace(fingerprint="a" * 64), config=SimpleNamespace(fingerprint="b" * 64))
    clicks = [threading.Thread(target=feedback_view._save, args=(analysis, TRANSACTION, "T1", 80, ("s", "c", "n")))
              for _ in range(4)]
    for click in clicks:
        click.start()
    for click in clicks:
        click.join()
    assert [row[3] for row in saved(journal)] == ["вместе"] and state["n"] == ""


def test_real_new_reviews_are_always_written(journal, monkeypatch):
    app = review(go(open_demo(), pages.RISKS), SUSPICIOUS, "а")
    review(app, NO_ISSUE, "а")  # another opinion
    review(app, NO_ISSUE, "б")  # another comment
    review(go(open_demo(), pages.RISKS), NO_ISSUE, "б")  # another visitor who thinks the same
    assert len(saved(journal)) == 4
    monkeypatch.setattr(feedback_view, "DOUBLE_CLICK", 0.0)  # the same again, later
    review(app, NO_ISSUE, "б")
    assert len(saved(journal)) == 5


def test_an_empty_form_is_still_refused_for_another_transaction(journal):
    app = review(go(open_demo(), pages.RISKS), SUSPICIOUS)
    app.text_input(key="risk_query").set_value("T000622").run()
    review(app, None)
    assert any("Выберите мнение" in w.value for w in app.warning) and len(saved(journal)) == 1


# --- to and from the graph --------------------------------------------------

@pytest.mark.parametrize("name", CASE_IDS)
def test_a_case_opens_in_the_graph_complete_and_highlighted(demo, name):
    case = next(c for c in demo.cases if c.id == name)
    app = open_case(name)
    app.button(key="case_graph").click().run()
    assert not app.exception and app.session_state["page"] == pages.GRAPH
    size = len(case.transactions)
    assert any(f"{name}, {size} из {size}" in m.value for m in app.markdown)
    account, step, ordinary = pages.case_focus(demo, case)
    view = network.build_network(demo, account, ordinary).at(step, demo.accounts)
    assert set(case.membership) <= {t.id for t in view.transactions}


@pytest.mark.parametrize("tx_id", ["T000554", "T000001"])  # high risk, and an ordinary transfer
def test_a_transaction_opens_selected_in_the_graph_and_leads_back(demo, tx_id):
    app = go(start(), pages.RISKS)
    app.session_state["risk_levels"] = []
    app.session_state["risk_query"] = tx_id
    app.run().button(key="tx_graph").click().run()
    tx = demo.context.by_id[tx_id]
    assert not app.exception and app.session_state["graph_pick"] == (PAIR, tx.sender, tx.receiver)
    assert shown_name(app) == tx_id
    app.button(key="graph_tx_to_risks").click().run()
    assert app.session_state["page"] == pages.RISKS and shown_name(app) == form_name(app) == tx_id


def test_only_a_page_opened_by_a_button_is_scrolled_to_its_top():
    def scrolled(app):
        return "scrollTo(0, 0)" in html(app)

    app = open_case()
    assert not scrolled(app)
    app.button(key="case_to_risks").click().run()
    assert scrolled(app)
    assert not scrolled(app.run())  # nothing jumps while the page is being used


def test_an_account_on_the_graph_leads_to_its_calculation():
    app = on_graph((ACCOUNT, "ACC0023"))
    app.button(key="graph_account_to_risks").click().run()
    assert app.segmented_control(key="risk_kind").value == pages.ACCOUNTS and shown_name(app) == "ACC0023"
    app.button(key="acc_graph").click().run()
    assert app.session_state["page"] == pages.GRAPH and app.selectbox(key="graph_account").value == "ACC0023"


def test_navigation_never_reaches_the_journal_or_the_results(journal):
    app = open_case()
    for key in ("case_to_risks", "tx_graph", "graph_tx_to_risks", "tx_case", "case_graph", "graph_account_to_risks"):
        app.button(key=key).click().run()
        assert not app.exception, key
    assert not journal.exists()
