"""One product: an overview, the same layout everywhere, and nothing to look for twice."""

import csv
import io
from collections import Counter
from types import SimpleNamespace

import pytest
from test_app import DEMO, ROOT, go, go_accounts, open_demo, start
from test_feedback import add, html, sha_of_demo
from test_navigation import CASE_IDS, CHAIN, form_name, labels, on_graph, open_case, shown_name

from feedback.store import SUSPICIOUS
from trace_lite.config import load_columns, load_config
from trace_lite.ingest import load_csv
from trace_lite.pipeline import analyze
from trace_lite.report import DISCLAIMER, results_csv
from trace_lite.scoring import HIGH, LOW, MEDIUM
from ui import pages, theme
from ui.network import ACCOUNT, PAIR

OUTSIDE = {"T000181", "T000386", "T000583"}


@pytest.fixture(scope="module")
def demo():
    return analyze(load_csv(DEMO, load_columns(), "transactions.csv"), load_config())


def words(app):
    kinds = ("markdown", "caption", "subheader", "info", "warning")
    return " ".join([html(app.main), *(e.value for kind in kinds for e in getattr(app.main, kind))])


# --- the overview -----------------------------------------------------------

def test_the_overview_says_what_was_loaded_and_what_was_found(demo):
    app = go(start(), pages.OVERVIEW)
    assert [m.label for m in app.metric] == ["Транзакций", "Счетов", "Общая сумма", "Период"]
    assert app.metric[0].value == "1 000" and app.metric[3].value == "01.11 – 30.11.2026"
    levels = Counter(s.level for s in demo.transactions.values())
    for level in (HIGH, MEDIUM, LOW):
        assert f'<b class="n">{levels[level]}</b>' in html(app.main) and theme.MEANING[level] in html(app.main)
    assert "связала 91 операцию в 13 дел" in words(app) and "вне дел: 3 операции" in words(app)


def test_the_overview_leads_to_the_exact_case():
    for case_id in CASE_IDS[:pages.CASES_ON_OVERVIEW]:
        app = go(start(), pages.OVERVIEW)
        app.button(key=f"overview_{case_id}").click().run()
        assert app.session_state["page"] == pages.CASES and shown_name(app) == case_id


def test_the_overview_opens_the_whole_list_even_after_a_search():
    app = go(start(), pages.RISKS)
    app.text_input(key="risk_query").set_value("ACC0127").run()
    app = go(app, pages.OVERVIEW)
    app.button(key="overview_risks").click().run()
    assert app.session_state["page"] == pages.RISKS and len(app.dataframe[0].value) == 105


def test_a_file_without_findings_is_described_calmly():
    data = b"\n".join(DEMO.split(b"\n")[:6])
    app = go(start(data), pages.OVERVIEW)
    assert not app.exception and "не найдено" in words(app)
    assert not any(label.startswith("Открыть CASE") for label in labels(app))


# --- lists and filters ------------------------------------------------------

@pytest.mark.parametrize("accounts", [False, True])
def test_the_level_filter_shows_true_counts_and_filters_by_them(demo, accounts):
    app = go_accounts(start()) if accounts else go(start(), pages.RISKS)
    counts = Counter(s.level for s in (demo.accounts if accounts else demo.transactions).values())
    for level in (HIGH, MEDIUM, LOW):
        app.pills[0].set_value([level]).run()
        assert any(o.endswith(f"{level}: {counts[level]}") for o in app.pills[0].options), level
        table = app.dataframe[0].value
        assert len(table) == counts[level] and set(table["Уровень"]) == {f"{theme.MARK[level]} {level}"}


def test_the_level_filter_survives_a_switch_between_transactions_and_accounts():
    """The browser forgets a choice when its label changes, so new counts must mean a new control."""
    app = go(start(), pages.RISKS)
    app.pills[0].set_value([MEDIUM]).run()
    first = app.pills[0].key
    app.segmented_control(key="risk_kind").set_value(pages.ACCOUNTS).run()
    assert app.pills[0].key != first and app.pills[0].value == [MEDIUM]
    assert set(app.dataframe[0].value["Уровень"]) == {f"{theme.MARK[MEDIUM]} {MEDIUM}"}
    app.segmented_control(key="risk_kind").set_value(pages.OPERATIONS).run()
    assert app.pills[0].value == [MEDIUM] and len(app.dataframe[0].value) == 11


def test_search_finds_an_account_on_either_side():
    app = go(start(), pages.RISKS)
    app.pills[0].set_value([]).run()
    app.text_input(key="risk_query").set_value(" acc0127 ").run()
    table = app.dataframe[0].value
    rows = [r for r in csv.DictReader(io.StringIO(DEMO.decode())) if "ACC0127" in (r["sender_account"], r["receiver_account"])]
    assert set(table["Операция"]) == {r["transaction_id"] for r in rows}
    app.text_input(key="risk_query").set_value("нет такого").run()
    assert not app.exception and "Ничего не найдено" in words(app) and "Показать весь список" in labels(app)


def test_an_account_leads_to_all_its_transactions(demo):
    app = go_accounts(start())
    app.text_input(key="risk_query").set_value("ACC0127").run()
    app.button(key="account_operations").click().run()
    assert app.segmented_control(key="risk_kind").value == pages.OPERATIONS
    own = {t.id for t in demo.context.txs if "ACC0127" in (t.sender, t.receiver)}
    assert set(app.dataframe[0].value["Операция"]) == own and shown_name(app) in own


# --- the place is kept ------------------------------------------------------

def test_filters_and_the_open_item_survive_a_visit_to_other_pages():
    app = go(start(), pages.RISKS)
    app.pills[0].set_value([MEDIUM]).run()
    app.text_input(key="risk_query").set_value("T0").run()
    app.session_state["risk_tx"] = name = app.dataframe[0].value["Операция"][3]
    app.run()
    for page in (pages.OVERVIEW, pages.CASES, pages.GRAPH, pages.ABOUT, pages.RISKS):
        go(app, page)
        assert not app.exception
    assert app.pills[0].value == [MEDIUM] and app.text_input(key="risk_query").value == "T0"
    assert shown_name(app) == form_name(app) == name


def test_the_case_its_step_and_its_transaction_survive_a_visit_to_the_graph():
    app = open_case("CASE-T000689")
    app.slider(key="step_CASE-T000689").set_value(2).run()
    chosen = app.selectbox(key="case_tx_CASE-T000689").options[2].split(" ")[0]
    app.selectbox(key="case_tx_CASE-T000689").select(chosen).run()
    app.button(key="case_graph").click().run()
    go(app, pages.CASES)
    assert shown_name(app) == "CASE-T000689" and app.slider(key="step_CASE-T000689").value == 2
    assert app.selectbox(key="case_tx_CASE-T000689").value == chosen


def test_another_file_does_not_inherit_the_place():
    app = go(start(), pages.RISKS)
    app.text_input(key="risk_query").set_value("ACC0127").run()
    go(app, pages.OVERVIEW)
    other = DEMO.replace(b"ACC0204,ACC0109,4200000", b"ACC0204,ACC0109,4100000")
    app.file_uploader(key="upload").set_value(("other.csv", other, "text/csv")).run()
    go(app, pages.RISKS)
    assert not app.exception and app.text_input(key="risk_query").value == ""


def test_from_a_file_to_an_opinion_without_searching(journal):
    """Overview, case, graph, transaction, opinion. Every step is one button."""
    app = open_demo()
    app.button(key=f"overview_{CHAIN}").click().run()
    app.button(key="case_graph").click().run()
    assert any(f"{CHAIN}, 5 из 5" in m.value for m in app.markdown)
    app.session_state["graph_pick"] = (PAIR, "ACC0141", "ACC0023")
    app.run().button(key="graph_tx_to_risks").click().run()
    assert shown_name(app) == form_name(app) == "T000554"
    app.button(key="tx_case").click().run()
    assert shown_name(app) == CHAIN and app.selectbox(key=f"case_tx_{CHAIN}").value == "T000554"
    assert not journal.exists()  # looking around writes nothing


# --- high risk outside cases ------------------------------------------------

def test_high_risk_outside_cases_is_listed_and_can_be_opened():
    app = open_case()
    assert set(next(d.value for d in reversed(app.dataframe))["Операция"]) == OUTSIDE
    for name in sorted(OUTSIDE):
        app.selectbox(key="alone_tx").select(name).run()
        app.button(key="alone_to_risks").click().run()
        assert shown_name(app) == form_name(app) == name and "не входит в дела" in html(app.main)
        go(app, pages.CASES)


# --- explanations next to the numbers ---------------------------------------

def test_what_a_case_is_and_how_it_is_scored_is_said_beside_it():
    text = words(open_case())
    for part in ("а не все операции с высоким риском", "общая операция или общий ключевой счёт", "не больше 14 дней",
                 "наибольшая среди его операций, а не средняя", "риск самого счёта, а не дела"):
        assert part in text, part


def test_the_number_of_days_comes_from_the_settings(monkeypatch):
    seen = []
    monkeypatch.setattr(pages.theme, "page", lambda title, lead: seen.append(lead))
    pages.cases_page(SimpleNamespace(cases=(), config=SimpleNamespace(cases={"max_gap_days": 30})))
    assert "не больше 30 дней" in seen[0]


def test_transaction_and_account_risk_are_told_apart():
    assert "разные показатели" in html(go(start(), pages.RISKS).main)
    assert "Это риск счёта" in words(go_accounts(start()))
    for pick in ((ACCOUNT, "ACC0023"), (PAIR, "ACC0141", "ACC0023")):
        assert pages.NODE_NOTE in words(on_graph(pick))


def test_every_transaction_shows_why_it_is_in_the_case(demo):
    for case in demo.cases:
        table = next(d.value for d in open_case(case.id).dataframe if "Почему в деле" in d.value)
        assert dict(zip(table["Операция"], table["Почему в деле"])) == {i: "; ".join(r) for i, r in case.membership.items()}


# --- no repetition ----------------------------------------------------------

def test_each_table_chart_and_export_has_one_home():
    seen = {page: go(start(), page) for page in pages.PAGES}
    seen["accounts"] = go_accounts(start())
    exports = {name: [d.proto.label for d in app.main.get("download_button")] for name, app in seen.items()}
    assert exports == {pages.OVERVIEW: [], pages.RISKS: ["Скачать results.csv"], pages.CASES: [], pages.GRAPH: [],
                       pages.ABOUT: ["Скачать полный расчёт (JSON)"],
                       "accounts": ["Скачать results.csv", "Скачать отчёт (CSV)"]}
    assert [name for name, app in seen.items() if app.get("plotly_chart")] == [pages.CASES, pages.GRAPH]
    assert [name for name, app in seen.items() if app.metric] == [pages.OVERVIEW]
    for name, app in seen.items():
        heads = [s.value for s in app.main.subheader]
        assert len(heads) == len(set(heads)), name
        assert words(app).count(DISCLAIMER) == 1, name


def test_a_page_names_itself_once():
    for page in pages.PAGES:
        assert html(go(start(), page).main).count(f"<h2>{page}</h2>") == 1


# --- the numbers stay the same ----------------------------------------------

def test_the_export_is_still_the_same_file(demo):
    assert results_csv(demo).encode() == (ROOT / "results.csv").read_bytes()


def test_an_opinion_changes_no_score_on_any_page(journal):
    before = {page: go(start(), page).dataframe[0].value for page in (pages.RISKS, pages.CASES)}
    add(journal, SUSPICIOUS, "мнение", dataset=sha_of_demo(), name="T000554")
    for page, table in before.items():
        assert go(start(), page).dataframe[0].value.equals(table)
