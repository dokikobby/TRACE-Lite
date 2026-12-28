"""The analyst's own reviews on the screen, kept apart from calculated risk."""

from __future__ import annotations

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
SHOWN_IN_SIDEBAR = 6


def _entries(analysis: Analysis) -> list[store.Entry]:
    return store.entries(store.default_path(), analysis.dataset.fingerprint)


def _when(entry: store.Entry) -> str:
    return f"{entry.created_at.astimezone():%d.%m.%Y %H:%M}"


def _show(entry: store.Entry, analysis: Analysis) -> None:
    then = f"оценка системы тогда: {entry.score_shown}"
    if entry.config_sha256 != analysis.config.fingerprint:
        then += ", расчёт был с другими настройками"
    theme.review(LABELS[entry.status], f"{_when(entry)}, {then}", entry.comment)


def _save(analysis: Analysis, kind: str, name: str, score: int, keys: tuple[str, str, str]) -> None:
    status_key, comment_key, note_key = keys
    status, comment = st.session_state.get(status_key), st.session_state.get(comment_key) or ""
    try:
        store.add(
            store.default_path(), dataset_sha256=analysis.dataset.fingerprint, subject_type=kind, subject_id=name,
            status=status, comment=comment, score_shown=score, config_sha256=analysis.config.fingerprint,
        )
    except store.FeedbackError as error:
        st.session_state[note_key] = str(error)  # the typed text stays in the form
        return
    st.session_state[status_key], st.session_state[comment_key] = None, ""
    st.session_state[note_key] = ""


def panel(analysis: Analysis, kind: str, name: str, score: int) -> None:
    """The review form for one transaction or case, with everything said before."""
    prefix = f"feedback_{analysis.dataset.fingerprint}_{kind}_{name}"
    keys = (f"{prefix}_status", f"{prefix}_comment", f"{prefix}_note")
    with st.container(border=True, key=f"review_{kind}"):
        st.markdown("**Мнение аналитика**")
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
            st.caption(PRIVACY)
            st.form_submit_button("Сохранить мнение", on_click=_save, args=(analysis, kind, name, score, keys))
        problem = st.session_state.pop(keys[2], None)
        if problem:
            st.warning(problem)
        elif problem == "":
            st.success("Сохранено.")


def sidebar(analysis: Analysis) -> None:
    """A summary for this data file: the newest review of each transaction and case."""
    with st.sidebar:
        st.header("Мнения аналитика")
        try:
            items = _entries(analysis)
        except store.FeedbackError as error:
            st.caption(str(error))
            return
        if not items:
            st.caption("Пока нет. Их можно оставить у операции или дела. Они хранятся на этом компьютере и после перезапуска.")
            return
        newest = list(store.latest(items).values())
        for entry in newest[:SHOWN_IN_SIDEBAR]:
            theme.review_line(entry.subject_id, LABELS[entry.status])
        if len(newest) > SHOWN_IN_SIDEBAR:
            st.caption(f"И ещё {len(newest) - SHOWN_IN_SIDEBAR}. Полный список в файле.")
        st.caption(f"Всего {plural(len(items), 'запись', 'записи', 'записей')}, только к этому файлу.")
        st.download_button("Скачать журнал", store.journal_csv(items, LABELS), "analyst_feedback.csv", "text/csv",
                           key="feedback_csv")
