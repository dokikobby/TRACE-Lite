"""The real interface, run without a browser."""

import csv
import tomllib
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from trace_lite.report import DISCLAIMER
from ui import pages

ROOT = Path(__file__).resolve().parent.parent
DEMO = (ROOT / "transactions.csv").read_bytes()


def start(data=DEMO, name="transactions.csv"):
    app = AppTest.from_file(str(ROOT / "app.py"), default_timeout=30).run()
    app.file_uploader(key="upload").set_value((name, data, "text/csv")).run()
    return app


def visit(**names):
    """A new session, as after opening or refreshing the page."""
    app = AppTest.from_file(str(ROOT / "app.py"), default_timeout=30)
    for key, value in names.items():
        app.query_params[key] = value
    return app.run()


def open_demo():
    return visit().button(key="demo_start").click().run()


def address(app):
    """What stands after "?" in the address. Some versions give a list for each name."""
    return {key: value if isinstance(value, str) else value[0] for key, value in dict(app.query_params).items()}


def refresh(app):
    """The browser keeps the address and nothing else."""
    return visit(**address(app))


def go(app, page):
    app.session_state["page"] = page
    return app.run()


def go_accounts(app):
    """The list of accounts, where an account is marked and its report is downloaded."""
    app.session_state["risk_kind"] = pages.ACCOUNTS
    return go(app, pages.RISKS)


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
    app.pills[0].set_value([]).run()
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
    names = list(app.dataframe[0].value["Дело"])
    assert len(names) == 13
    for case_id in names:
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
    app = go_accounts(start())
    press(app, "mark_счёт_")
    press(go(app, pages.CASES), "mark_дело_")
    assert len(marked(app)) == 2
    assert marked(upload(app, OTHER)) == set()
    assert len(marked(upload(app, DEMO))) == 2


def test_unreadable_file_shows_no_marks():
    app = go_accounts(start())
    press(app, "mark_счёт_")
    upload(app, b"a,b\n1,2\n")
    assert len(app.error) == 1 and marked(app) == set()


def test_marks_are_not_shared_between_sessions():
    app = go_accounts(start())
    press(app, "mark_счёт_")
    assert marked(app) and marked(start()) == set()


def test_readme_commands_are_local_only_and_settings_do_not_block_the_online_app():
    settings = tomllib.loads((ROOT / ".streamlit" / "config.toml").read_text(encoding="utf-8"))
    assert settings["server"] == {"maxUploadSize": 50}
    # The page styles are made for a dark page, whatever theme the computer uses.
    assert settings["theme"]["base"] == "dark"
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    commands = [line for line in readme.splitlines() if "streamlit run app.py" in line]
    assert len(commands) == 3
    assert all(line.endswith("streamlit run app.py --server.address 127.0.0.1") for line in commands)


# --- the demo file and a refresh --------------------------------------------

def is_open(app):
    return any(m.label == "Транзакций" for m in app.metric)


def test_the_demo_opens_again_after_a_refresh():
    app = open_demo()
    assert is_open(app) and address(app) == {"demo": "1"}
    again = refresh(refresh(app))
    assert not again.exception and is_open(again)
    assert again.dataframe[0].value.equals(app.dataframe[0].value)


@pytest.mark.parametrize("names", [{}, {"demo": "0"}, {"demo": "../../etc/passwd"}, {"file": "x.csv"}])
def test_other_addresses_open_nothing(names):
    app = visit(**names)
    assert not app.exception and not is_open(app)


def test_an_own_file_replaces_the_demo_in_the_address():
    app = upload(open_demo(), OTHER)
    assert is_open(app) and address(app) == {}
    assert not is_open(refresh(app))  # the user's file is not kept anywhere


def test_scores_are_the_same_after_a_refresh():
    first = open_demo()
    second = go(refresh(first), pages.RISKS)
    assert second.dataframe[0].value.equals(go(first, pages.RISKS).dataframe[0].value)


# --- one place for each thing -----------------------------------------------

def test_one_button_opens_the_demo_and_only_while_it_is_closed():
    def demo_buttons(app):
        return [b for b in app.button if b.label == "Открыть демо-файл"]

    assert len(demo_buttons(visit())) == 1
    assert not demo_buttons(open_demo())


def test_the_disclaimer_is_shown_once_everywhere():
    def shown(app):
        return [e.value for e in [*app.caption, *app.warning]].count(DISCLAIMER)

    assert shown(visit()) == 1
    for page in pages.PAGES:
        assert shown(go(start(), page)) == 1, page


def downloads(app):
    return [d.proto.label for d in app.get("download_button")]


def test_every_download_is_still_offered():
    assert "Скачать results.csv" in downloads(go(start(), pages.RISKS))
    assert "Скачать полный расчёт (JSON)" in downloads(go(start(), pages.ABOUT))
    app = go_accounts(start())
    press(app, "mark_счёт_")
    assert {"Скачать отчёт (CSV)", "Скачать список"} <= set(downloads(app))
    every = [label for page in pages.PAGES for label in downloads(go(start(), page))]
    assert every.count("Скачать results.csv") == 1


def test_results_are_not_offered_for_a_partly_read_file():
    app = go(start(DEMO + b"T999999,bad,row\n"), pages.RISKS)
    assert "Скачать results.csv" not in downloads(app)
    assert any("results.csv недоступен" in c.value for c in app.caption)


def test_nothing_important_left_the_risk_page():
    app = go(start(), pages.RISKS)
    text = " ".join([*(str(e.proto.body) for e in app.get("html")), *(m.value for m in app.markdown),
                     *(s.value for s in app.subheader)])
    for part in ("из 100", "Почему такая оценка", "Возможное обычное объяснение", "Что проверить дальше"):
        assert part in text
    assert any(e.label.startswith("Расчёт: ") for e in app.expander)
    assert {"Отметить для проверки", "Открыть дело", "Открыть в графе", "Сохранить мнение"} <= {b.label for b in app.button}


def test_nothing_important_left_the_case_page():
    app = go(start(), pages.CASES)
    heads = [s.value for s in app.subheader]
    for part in ("Что обнаружено", "Что проверить дальше", "Хронология", "Счета в деле", "Общие счета между делами",
                 "Почему это одно дело", "Возможное обычное объяснение", "Мнения аналитика"):
        assert part in heads
    steps = next(d.value for d in app.dataframe if "Почему в деле" in d.value)
    assert len(steps) == 5 and all(steps["Почему в деле"])
    assert app.get("plotly_chart")
