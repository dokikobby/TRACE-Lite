"""The real interface, run without a browser."""

import csv
import tomllib
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from ui import pages

ROOT = Path(__file__).resolve().parent.parent
DEMO = (ROOT / "transactions.csv").read_bytes()


def start(data=DEMO, name="transactions.csv"):
    app = AppTest.from_file(str(ROOT / "app.py"), default_timeout=30).run()
    app.file_uploader(key="upload").set_value((name, data, "text/csv")).run()
    return app


def go(app, page):
    app.session_state["page"] = page
    return app.run()


@pytest.mark.parametrize("page", pages.PAGES)
def test_every_page_opens(page):
    app = go(start(), page)
    assert not app.exception and not app.error


def test_upload_shows_the_required_totals():
    values = [m.value for m in start().metric]
    assert values[0] == "1 000" and values[1] == "205"
    assert values[2].replace("\u00a0", " ") == "52 570 190 ₸"


def test_dashboard_scores_equal_results_csv():
    app = go(start(), pages.RISKS)
    app.multiselect(key="risk_levels").set_value([]).run()
    shown = app.dataframe[0].value
    with (ROOT / "results.csv").open(encoding="utf-8") as source:
        expected = {r["transaction_id"]: int(r["risk_score"]) for r in csv.DictReader(source)}
    assert dict(zip(shown["Операция"], shown["Оценка"])) == expected
    assert list(shown["Оценка"]) == sorted(shown["Оценка"], reverse=True)


@pytest.mark.parametrize("data", [
    b"", b"a,b\n1,2\n", b"\x00\x01\x02", "привет".encode(),
    DEMO.replace(b"amount", b"price", 1),
])
def test_bad_file_shows_a_message_and_app_survives(data):
    app = start(data, "bad.csv")
    assert not app.exception and len(app.error) == 1


def test_partly_broken_file_is_analysed_with_a_warning():
    app = start(DEMO + b"T999999,bad,row\n")
    assert not app.exception and "строк: 1" in app.warning[0].value


def test_tiny_ordinary_file_works_on_every_page():
    data = b"\n".join(DEMO.split(b"\n")[:6])
    for page in pages.PAGES:
        assert not go(start(data), page).exception


def test_every_case_draws():
    app = go(start(), pages.CASES)
    box = app.selectbox(key="case_id")
    for option in box.options[:]:
        case_id = option.rsplit(" · ", 1)[1]
        app.session_state["case_id"] = case_id
        app.run()
        assert not app.exception, case_id


def test_mark_for_review_and_no_verdict_buttons():
    app = go(start(), pages.RISKS)
    button = next(b for b in app.button if b.label == "Отметить для проверки")
    button.click().run()
    assert any("операция: T" in t.value for t in app.text)
    labels = " ".join(b.label.casefold() for b in app.button)
    assert "блок" not in labels and "винов" not in labels


@pytest.mark.parametrize("ordinary", [False, True])
@pytest.mark.parametrize("account", ["ACC0127", "ACC0188", "ACC0109", "ACC0094", "ACC0058"])
def test_account_graph_draws(account, ordinary):
    app = go(start(), pages.GRAPH)
    app.session_state["graph_account"] = account
    app.session_state["graph_ordinary"] = ordinary
    for steps in (1, 2):
        app.session_state["graph_steps"] = steps
        app.run()
        assert not app.exception
        assert app.get("plotly_chart")


# The same transaction IDs as in the demo file, but one different transfer.
OTHER = DEMO.replace(b"ACC0204,ACC0109,4200000", b"ACC0204,ACC0109,4100000")


def upload(app, data, name="other.csv"):
    app.file_uploader(key="upload").set_value((name, data, "text/csv")).run()
    return app


def marked(app):
    return {t.value for t in app.sidebar.text}


def press(app, prefix):
    next(b for b in app.button if b.key.startswith(prefix)).click().run()


def test_marks_do_not_appear_in_another_file():
    assert OTHER != DEMO
    app = go(start(), pages.RISKS)
    app.text_input(key="risk_query").set_value("T000277").run()
    press(app, "mark_операция_T000277")
    assert marked(app) == {"операция: T000277"}
    upload(app, OTHER)
    assert not app.exception and marked(app) == set()
    # The same ID can be marked here, and it is not shown as marked already.
    assert any(b.key == "mark_операция_T000277" for b in app.button)


def test_each_file_keeps_its_own_marks_when_switching():
    app = go(start(), pages.RISKS)
    app.text_input(key="risk_query").set_value("T000277").run()
    press(app, "mark_операция_T000277")
    upload(app, OTHER)
    press(app, "mark_операция_T000277")
    press(app, "unmark_операция_T000277")
    assert marked(app) == set()
    app.text_input(key="risk_query").set_value("T000357").run()
    press(app, "mark_операция_T000357")
    upload(app, DEMO, "renamed copy.csv")  # same content, so the same file
    assert marked(app) == {"операция: T000277"}
    upload(app, OTHER)
    assert marked(app) == {"операция: T000357"}


def test_account_and_case_marks_are_scoped_too():
    app = go(start(), pages.GRAPH)
    press(app, "mark_счёт_")
    press(go(app, pages.CASES), "mark_дело_")
    assert len(marked(app)) == 2
    assert marked(upload(app, OTHER)) == set()
    assert len(marked(upload(app, DEMO))) == 2


def test_unreadable_file_shows_no_marks():
    app = go(start(), pages.GRAPH)
    press(app, "mark_счёт_")
    upload(app, b"a,b\n1,2\n")
    assert len(app.error) == 1 and marked(app) == set()


def test_marks_are_not_shared_between_sessions():
    app = go(start(), pages.GRAPH)
    press(app, "mark_счёт_")
    assert marked(app) and marked(start()) == set()


def test_app_is_local_only_by_default():
    settings = tomllib.loads((ROOT / ".streamlit" / "config.toml").read_text(encoding="utf-8"))
    assert settings["server"]["address"] == "127.0.0.1"
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert "streamlit run app.py --server.address 127.0.0.1\n" in readme
