"""The analyst's own reviews on the screen, kept apart from calculated risk.

There is one form, for a transaction on the risk page. Other places only show
what is already written.
"""

from __future__ import annotations

import threading
import time
from datetime import timedelta, timezone

import streamlit as st

from feedback import store
from trace_lite.model import plural
from trace_lite.pipeline import Analysis

from . import theme

LABELS = {
    store.NEEDS_REVIEW: "Нужна проверка",
    store.SUSPICIOUS: "Подозрительно",
    store.NO_ISSUE: "Проблем не найдено",
    store.TRANSACTION: "операция",
    store.CASE: "дело",
}
NOTE = "Это пишет человек, а не программа. Мнение не меняет оценку риска, дела и results.csv, и программа на нём не учится."
PRIVACY = "Не указывайте имена, телефоны, номера карт и другие личные данные."
SHARED = "Мнение и комментарий увидят все, кто откроет в этом приложении такой же файл."
STORAGE = "Они хранятся там, где запущено приложение. У облачной версии это её сервер, а не ваш компьютер."
MAY_BE_LOST = "Перезапуск облачного сервера может их стереть, поэтому скачайте журнал."
# Asia/Almaty. All of Kazakhstan has used UTC+5 since March 2024, before the first
# review was written. A fixed offset is also right where the time zone list is old or missing.
ALMATY = timezone(timedelta(hours=5))
SHOWN_IN_SIDEBAR = 6
SHOWN_IN_CASE = 3
DOUBLE_CLICK = 5.0  # seconds
_saving = threading.Lock()


def _entries(analysis: Analysis) -> list[store.Entry]:
    return store.entries(store.default_path(), analysis.dataset.fingerprint)


def _when(entry: store.Entry) -> str:
    """The journal keeps UTC. This is the only place that turns it into local time."""
    return f"{entry.created_at.astimezone(ALMATY):%d.%m.%Y %H:%M} (Алматы, UTC+5)"


def _show(entry: store.Entry, analysis: Analysis) -> None:
    then = f"оценка системы тогда: {entry.score_shown}"
    if entry.config_sha256 != analysis.config.fingerprint:
        then += ", расчёт был с другими настройками"
    theme.review(LABELS[entry.status], f"{_when(entry)}, {then}", entry.comment)


def _save(analysis: Analysis, kind: str, name: str, score: int, keys: tuple[str, str, str]) -> None:
    status_key, comment_key, note_key = keys
    status, comment = st.session_state.get(status_key), st.session_state.get(comment_key) or ""
    subject = (analysis.dataset.fingerprint, kind, name)
    # Streamlit handles the two clicks of a double click at the same moment in two threads,
    # so looking for the first save and writing have to be one step.
    with _saving:
        last = st.session_state.setdefault("feedback_last", [])  # this visitor's own last save
        repeated = (last and last[0] == subject and time.monotonic() - last[2] < DOUBLE_CLICK
                    and (status, comment) in (last[1], (None, "")))
        if not repeated:
            try:
                store.add(
                    store.default_path(), dataset_sha256=analysis.dataset.fingerprint, subject_type=kind,
                    subject_id=name, status=status, comment=comment, score_shown=score,
                    config_sha256=analysis.config.fingerprint,
                )
            except store.FeedbackError as error:
                st.session_state[note_key] = str(error)  # the typed text stays in the form
                return
            # Not st.session_state: Streamlit may stop a run there, and this must not be lost.
            last[:] = subject, (status, comment), time.monotonic()
    st.session_state[status_key], st.session_state[comment_key] = None, ""
    st.session_state[note_key] = ""


def panel(analysis: Analysis, kind: str, name: str, score: int) -> None:
    """The review form, with everything said before."""
    prefix = f"feedback_{analysis.dataset.fingerprint}_{kind}_{name}"
    keys = (f"{prefix}_status", f"{prefix}_comment", f"{prefix}_note")
    with st.container(border=True, key=f"review_{kind}"):
        st.subheader("Мнение аналитика")
        theme.review_line(name, LABELS[kind])
        st.caption(NOTE)
        try:
            mine = [e for e in _entries(analysis) if e.subject == (kind, name)]
        except store.FeedbackError as error:
            st.warning(str(error))
            return
        if mine:
            _show(mine[0], analysis)
            if len(mine) > 1:
                with st.expander(f"Прежние мнения: {len(mine) - 1}"):
                    for entry in mine[1:]:
                        _show(entry, analysis)
        with st.form(f"{prefix}_form", border=False):
            st.radio("Новое мнение" if mine else "Ваше мнение", store.STATUSES, index=None,
                     format_func=LABELS.get, key=keys[0])
            st.text_area("Комментарий, можно не заполнять", max_chars=store.MAX_COMMENT, key=keys[1], height=90,
                         help="Новая запись не заменяет прежние: все они остаются в истории.")
            st.caption(f"{SHARED} {PRIVACY}")
            st.form_submit_button("Сохранить мнение", type="primary", on_click=_save,
                                  args=(analysis, kind, name, score, keys))
        problem = st.session_state.pop(keys[2], None)
        if problem:
            st.warning(problem)
        elif problem == "":  # set only after the journal has confirmed the new entry
            st.success("Сохранено.")


def written(analysis: Analysis, tx_id: str) -> None:
    """The newest review of a transaction, only to read. Nothing if there is none."""
    try:
        mine = [e for e in _entries(analysis) if e.subject == (store.TRANSACTION, tx_id)]
    except store.FeedbackError:
        return  # the left panel already says what is wrong
    if mine:
        st.markdown("**Мнение аналитика**")
        _show(mine[0], analysis)


def about_case(analysis: Analysis, case) -> tuple[list[store.Entry], list[store.Entry], str]:
    """The newest review of each transaction, every review of the whole case, and what went wrong."""
    try:
        items = _entries(analysis)
    except store.FeedbackError as error:
        return [], [], str(error)
    newest = [e for e in store.latest(items).values()
              if e.subject_type == store.TRANSACTION and e.subject_id in case.membership]
    return newest, [e for e in items if e.subject == (store.CASE, case.id)], ""


def case_reviews(analysis: Analysis, case) -> None:
    """What has been written about a case and its transactions, only to read."""
    newest, whole, problem = about_case(analysis, case)
    if problem:
        st.warning(problem)
        return
    st.caption(f"Есть у {len(newest)} из {plural(len(case.membership), 'операции', 'операций', 'операций')} дела. "
               "Новое мнение записывают у операции в разделе «Риски».")
    if whole:
        theme.review_line(case.id, "дело целиком")
        _show(whole[0], analysis)
        if len(whole) > 1:
            with st.expander(f"Прежние мнения о деле: {len(whole) - 1}"):
                for entry in whole[1:]:
                    _show(entry, analysis)
    for entry in newest[:SHOWN_IN_CASE]:
        _show_named(entry, analysis)
    if len(newest) > SHOWN_IN_CASE:
        with st.expander(f"Мнения о других операциях дела: {len(newest) - SHOWN_IN_CASE}"):
            for entry in newest[SHOWN_IN_CASE:]:
                _show_named(entry, analysis)


def _show_named(entry: store.Entry, analysis: Analysis) -> None:
    theme.review_line(entry.subject_id, LABELS[entry.subject_type])
    _show(entry, analysis)


def sidebar(analysis: Analysis) -> None:
    """A summary for this data file: the newest review of each transaction and case."""
    with st.sidebar:
        st.header("Сохранённые мнения")
        try:
            items = _entries(analysis)
        except store.FeedbackError as error:
            st.caption(str(error))
            return
        if not items:
            st.caption("Пока нет. Мнение записывают у операции в разделе «Риски».")
            _where_stored(STORAGE)
            return
        newest = list(store.latest(items).values())
        for entry in newest[:SHOWN_IN_SIDEBAR]:
            theme.review_line(entry.subject_id, LABELS[entry.status])
        if len(newest) > SHOWN_IN_SIDEBAR:
            st.caption(f"И ещё {len(newest) - SHOWN_IN_SIDEBAR}. Полный список в файле.")
        st.caption(f"Всего {plural(len(items), 'запись', 'записи', 'записей')}, только к этому файлу.")
        st.caption(MAY_BE_LOST)
        st.download_button("Скачать журнал", store.journal_csv(items, LABELS), "analyst_feedback.csv", "text/csv",
                           key="feedback_csv")
        _where_stored(STORAGE)


def _where_stored(text: str) -> None:
    with st.expander("Где хранятся мнения"):
        st.caption(text)
