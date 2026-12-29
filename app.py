"""TRACE Lite web interface. Start with: streamlit run app.py"""

from __future__ import annotations

import csv
import io
from pathlib import Path

import streamlit as st

from trace_lite.config import ConfigError, load_columns, load_config
from trace_lite.ingest import IngestError, load_csv
from trace_lite.pipeline import Analysis, analyze
from trace_lite.report import DISCLAIMER
from ui import feedback_view, pages, theme

DEMO = Path(__file__).resolve().parent / "transactions.csv"

st.set_page_config(page_title="TRACE Lite", page_icon="🔎", layout="wide")


@st.cache_resource(max_entries=4, show_spinner="Анализирую переводы…")
def run_analysis(data: bytes, name: str, config_fingerprint: str) -> Analysis:
    return analyze(load_csv(data, load_columns(), name), load_config())


def choose_file() -> tuple[bytes, str] | None:
    with st.sidebar:
        st.header("Файл")
        upload = st.file_uploader("Загрузите CSV с транзакциями", type=["csv"], key="upload")
        if upload is not None:
            _remember_demo(False)
            return upload.getvalue(), upload.name
    # A refresh starts a new session. The address then says that the demo was open.
    if DEMO.exists() and st.session_state.get("use_demo", st.query_params.get("demo") == "1"):
        _remember_demo(True)
        return DEMO.read_bytes(), DEMO.name
    return None


def _remember_demo(is_open: bool) -> None:
    """Only this one fact goes into the address: nothing from a file or a review."""
    st.session_state["use_demo"] = is_open
    if is_open and st.query_params.get("demo") != "1":
        st.query_params["demo"] = "1"
    elif not is_open and "demo" in st.query_params:
        del st.query_params["demo"]


def marked_list(analysis: Analysis) -> None:
    marked = pages.review_marks(analysis)
    with st.sidebar:
        st.header("Временные отметки")
        st.caption(("" if marked else "Пока пусто. ") + "Отметки пропадут после обновления страницы. Это не сохранённые мнения.")
        if not marked:
            return
        out = io.StringIO()
        writer = csv.writer(out, lineterminator="\n")
        writer.writerow(["Тип", "Номер"])
        for kind, name in marked:
            st.text(f"{kind}: {name}")
            writer.writerow([kind, name])
        st.download_button("Скачать список", "\ufeff" + out.getvalue(), "for_review.csv", "text/csv", key="marked_csv")


def main() -> None:
    theme.apply()
    head = st.empty()
    theme.header(head)
    # The progress message has its own place. Without it the message pushed the
    # widgets below aside, and after a change of file they looked empty.
    progress = st.container()
    top = st.container(key="top")
    source = choose_file()
    if source is None:
        pages.welcome_page(demo=DEMO.exists())
        return
    try:
        with progress:
            analysis = run_analysis(*source, load_config().fingerprint)
    except IngestError as error:
        st.error(f"Файл не удалось прочитать. {error}")
        return
    except ConfigError as error:
        st.error(f"Ошибка в настройках. {error}")
        return

    theme.header(head, source[1])
    pages.start_at_top(top)
    st.session_state.setdefault("page", pages.OVERVIEW)
    page = st.segmented_control("Раздел", pages.PAGES, key="page", required=True, label_visibility="collapsed")
    pages.note_visit(page)
    {
        pages.OVERVIEW: pages.overview_page,
        pages.RISKS: pages.risks_page,
        pages.CASES: pages.cases_page,
        pages.GRAPH: pages.graph_page,
        pages.ABOUT: pages.about_page,
    }[page](analysis)
    feedback_view.sidebar(analysis)
    marked_list(analysis)
    if page != pages.ABOUT:  # that page opens with the same words
        st.divider()
        st.caption(DISCLAIMER)


main()
