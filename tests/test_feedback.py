"""Analyst reviews: kept, never overwritten, separate for each file, no effect on results."""

import ast
import csv
import io
import os
import shutil
import sqlite3
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from test_app import DEMO, OTHER, address, go, open_demo, press, refresh, start, upload

import export_results
from feedback import store
from feedback.store import CASE, NEEDS_REVIEW, NO_ISSUE, STATUSES, SUSPICIOUS, TRANSACTION, FeedbackError
from trace_lite.config import load_columns, load_config
from trace_lite.ingest import load_csv
from trace_lite.pipeline import analyze
from trace_lite.report import account_report_csv, audit_json, results_csv
from ui import feedback_view, pages

ROOT = Path(__file__).resolve().parent.parent
A, B, CONFIG = "a" * 64, "b" * 64, "c" * 64


def add(path, status=SUSPICIOUS, comment="", dataset=A, kind=TRANSACTION, name="T1", score=80):
    store.add(path, dataset_sha256=dataset, subject_type=kind, subject_id=name, status=status, comment=comment,
              score_shown=score, config_sha256=CONFIG)


# --- the journal ------------------------------------------------------------

def test_an_entry_keeps_everything_it_was_given(journal):
    add(journal, NEEDS_REVIEW, "  проверить\nещё раз ", kind=CASE, name="CASE-T1", score=95)
    entry, = store.entries(journal, A)
    assert (entry.subject, entry.status, entry.comment) == ((CASE, "CASE-T1"), NEEDS_REVIEW, "проверить\nещё раз")
    assert (entry.score_shown, entry.dataset_sha256, entry.config_sha256) == (95, A, CONFIG)
    assert entry.created_at.utcoffset() == timedelta(0)
    assert abs(entry.created_at.now(timezone.utc) - entry.created_at) < timedelta(minutes=1)


def test_history_keeps_every_entry_newest_first(journal):
    for n, status in enumerate((NEEDS_REVIEW, SUSPICIOUS, NO_ISSUE, NO_ISSUE)):
        add(journal, status, f"{n}")
    items = store.entries(journal, A)
    assert [e.comment for e in items] == ["3", "2", "1", "0"]
    assert store.latest(items)[(TRANSACTION, "T1")].comment == "3"


def test_transaction_and_case_with_the_same_name_are_separate(journal):
    add(journal, SUSPICIOUS, kind=TRANSACTION, name="X")
    add(journal, NO_ISSUE, kind=CASE, name="X")
    assert {k: e.status for k, e in store.latest(store.entries(journal, A)).items()} == {
        (TRANSACTION, "X"): SUSPICIOUS, (CASE, "X"): NO_ISSUE}


def test_each_data_file_has_its_own_entries(journal):
    add(journal, dataset=A, comment="a")
    add(journal, dataset=B, comment="b")
    assert [e.comment for e in store.entries(journal, A)] == ["a"]
    assert [e.comment for e in store.entries(journal, B)] == ["b"]
    assert store.entries(journal, "d" * 64) == []


def test_entries_survive_the_end_of_the_program(journal):
    code = ("import os, sys; from pathlib import Path; from feedback import store; "
            f"store.add(Path(sys.argv[1]), dataset_sha256='{A}', subject_type='case', subject_id='CASE-T1', "
            f"status='suspicious', comment='до сбоя', score_shown=90, config_sha256='{CONFIG}'); os._exit(1)")
    env = {**os.environ, "PYTHONPATH": str(ROOT), "PYTHONDONTWRITEBYTECODE": "1"}
    subprocess.run([sys.executable, "-c", code, str(journal)], env=env, cwd=journal.parent.parent)
    assert [e.comment for e in store.entries(journal, A)] == ["до сбоя"]


@pytest.mark.parametrize("sql", ["UPDATE feedback SET status = 'no_issue'", "DELETE FROM feedback"])
def test_saved_entries_cannot_be_changed_or_deleted(journal, sql):
    add(journal)
    with closing(sqlite3.connect(journal)) as db, pytest.raises(sqlite3.IntegrityError):
        db.execute(sql)
    assert store.entries(journal, A)[0].status == SUSPICIOUS


def test_reading_creates_no_file(journal):
    assert store.entries(journal, A) == [] and not journal.parent.exists()


@pytest.mark.skipif(os.name == "nt", reason="Windows has no such file modes")
def test_only_the_owner_can_read_the_journal(journal):
    add(journal)
    assert journal.stat().st_mode & 0o777 == 0o600 and journal.parent.stat().st_mode & 0o777 == 0o700


def test_two_windows_can_save_at_the_same_time(journal):
    with ThreadPoolExecutor(8) as pool:
        list(pool.map(lambda n: add(journal, comment=str(n)), range(40)))
    assert sorted(int(e.comment) for e in store.entries(journal, A)) == list(range(40))


@pytest.mark.parametrize("change", [
    {"status": None}, {"status": "guilty"}, {"comment": "x" * 1001}, {"dataset": "synthetic"},
    {"kind": "account"}, {"name": ""}, {"score": 101},
])
def test_wrong_values_are_refused(journal, change):
    with pytest.raises(FeedbackError):
        add(journal, **change)
    assert store.entries(journal, A) == []


@pytest.mark.parametrize("text", ["'; DROP TABLE feedback; --", "\ud800", "a\x00b", "😀" * 1000, ""])
def test_any_comment_is_stored_as_plain_text(journal, text):
    add(journal, comment=text)
    add(journal, comment="after")
    assert len(store.entries(journal, A)) == 2


def test_exported_comments_cannot_run_as_formulas(journal):
    for text in ("=1+1", " =1+1", "+1", "-1", "@x", "обычный, текст"):
        add(journal, comment=text)
    rows = list(csv.reader(io.StringIO(store.journal_csv(store.entries(journal, A), feedback_view.LABELS).lstrip("\ufeff"))))
    assert [r[4] for r in rows[1:]] == ["'=1+1", "'=1+1", "'+1", "'-1", "'@x", "обычный, текст"]
    assert rows[1][1:4] == ["операция", "T1", "Подозрительно"]


# --- a broken journal -------------------------------------------------------

def broken(kind, path):
    path.parent.mkdir(parents=True, exist_ok=True)
    if kind == "text":
        path.write_bytes(b"this is not a database" * 50)
    elif kind == "cut":
        add(path)
        path.write_bytes(path.read_bytes()[:5000])
    elif kind == "folder":
        path.mkdir()
    elif kind == "other program":
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("CREATE TABLE notes (a)")
    elif kind == "other program, same version":
        add(path)
        with closing(sqlite3.connect(path)) as db:
            db.execute("PRAGMA application_id = 7")
    elif kind == "newer version":
        add(path)
        with closing(sqlite3.connect(path)) as db:
            db.execute("PRAGMA user_version = 99")
    elif kind == "no table":
        add(path)
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("DROP TABLE feedback")
            db.execute("CREATE TABLE feedback (id)")


BROKEN = ["text", "cut", "folder", "other program", "other program, same version", "newer version", "no table"]


@pytest.mark.parametrize("kind", BROKEN)
def test_a_broken_journal_gives_a_message_and_is_left_alone(journal, kind):
    broken(kind, journal)
    before = journal.read_bytes() if journal.is_file() else None
    for action in (lambda: store.entries(journal, A), lambda: add(journal)):
        with pytest.raises(FeedbackError, match="работают как обычно"):
            action()
    assert before is None or journal.read_bytes() == before


@pytest.mark.parametrize("kind", BROKEN)
def test_the_app_works_with_a_broken_journal(journal, kind):
    broken(kind, journal)
    app = start()
    for page in pages.PAGES:
        go(app, page)
        assert not app.exception and not app.error
    app = go(app, pages.RISKS)
    assert app.dataframe[0].value["Оценка"].iloc[0] == 100
    assert any("Журнал мнений не читается" in w.value for w in app.warning)


def test_an_empty_file_becomes_a_journal(journal):
    journal.parent.mkdir()
    journal.touch()
    assert store.entries(journal, A) == []
    add(journal)
    assert len(store.entries(journal, A)) == 1


def test_a_journal_removed_while_the_app_is_open(journal):
    app = review(go(start(), pages.RISKS), SUSPICIOUS)
    shutil.rmtree(journal.parent)
    app.run()
    assert not app.exception and "Пока нет" in sidebar(app)
    assert not review(app, NO_ISSUE).exception and len(saved(journal)) == 1


def test_a_failed_save_keeps_the_typed_text(journal):
    app = go(start(), pages.RISKS)
    journal.parent.write_text("a file where the folder should be")
    review(app, SUSPICIOUS, "важный текст")
    assert not app.exception and any("Мнение не сохранено" in w.value for w in app.warning)
    assert app.text_area[0].value == "важный текст" and app.radio[0].value == SUSPICIOUS


def test_the_app_works_without_a_home_folder(monkeypatch):
    def no_home(self):
        raise RuntimeError("Could not determine home directory.")

    monkeypatch.delenv(store.PATH_VARIABLE)
    monkeypatch.setattr(Path, "expanduser", no_home)
    app = start()
    for page in pages.PAGES:
        go(app, page)
        assert not app.exception and not app.error
    go(app, pages.RISKS)
    assert any("Журнал мнений недоступен" in w.value for w in app.warning)


# --- no effect on results ---------------------------------------------------

def outputs():
    a = analyze(load_csv(DEMO, load_columns(), "transactions.csv"), load_config())
    return results_csv(a), audit_json(a), a.transactions, a.accounts, a.cases, a.findings, account_report_csv(a, "ACC0127")


def test_reviews_change_no_result(journal, tmp_path):
    before = outputs()
    sha = analyze(load_csv(DEMO, load_columns(), "x"), load_config()).dataset.fingerprint
    for n, tx in enumerate(before[2]):
        add(journal, STATUSES[n % 3], "=1", dataset=sha, name=tx, score=before[2][tx].value)
    for case in before[4]:
        add(journal, NO_ISSUE, dataset=sha, kind=CASE, name=case.id, score=case.score)
    assert len(store.entries(journal, sha)) == 1013
    assert outputs() == before
    out = tmp_path / "out.csv"
    assert export_results.main([str(ROOT / "transactions.csv"), "-o", str(out)]) == 0
    assert out.read_bytes() == (ROOT / "results.csv").read_bytes()


def test_calculation_and_export_never_import_reviews():
    for path in [*(ROOT / "trace_lite").rglob("*.py"), ROOT / "export_results.py"]:
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            names = [node.module or ""] if isinstance(node, ast.ImportFrom) else [
                n.name for n in node.names] if isinstance(node, ast.Import) else []
            assert not any(n.split(".")[0] in ("feedback", "ui", "sqlite3") for n in names), path


# --- on the screen ----------------------------------------------------------

def review(app, status, comment=""):
    app.radio[0].set_value(status)
    app.text_area[0].set_value(comment)
    return next(b for b in app.button if b.label == "Сохранить мнение").click().run()


def sha_of_demo():
    return load_csv(DEMO, load_columns(), "x").fingerprint


def html(blocks):
    return " ".join(str(e.proto.body) for e in blocks.get("html"))


def sidebar(app):
    return html(app.sidebar) + " ".join(c.value for c in app.sidebar.caption)


def saved(journal):
    with closing(sqlite3.connect(journal)) as db:
        return db.execute("SELECT subject_type, subject_id, status, comment, score_shown FROM feedback ORDER BY id").fetchall()


def test_reviewing_a_transaction_and_an_earlier_review_of_a_case(journal):
    app = go(start(), pages.RISKS)
    app.text_input(key="risk_query").set_value("T000622").run()
    review(app, NEEDS_REVIEW, "первое")
    assert [s.value for s in app.success] == ["Сохранено."]
    assert app.radio[0].value is None and app.text_area[0].value == ""  # ready for the next one
    review(app, SUSPICIOUS, "второе <b>x</b>")
    assert [e.label for e in app.expander if "Прежние" in e.label] == ["Прежние мнения: 1"]
    assert "первое" in html(app) and "второе &lt;b&gt;x&lt;/b&gt;" in html(app)
    # A case could be reviewed as a whole before. Such entries stay and are shown.
    add(journal, NO_ISSUE, dataset=sha_of_demo(), kind=CASE, name="CASE-T000552", score=100)
    go(app, pages.CASES)
    assert "CASE-T000552</b> дело целиком" in html(app.main) and "Проблем не найдено" in html(app.main)
    assert saved(journal) == [
        (TRANSACTION, "T000622", NEEDS_REVIEW, "первое", 95),
        (TRANSACTION, "T000622", SUSPICIOUS, "второе <b>x</b>", 95),
        (CASE, "CASE-T000552", NO_ISSUE, "", 100),
    ]
    assert "T000622</b> Подозрительно" in sidebar(app) and "CASE-T000552</b> Проблем не найдено" in sidebar(app)
    assert not app.exception


def test_a_review_is_shown_only_at_its_own_transaction():
    app = go(start(), pages.RISKS)
    app.text_input(key="risk_query").set_value("T000622").run()
    review(app, SUSPICIOUS, "только для T000622")
    app.text_input(key="risk_query").set_value("T000277").run()
    assert "только для T000622" not in html(app)
    app.text_input(key="risk_query").set_value("T000622").run()
    assert "только для T000622" in html(app)


def test_nothing_is_saved_without_a_status(journal):
    app = review(go(start(), pages.RISKS), None, "только текст")
    assert any("Выберите мнение" in w.value for w in app.warning)
    assert not journal.exists() and app.text_area[0].value == "только текст"


def test_a_new_session_shows_earlier_reviews():
    review(go(start(), pages.RISKS), SUSPICIOUS, "вчерашнее")
    app = go(start(), pages.RISKS)
    assert "вчерашнее" in html(app) and "Подозрительно" in sidebar(app)


def test_another_file_with_the_same_ids_shows_no_reviews(journal):
    app = go(start(), pages.RISKS)
    app.text_input(key="risk_query").set_value("T000277").run()
    review(app, SUSPICIOUS, "первый файл")
    app.text_area[0].set_value("не сохранено")
    upload(app, OTHER)
    assert "первый файл" not in html(app) and "Пока нет" in sidebar(app)
    assert app.text_area[0].value == ""  # unsaved text does not move to another file
    review(app, NO_ISSUE, "второй файл")
    assert "второй файл" in html(app) and "первый файл" not in html(app)
    upload(app, DEMO, "renamed copy.csv")  # same content, so the same file
    assert "первый файл" in html(app) and "второй файл" not in html(app)
    assert len(saved(journal)) == 2


def test_the_screen_shows_the_same_scores_after_a_review():
    app = go(start(), pages.RISKS)
    before = app.dataframe[0].value
    score = [s for s in html(app).split("tl-scale")[0].split("<b>") if s.startswith("100")]
    review(app, NO_ISSUE)
    assert app.dataframe[0].value.equals(before)
    assert [s for s in html(app).split("tl-scale")[0].split("<b>") if s.startswith("100")] == score != []


def test_reviews_are_marked_as_written_by_a_person():
    app = go(start(), pages.RISKS)
    text = " ".join(c.value for c in app.caption)
    assert feedback_view.NOTE in text and feedback_view.PRIVACY in text
    for part in ("человек, а не программа", "не меняет оценку", "results.csv", "не учится"):
        assert part in feedback_view.NOTE


def test_a_transfer_picked_on_the_graph_is_reviewed_on_the_risk_page(journal):
    app = go(start(), pages.GRAPH)
    app.session_state["graph_pick"] = ("pair", "ACC0141", "ACC0023")
    app.run()
    assert not app.radio and not app.text_area
    app.button(key="graph_tx_to_risks").click().run()
    assert not review(app, SUSPICIOUS).exception
    assert saved(journal) == [(TRANSACTION, "T000554", SUSPICIOUS, "", 100)]


def test_quick_marks_and_reviews_are_independent(journal):
    app = go(start(), pages.CASES)
    press(app, "mark_дело_")
    go(app, pages.RISKS)
    press(app, "mark_операция_")
    assert not journal.exists()
    review(app, NO_ISSUE)
    assert any(b.key.startswith("unmark_операция_") for b in app.button)
    assert any(b.key.startswith("unmark_дело_") for b in go(app, pages.CASES).button)


# --- time -------------------------------------------------------------------

LATE = "2026-12-29T19:30:00+00:00"  # already the next day in Almaty


def add_at(path, moment, dataset=A, name="T1", status=SUSPICIOUS):
    """An entry written at a known moment, in the form the journal uses."""
    add(path)  # creates the journal
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("INSERT INTO feedback VALUES (NULL, ?, ?, 'transaction', ?, ?, '', 80, ?)",
                   (moment, dataset, name, status, CONFIG))


@pytest.fixture
def server_zone(monkeypatch):
    """Move the clock of the server to another time zone."""
    if not hasattr(time, "tzset"):
        pytest.skip("this system cannot change its time zone here")

    def change(name):
        monkeypatch.setenv("TZ", name)
        time.tzset()

    yield change
    monkeypatch.undo()
    time.tzset()


@pytest.mark.parametrize("zone", ["UTC", "Asia/Almaty", "America/New_York"])
@pytest.mark.parametrize("stored, shown", [
    ("2026-12-29T09:58:30+00:00", "29.12.2026 14:58 (Алматы, UTC+5)"),
    (LATE, "30.12.2026 00:30 (Алматы, UTC+5)"),
    ("2026-12-31T19:00:00+00:00", "01.01.2027 00:00 (Алматы, UTC+5)"),
    ("2026-12-29T14:58:30+05:00", "29.12.2026 14:58 (Алматы, UTC+5)"),  # local time already: not moved twice
])
def test_time_is_shown_in_almaty_wherever_the_server_is(journal, server_zone, zone, stored, shown):
    server_zone(zone)
    add_at(journal, stored, dataset=B)
    entry, = store.entries(journal, B)
    assert feedback_view._when(entry) == shown == feedback_view._when(entry)


def test_showing_the_time_changes_nothing_in_the_journal(journal, server_zone):
    server_zone("America/New_York")
    add(journal)
    entry, = store.entries(journal, A)
    before = journal.read_bytes()
    feedback_view._when(entry)
    with closing(sqlite3.connect(journal)) as db:
        text, = db.execute("SELECT created_at FROM feedback").fetchone()
    assert text.endswith("+00:00") and datetime.fromisoformat(text) == entry.created_at
    assert abs(datetime.now(timezone.utc) - entry.created_at) < timedelta(minutes=1)
    assert journal.read_bytes() == before


@pytest.mark.parametrize("zone", ["UTC", "Asia/Almaty"])
def test_exported_journal_stays_in_utc(journal, server_zone, zone):
    server_zone(zone)
    add_at(journal, LATE, dataset=B)
    rows = list(csv.reader(io.StringIO(store.journal_csv(store.entries(journal, B), feedback_view.LABELS).lstrip("\ufeff"))))
    assert rows[0][0] == "Время (UTC)" and rows[1][0] == "2026-12-29 19:30:00"


def test_the_screen_shows_almaty_time_and_leaves_transaction_times_alone(journal, server_zone):
    server_zone("UTC")
    sha = sha_of_demo()
    add_at(journal, LATE, dataset=sha, name="T000622")
    app = go(open_demo(), pages.RISKS)
    app.text_input(key="risk_query").set_value("T000622").run()
    assert "30.12.2026 00:30 (Алматы, UTC+5)" in html(app)
    assert "21.11.2026 11:34:14" in html(app)  # exactly as in transactions.csv


# --- after a refresh --------------------------------------------------------

def test_a_saved_review_is_there_after_a_refresh_and_a_mark_is_not(journal):
    app = go(open_demo(), pages.RISKS)
    app.text_input(key="risk_query").set_value("T000622").run()
    press(app, "mark_операция_T000622")
    review(app, SUSPICIOUS, "до обновления")
    assert app.sidebar.text  # the temporary mark
    app = refresh(app)
    assert not app.exception and "T000622</b> Подозрительно" in sidebar(app)
    assert not app.sidebar.text
    go(app, pages.RISKS).text_input(key="risk_query").set_value("T000622").run()
    assert "до обновления" in html(app)
    assert saved(journal) == [(TRANSACTION, "T000622", SUSPICIOUS, "до обновления", 95)]


def test_saved_is_never_shown_when_the_commit_fails(journal, monkeypatch):
    app = review(go(open_demo(), pages.RISKS), NEEDS_REVIEW, "первое")
    assert [s.value for s in app.success] == ["Сохранено."]
    monkeypatch.setattr(store, "_WAIT", 0.1)
    with closing(sqlite3.connect(journal, isolation_level=None)) as reader:
        # Another program is reading: the new row can be prepared, but not committed.
        reader.execute("BEGIN")
        reader.execute("SELECT count(*) FROM feedback").fetchone()
        review(app, SUSPICIOUS, "не записано")
        assert not app.exception and not app.success
        assert any("Мнение не сохранено" in w.value for w in app.warning)
        assert app.text_area[0].value == "не записано"
        reader.execute("ROLLBACK")
    assert [row[3] for row in saved(journal)] == ["первое"]
    assert "не записано" not in html(app.run())


def test_the_address_never_holds_anything_from_a_review():
    app = go(open_demo(), pages.RISKS)
    press(app, "mark_операция_")
    review(app, SUSPICIOUS, "личный комментарий")
    assert address(app) == {"demo": "1"}


# --- honest wording ---------------------------------------------------------

def test_the_form_says_who_can_see_a_review_before_it_is_saved():
    text = " ".join(c.value for c in go(open_demo(), pages.RISKS).main.caption)
    assert feedback_view.SHARED in text and feedback_view.PRIVACY in text and feedback_view.NOTE in text


def test_storage_is_described_as_the_server_and_not_the_users_computer(journal):
    app = open_demo()
    assert "Пока нет" in sidebar(app) and feedback_view.STORAGE in sidebar(app)
    review(go(app, pages.RISKS), NO_ISSUE)
    assert feedback_view.STORAGE in sidebar(app) and feedback_view.MAY_BE_LOST in sidebar(app)
    assert "сервер, а не ваш компьютер" in feedback_view.STORAGE
    for path in [ROOT / "app.py", *(ROOT / "ui").glob("*.py")]:
        assert "на этом компьютере" not in path.read_text(encoding="utf-8"), path


def test_saved_reviews_and_temporary_marks_have_different_names():
    app = go(open_demo(), pages.RISKS)
    headers = [h.value for h in app.sidebar.header]
    assert headers == ["Файл", "Сохранённые мнения", "Временные отметки"]
    assert "Это не сохранённые мнения" in sidebar(app)
    press(app, "mark_операция_")
    assert "Отметки пропадут после обновления страницы" in sidebar(app)  # also when there are marks


# --- nothing private in the repository --------------------------------------

def test_default_journal_is_outside_the_project(monkeypatch):
    monkeypatch.delenv(store.PATH_VARIABLE)
    assert not store.default_path().is_relative_to(ROOT)


@pytest.mark.skipif(shutil.which("git") is None, reason="needs git")
def test_git_ignores_private_and_generated_files_but_not_the_code(tmp_path):
    shutil.copy(ROOT / ".gitignore", tmp_path)
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    private = ["feedback.db", "feedback.db-wal", "feedback.db-shm", "feedback.db-journal", "data/feedback.db",
               ".trace_lite/feedback.db", "analyst_feedback.csv", "analyst_feedback (1).csv", "x.sqlite3",
               "audit.json", "audit (1).json", "for_review.csv", "report_ACC0127.csv", ".env", ".streamlit/secrets.toml"]
    public = ["feedback/store.py", "feedback/__init__.py", "ui/feedback_view.py", "transactions.csv", "results.csv",
              "docs/report.html", ".streamlit/config.toml", "config/scoring.json"]
    found = subprocess.run(["git", "check-ignore", "--no-index", *private, *public], cwd=tmp_path,
                           capture_output=True, text=True).stdout.split("\n")
    assert [f.strip('"') for f in found if f] == private


def test_project_contains_no_journal():
    assert not [p for pattern in ("*.db", "*.db-*", "*.sqlite*", "analyst_feedback*.csv") for p in ROOT.rglob(pattern)
                if ".venv" not in p.parts]
