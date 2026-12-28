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
            st.session_state["use_demo"] = False
            return upload.getvalue(), upload.name
        if DEMO.exists():
            st.button("Открыть демо-файл", key="demo", width="stretch",
                      on_click=st.session_state.__setitem__, args=("use_demo", True))
            if st.session_state.get("use_demo"):
                return DEMO.read_bytes(), DEMO.name
    return None


def marked_list(analysis: Analysis) -> None:
    marked = pages.review_marks(analysis)
    with st.sidebar:
        st.header("Отмечено для проверки")
        if not marked:
            st.caption("Пока пусто. Отметки относятся только к этому файлу и хранятся до закрытия или обновления страницы.")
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

    theme.header(head, source[1], pages.file_summary(analysis))
    st.session_state.setdefault("page", pages.DATA)
    page = st.segmented_control("Раздел", pages.PAGES, key="page", required=True, label_visibility="collapsed")
    {
        pages.DATA: pages.data_page,
        pages.RISKS: pages.risks_page,
        pages.CASES: pages.cases_page,
        pages.GRAPH: pages.graph_page,
        pages.ABOUT: pages.about_page,
    }[page](analysis)
    marked_list(analysis)
    feedback_view.sidebar(analysis)
    st.divider()
    st.caption(DISCLAIMER)


main()
