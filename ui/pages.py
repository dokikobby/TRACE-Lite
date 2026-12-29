"""The five screens. They display results and never calculate scores.

Each has one job. Overview says what is in the file and where to begin. Risks is
where a transaction or an account is examined and reviewed. Cases shows how
transfers are connected. Graph explores the network. The last one explains the rules.

Risks and Cases are built alike: a list, then one opened item in three parts
(what it is, why it needs attention, what to do next), then details on request.
When another screen has what is needed, a button opens it at the right place.
"""

from __future__ import annotations

from collections import Counter

import pandas as pd
import streamlit as st

from feedback.store import TRANSACTION
from trace_lite.explain import GUESS, advice, cap_example, explain_account, explain_transaction
from trace_lite.links import CaseLinks, DirectLink, Side
from trace_lite.model import ROLE_LABELS, accounts_text, money, plural, transfers
from trace_lite.pipeline import Analysis
from trace_lite.report import (
    DISCLAIMER,
    account_report_csv,
    account_summary,
    audit_json,
    results_csv,
)
from trace_lite.rules import CONTEXT, PATTERN, REGISTRY
from trace_lite.scoring import HIGH, LOW, MEDIUM

from . import feedback_view, graph_view, network, tables, theme
from .network import ACCOUNT, PAIR

OVERVIEW, RISKS, CASES, GRAPH, ABOUT = "Обзор", "Риски", "Дела", "Граф", "Как это работает"
PAGES = [OVERVIEW, RISKS, CASES, GRAPH, ABOUT]

COLUMNS = {
    "Оценка": st.column_config.ProgressColumn("Оценка", min_value=0, max_value=100, format="%d", width="small",
                                              color=theme.MUTED),
    "Сумма, ₸": st.column_config.NumberColumn(format="localized"),
    "Оборот, ₸": st.column_config.NumberColumn(format="localized", help="Сумма всех шагов. Одни и те же деньги учтены на каждом."),
    "Начало": st.column_config.DatetimeColumn(format="DD.MM.YYYY HH:mm"),
    "Мнение": st.column_config.TextColumn(width="medium"),
    "Почему в деле": st.column_config.TextColumn(width="large"),
    "Отправлено ему, ₸": st.column_config.NumberColumn(format="localized"),
    "Получено от него, ₸": st.column_config.NumberColumn(format="localized"),
    "Время": st.column_config.DatetimeColumn(format="DD.MM.YYYY HH:mm:ss"),
    "Причины": st.column_config.TextColumn(width="large"),
    "Объяснение": st.column_config.TextColumn(width="large"),
}
CHART = {"displayModeBar": False, "scrollZoom": True}
OPERATIONS, ACCOUNTS = "Операции", "Счета"  # what the risk page lists
RISK_ITEM = {OPERATIONS: "risk_tx", ACCOUNTS: "risk_account"}  # what is open in each list
LIST_HEIGHT = 318  # eight rows, so the opened item is on the same screen
CASES_ON_OVERVIEW = 5
NODE_NOTE = "Цвет и число у счёта — риск самого счёта, а не дела."
MAX_STYLED_CELLS = 200_000  # pandas refuses to colour much larger tables
LEVEL_ICON = {HIGH: ":red[■]", MEDIUM: ":yellow[◆]", LOW: ":green[●]"}
LEVEL_COLOR = {tables.LEVEL_MARK[x]: f"color: {theme.COLOR[x]}" for x in (HIGH, MEDIUM, LOW)}


def _table(frame, height: int = 560, **kwargs):
    """A table no taller than its rows, so a short one has no empty grid."""
    height = min(height, 38 + 35 * max(1, len(frame)))
    columns = {k: v for k, v in COLUMNS.items() if k in frame.columns}
    if "Уровень" in frame.columns and frame.size <= MAX_STYLED_CELLS:
        frame = frame.style.map(LEVEL_COLOR.get, subset=["Уровень"])
    return st.dataframe(frame, hide_index=True, width="stretch", height=height, column_config=columns, **kwargs)


def _open(page: str, **state) -> None:
    st.session_state["page"] = page
    st.session_state["opened"] = st.session_state.get("opened_before", 0) + 1
    for key, value in state.items():
        st.session_state[key] = value
    _new_visit()


def _new_visit() -> None:
    """Lists drawn after this start afresh and highlight what is open now."""
    st.session_state["visit"] = st.session_state.get("visit", 0) + 1


def note_visit(page: str) -> None:
    if st.session_state.get("page_shown") != page:
        st.session_state["page_shown"] = page
        _new_visit()


def _restore(analysis: Analysis, name: str) -> None:
    """Streamlit forgets the controls of a closed page. This brings them back for the same file."""
    for key, value in st.session_state.get("kept", {}).get((analysis.dataset.fingerprint, name), {}).items():
        if key not in st.session_state:
            st.session_state[key] = value


def _keep(analysis: Analysis, name: str, *keys: str) -> None:
    saved = st.session_state.setdefault("kept", {}).setdefault((analysis.dataset.fingerprint, name), {})
    saved.update({key: st.session_state[key] for key in keys if key in st.session_state})


def _pick_row(analysis: Analysis, frame, column: str, state_key: str, view: str, prefer: str = "", **table) -> str:
    """A list where one row is always open. Its name is kept, so coming back opens the same one."""
    state, names = st.session_state, list(frame[column])
    key = f"{state_key}_list_{analysis.dataset.fingerprint[:12]}_{view}_{state.get('visit', 0)}"
    shown = state.get(f"{state_key}_shown", ("", 0))
    if shown[0] != key:  # another list: highlight what is open
        name = prefer if prefer in names else state.get(state_key)
        state[state_key] = name if name in names else names[0]
        shown = state[f"{state_key}_shown"] = (key, names.index(state[state_key]))
    elif state.get(state_key) not in names:
        state[state_key] = names[0]

    def chosen() -> None:
        rows = state[key].selection.rows
        if rows and rows[0] < len(names):
            state[state_key] = names[rows[0]]
        else:  # a second click on the open row: it stays open
            _new_visit()

    _table(frame, height=LIST_HEIGHT, key=key, on_select=chosen, selection_mode="single-row",
           selection_default={"selection": {"rows": [shown[1]]}}, **table)
    return state[state_key]


def start_at_top(place) -> None:
    """A page opened by a button starts at its top. Streamlit would keep the old scroll position."""
    number = st.session_state.pop("opened", None)
    if number:
        st.session_state["opened_before"] = number  # a new number, so the browser runs it again
        place.html(f"<script>/* {int(number)} */ document.querySelector('[data-testid=\"stMain\"]')?.scrollTo(0, 0)</script>",
                   unsafe_allow_javascript=True)  # fixed text, nothing from a file


def _open_in_risks(analysis: Analysis, kind: str, name: str) -> None:
    """Show one transaction or account on the risk page, whatever its level."""
    score = (analysis.transactions if kind == OPERATIONS else analysis.accounts)[name]
    levels = [HIGH, MEDIUM] if score.level != LOW else [HIGH, MEDIUM, LOW]
    _open(RISKS, risk_kind=kind, risk_query=name, risk_levels=levels, **{RISK_ITEM[kind]: name})


def _open_case(case_id: str, tx_id: str) -> None:
    """Open the case with the transaction it was reached from already chosen."""
    _open(CASES, case_id=case_id, **{f"case_tx_{case_id}": tx_id})


def _open_account_transactions(account: str) -> None:
    _open(RISKS, risk_kind=OPERATIONS, risk_query=account, risk_levels=[])


def _show_whole_list(kind: str) -> None:
    _open(RISKS, risk_kind=kind, risk_query="", risk_levels=[HIGH, MEDIUM])


def _open_in_graph(analysis: Analysis, account: str, pick: tuple | None = None, **state) -> None:
    """Open the network around an account, with something selected in it."""
    _open(GRAPH, graph_account=account, graph_scope=(analysis.dataset.fingerprint, account), **state)
    _select(pick)


def _open_transfer_in_graph(analysis: Analysis, tx_id: str) -> None:
    tx = analysis.context.by_id[tx_id]
    # Ordinary transfers are hidden on the graph at first, and this may be one.
    ordinary = {"graph_ordinary": True} if analysis.transactions[tx_id].level == LOW else {}
    _open_in_graph(analysis, tx.sender, (PAIR, tx.sender, tx.receiver), graph_tx=tx_id, **ordinary)


def _open_case_in_graph(analysis: Analysis, case) -> None:
    account, step, ordinary = case_focus(analysis, case)
    _open_in_graph(analysis, account, (ACCOUNT, account), graph_steps=step, graph_ordinary=ordinary)


def case_focus(analysis: Analysis, case) -> tuple[str, int, bool]:
    """The account and number of steps that show the whole case in the smallest network."""
    found = []
    for ordinary in (False, True):
        for account in case.roles:
            net = network.build_network(analysis, account, ordinary)
            for step in range(1, net.steps + 1):
                view = net.at(step, analysis.accounts)
                missing = len(set(case.membership) - {t.id for t in view.transactions})
                found.append((missing, ordinary, len(view.levels), step, -analysis.accounts[account].value, account))
        if found and min(found)[0] == 0:
            break
    best = min(found)
    return best[5], best[3], best[1]


def review_marks(analysis: Analysis) -> dict:
    """Marks made on this exact file. Another file has its own, even if IDs repeat."""
    return st.session_state.setdefault("marked", {}).setdefault(analysis.dataset.fingerprint, {})


def _mark_button(analysis: Analysis, kind: str, name: str) -> None:
    marked = review_marks(analysis)
    key = (kind, name)
    if key in marked:
        st.button("✓ Отмечено. Снять отметку", key=f"unmark_{kind}_{name}", on_click=marked.pop, args=(key, None))
    else:
        st.button(
            "Отметить для проверки", key=f"mark_{kind}_{name}",
            help="Временная отметка, до обновления страницы. Чтобы сохранить вывод, запишите мнение аналитика.",
            on_click=marked.__setitem__, args=(key, True),
        )


def welcome_page(demo: bool) -> None:
    left, right = st.columns([1.25, 1], gap="large")
    with left:
        st.html(
            '<div class="tl-title">Проследите путь денег</div>'
            '<div class="tl-lead">TRACE находит переводы, которые стоит проверить, объясняет каждую оценку '
            "и показывает, как деньги шли между счетами.</div>"
        )
        st.write("Загрузите CSV с транзакциями в панели слева или начните с готового примера.")
        if demo:
            st.button("Открыть демо-файл", key="demo_start", type="primary",
                      on_click=st.session_state.__setitem__, args=("use_demo", True))
    with right.container(border=True):
        theme.level_key()
    st.caption(DISCLAIMER)


def _operations(count: int) -> str:
    return plural(count, "операция", "операции", "операций")


def overview_page(analysis: Analysis) -> None:
    data = analysis.dataset
    theme.page(OVERVIEW, "Что в файле, что нашла система и с чего начать проверку.")
    if data.issues:
        st.warning(f"Не удалось прочитать строк: {len(data.issues)}. Они не участвуют в анализе.")
        with st.expander("Какие строки не прочитаны"):
            st.dataframe(
                [{"Строка": i.line, "Операция": i.transaction_id, "Проблема": i.message} for i in data.issues[:500]],
                hide_index=True, width="stretch",
            )
    for note in data.warnings:
        st.info(note)
    a, b, c, d = st.columns([1, 1, 1.5, 1.7])
    a.metric("Транзакций", f"{len(data.transactions):,}".replace(",", " "))
    b.metric("Счетов", len(data.accounts))
    c.metric("Общая сумма", money(data.total_amount))
    times = [t.ts for t in data.transactions]
    d.metric("Период", f"{min(times):%d.%m} – {max(times):%d.%m.%Y}")

    levels, linked = st.columns([1, 1.35], gap="large")
    with levels:
        st.subheader("Риск операций")
        theme.distribution(Counter(s.level for s in analysis.transactions.values()))
        st.button("Разобрать операции", key="overview_risks", type="primary", on_click=_show_whole_list, args=(OPERATIONS,),
                  help="В разделе «Риски» сверху самые рискованные операции, с причинами и расчётом.")
    with linked:
        st.subheader("Связанные операции")
        _overview_cases(analysis)
    with st.expander("Исходные данные файла"):
        _table(tables.raw_table(analysis), height=520)


def _overview_cases(analysis: Analysis) -> None:
    if not analysis.cases:
        st.write("Связанных групп подозрительных операций не найдено.")
        return
    count, alone = len(analysis.cases), len(_outside_cases(analysis))
    inside = sum(len(c.transactions) for c in analysis.cases)
    st.write(
        f"Система связала {plural(inside, 'операцию', 'операции', 'операций')} в {plural(count, 'дело', 'дела', 'дел')}. "
        "В каждом видно, как двигались деньги."
        + (f" Высокий риск вне дел: {_operations(alone)}." if alone else "")
    )
    for case in analysis.cases[:CASES_ON_OVERVIEW]:
        line, action = st.columns([1.9, 1], vertical_alignment="center")
        with line:
            theme.case_line(case.score, case.level, case.title,
                            f"{_operations(len(case.transactions))}, {accounts_text(len(case.roles))}, начало {case.start:%d.%m %H:%M}")
        action.button(f"Открыть {_plain(case.id)}", key=f"overview_{case.id}", width="stretch",
                      on_click=_open, args=(CASES,), kwargs={"case_id": case.id})
    if count > CASES_ON_OVERVIEW:
        st.button(f"Все дела: {count}", key="overview_cases", on_click=_open, args=(CASES,))


def _outside_cases(analysis: Analysis) -> list:
    """High risk, but not connected with anything else."""
    inside = {t.id for c in analysis.cases for t in c.transactions}
    return [t for t in analysis.context.txs
            if analysis.transactions[t.id].level == HIGH and t.id not in inside]


def risks_page(analysis: Analysis) -> None:
    state = st.session_state
    title, export = st.columns([3, 1], vertical_alignment="bottom")
    with title:
        theme.page(RISKS, "Почему операция или счёт требуют внимания. Оценка операции и оценка счёта — разные показатели.")
    if analysis.dataset.issues:
        export.caption("results.csv недоступен: в файле есть нечитаемые строки, и список операций был бы неполным.")
    else:
        export.download_button("Скачать results.csv", results_csv(analysis), "results.csv", "text/csv", key="results",
                               width="stretch", help="Оценки всех операций файла.")

    _restore(analysis, RISKS)
    state.setdefault("risk_kind", OPERATIONS)
    state.setdefault("risk_levels", [HIGH, MEDIUM])
    left, middle, right = st.columns([1.1, 2.1, 1.5], vertical_alignment="bottom")
    kind = left.segmented_control("Что показать", [OPERATIONS, ACCOUNTS], key="risk_kind", required=True)
    by_account = kind == ACCOUNTS
    counts = Counter(s.level for s in (analysis.accounts if by_account else analysis.transactions).values())
    chosen = _level_filter(middle, counts)
    query = right.text_input("Найти счёт или операцию", key="risk_query", placeholder="Например, ACC0127").strip()
    _keep(analysis, RISKS, "risk_kind", "risk_query")

    name_column = "Счёт" if by_account else "Операция"
    frame = tables.account_table(analysis) if by_account else tables.transaction_table(analysis)
    if chosen:
        frame = frame[frame["Уровень"].isin([tables.LEVEL_MARK[x] for x in chosen])]
    names = ["Счёт"] if by_account else ["Операция", "Отправитель", "Получатель"]
    if query:
        frame = frame[frame[names].apply(lambda col: col.str.casefold().str.contains(query.casefold(), regex=False)).any(axis=1)]
    frame = frame.reset_index(drop=True)
    found, whole = st.columns([3, 1], vertical_alignment="center")
    found.caption(f"Найдено: {len(frame)}. Сначала самые рискованные. Отметьте строку слева, чтобы открыть карточку.")
    if query:
        whole.button("Показать весь список", key="risk_all", width="stretch", on_click=_show_whole_list, args=(kind,))
    if frame.empty:
        st.info("Ничего не найдено. Измените уровень или запрос.")
        return
    exact = next((n for n in frame[name_column] if n.casefold() == query.casefold()), "")
    name = _pick_row(
        analysis, frame, name_column, RISK_ITEM[kind], f"{kind}_{'-'.join(sorted(chosen))}_{query}", prefer=exact,
        column_order=ACCOUNT_ORDER if by_account else TRANSACTION_ORDER,
    )
    st.divider()
    if by_account:
        _account_card(analysis, name)
    else:
        _transaction_card(analysis, name)


def _level_filter(place, counts: Counter) -> list[str]:
    """The filter shows how many of each level there are, so the numbers need no block of their own.

    The browser remembers a choice by its label. When the numbers change, the old
    labels are gone and the choice would be lost, so other numbers mean another
    control. What is chosen is kept apart from it, in "risk_levels".
    """
    state, levels = st.session_state, [HIGH, MEDIUM, LOW]
    key = "levels_" + "_".join(str(counts[x]) for x in levels)
    state[key] = state["risk_levels"]

    def changed() -> None:
        state["risk_levels"] = state[key]

    with place.container(key="level_filter"):
        return st.pills(
            "Уровень риска", levels, key=key, selection_mode="multi", on_change=changed,
            format_func=lambda x: f"{LEVEL_ICON[x]} {x}: {counts[x]}",
            help="Высокий 70–100, средний 40–69, низкий 0–39. Если ничего не выбрано, показаны все.",
        )


TRANSACTION_ORDER = ["Оценка", "Уровень", "Операция", "Сумма, ₸", "Время", "Отправитель", "Получатель", "Дело", "Причины"]
ACCOUNT_ORDER = ["Оценка", "Уровень", "Счёт", "Отправлено", "Получено", "Причины"]


def _zones():
    """What it is, why it needs attention, what to do next."""
    return st.columns([1, 1.35, 1.1], gap="medium")


def _score_reasons(score, why) -> None:
    st.subheader("Почему такая оценка")
    lines = [f"- {_plain(reason)}" for reason in score.reasons]
    lines += [f"- Также учтено. {_plain(sign)}" for sign in why.more_signs]
    st.markdown("\n".join(lines))


def _score_checks(score, why) -> None:
    """What may explain the reasons, what to check and how the score adds up."""
    if why.check:
        theme.next_step(why.innocent, GUESS, why.check)
    if not why.steps and not why.not_added:
        return
    with st.expander(f"Расчёт: {why.formula}" if why.formula else "Как посчитана оценка"):
        if why.steps:
            theme.steps([(step.change, step.text) for step in why.steps], score.value)
        if why.not_added:
            st.markdown("**Найдено, но не добавлено к оценке,** чтобы не считать одно и то же дважды")
            st.markdown("\n".join(f"- {_plain(note)}" for note in why.not_added))
        if why.steps:
            st.markdown("**Учтённые признаки и связанные операции**")
            _table(tables.contribution_table(score))


def _transaction_card(analysis: Analysis, tx_id: str) -> None:
    tx, score = analysis.context.by_id[tx_id], analysis.transactions[tx_id]
    case = network.case_of(analysis, tx_id)
    what, reasons, opinion = _zones()
    with what:
        theme.score_head(tx_id, score.value, score.level)
        theme.facts({
            "Сумма": money(tx.amount), "Отправитель": tx.sender, "Получатель": tx.receiver,
            **_when_and_where(tx), "Дело": case.id if case else "не входит в дела",
        })
        with st.container(horizontal=True):
            if case:
                st.button("Открыть дело", key="tx_case", on_click=_open_case, args=(case.id, tx_id))
            st.button("Открыть в графе", key="tx_graph", on_click=_open_transfer_in_graph, args=(analysis, tx_id))
            _mark_button(analysis, "операция", tx_id)
    with reasons:
        why = explain_transaction(analysis, tx_id)
        _score_reasons(score, why)
        _score_checks(score, why)
    with opinion:
        feedback_view.panel(analysis, TRANSACTION, tx_id, score.value)


def _when_and_where(tx) -> dict[str, str]:
    age = tx.sender_age_days
    return {
        "Время": f"{tx.ts:%d.%m.%Y %H:%M:%S}", "Канал": tx.channel or "неизвестен", "Город": tx.city or "неизвестен",
        "Возраст счёта отправителя": "неизвестен" if age is None else plural(age, "день", "дня", "дней"),
    }


def _turnover(analysis: Analysis, account: str) -> dict[str, str]:
    sent, got = (side.get(account, []) for side in (analysis.context.outgoing, analysis.context.incoming))
    return {
        "Отправлено": f"{money(sum(t.amount for t in sent))}, переводов:\u00a0{len(sent)}",
        "Получено": f"{money(sum(t.amount for t in got))}, переводов:\u00a0{len(got)}",
    }


def _account_cases(analysis: Analysis, account: str) -> list:
    return [c for c in analysis.cases if account in c.roles]


def _case_buttons(cases: list) -> None:
    for case in cases:
        st.button(f"Открыть дело {_plain(case.id)}", key=f"account_{case.id}", on_click=_open,
                  args=(CASES,), kwargs={"case_id": case.id})


def _account_card(analysis: Analysis, account: str) -> None:
    score, cases = analysis.accounts[account], _account_cases(analysis, account)
    what, reasons, related = _zones()
    with what:
        theme.score_head(account, score.value, score.level)
        st.caption("Это риск счёта. За основу взята его самая рискованная операция с учётом роли счёта в ней.")
        theme.facts(_turnover(analysis, account))
        with st.container(horizontal=True):
            st.button("Открыть в графе", key="acc_graph", on_click=_open_in_graph, args=(analysis, account))
            _mark_button(analysis, "счёт", account)
    with reasons:
        why = explain_account(analysis, account)
        _score_reasons(score, why)
        _score_checks(score, why)
    with related:
        st.subheader("Где встречается счёт")
        if cases:
            theme.facts({f"Роль в {c.id}": ", ".join(ROLE_LABELS[r] for r in c.roles[account]) for c in cases})
        else:
            st.write("Счёт не входит в дела.")
        with st.container(horizontal=True):
            _case_buttons(cases)
            st.button("Операции счёта", key="account_operations", on_click=_open_account_transactions, args=(account,),
                      help="Все переводы этого счёта из файла. Мнение записывают у операции.")
        st.subheader("Отчёт")
        st.download_button(
            "Скачать отчёт (CSV)", account_report_csv(analysis, account), f"report_{account}.csv",
            "text/csv", key=f"report_{account}",
        )
        with st.expander("Краткая справка"):
            st.write(_plain(account_summary(analysis, account)))
            st.caption("Составлена автоматически по рассчитанным признакам, без ИИ. Это черновик для аналитика.")


def cases_page(analysis: Analysis) -> None:
    theme.page(CASES, (
        "Дело — это связанные находки, а не все операции с высоким риском. Находки объединяет общая операция "
        "или общий ключевой счёт, если между ними прошло не больше "
        f"{plural(analysis.config.cases['max_gap_days'], 'дня', 'дней', 'дней')}."
    ))
    if not analysis.cases:
        st.info("Связанных групп подозрительных операций не найдено.")
        return
    by_id = {c.id: c for c in analysis.cases}
    _restore(analysis, CASES)
    inside = sum(len(c.transactions) for c in analysis.cases)
    st.caption(f"Найдено дел: {len(by_id)}, в них операций: {inside}. Сначала самые рискованные. Отметьте строку слева, чтобы открыть дело.")
    case = by_id[_pick_row(analysis, tables.case_table(analysis), "Дело", "case_id", "all")]
    links = CaseLinks(analysis.cases)
    st.divider()
    _case_card(analysis, case, links)

    newest, whole, _ = feedback_view.about_case(analysis, case)
    near = len(links.direct(case.id))
    flow, steps, accounts, shared, opinions = st.tabs([
        "Движение денег", "Операции", "Счета",
        "Общие счета" + (f" ({near})" if near else ""),
        "Мнения" + (f" ({len(newest) + len(whole)})" if newest or whole else ""),
    ])
    with flow:
        _case_flow(analysis, case)
    with steps:
        st.subheader("Хронология")
        steps_table = tables.timeline_table(analysis, case, {e.subject_id: feedback_view.LABELS[e.status] for e in newest})
        _table(steps_table if newest else steps_table.drop(columns="Мнение"))
        chosen = _to_risks(analysis, list(case.transactions), "Операция дела", f"case_tx_{case.id}", "case_to_risks",
                           {e.subject_id for e in newest})
        st.caption(_plain(f"Почему {chosen} в этом деле: {'; '.join(case.membership[chosen])}."))
    with accounts:
        st.subheader("Счета в деле")
        st.caption("Оценка здесь — риск самого счёта. Она может быть ниже оценки дела, например у плательщика, который мог пострадать.")
        _table(tables.case_account_table(analysis, case))
    with shared:
        _shared_accounts(analysis, case, links)
    with opinions:
        st.subheader("Мнения аналитика")
        feedback_view.case_reviews(analysis, case)
    _keep(analysis, CASES, f"step_{case.id}", f"case_tx_{case.id}")

    alone = _outside_cases(analysis)
    if alone:
        st.divider()
        with st.expander(f"Высокий риск вне дел: {len(alone)}"):
            st.caption("Эти операции выделяются сами по себе, связи с другими не найдено.")
            frame = tables.transaction_table(analysis)
            _table(frame[frame["Операция"].isin([t.id for t in alone])].drop(columns="Дело"))
            _to_risks(analysis, alone, "Операция вне дел", "alone_tx", "alone_to_risks", set(),
                      title="Открыть операцию в «Рисках»")


def _to_risks(analysis: Analysis, txs: list, label: str, key: str, button: str, reviewed: set,
              title: str = "Открыть в «Рисках»") -> str:
    """Choose a transaction and open its card, where the calculation and the form are."""
    by_id = {t.id: t for t in txs}
    choose, go = st.columns([2, 1], vertical_alignment="bottom")
    chosen = choose.selectbox(
        label, list(by_id), key=key,
        format_func=lambda i: f"{i} · {money(by_id[i].amount)} · оценка {analysis.transactions[i].value}"
        + (" · есть мнение" if i in reviewed else ""),
    )
    go.button(title, key=button, on_click=_open_in_risks, args=(analysis, OPERATIONS, chosen),
              help="Там расчёт оценки и форма для мнения аналитика.")
    return chosen


def _case_card(analysis: Analysis, case, links: CaseLinks) -> None:
    what, found, check = _zones()
    with what:
        theme.score_head(case.id, case.score, case.level)
        st.caption("Оценка дела — наибольшая среди его операций, а не средняя.")
        theme.facts({
            "Операций": str(len(case.transactions)), "Счетов": str(len(case.roles)),
            "Оборот по шагам": money(case.turnover), "Начало": f"{case.start:%d.%m.%Y %H:%M}", "Конец": f"{case.end:%d.%m.%Y %H:%M}",
        })
        with st.container(horizontal=True):
            st.button("Открыть в графе", key="case_graph", type="primary", on_click=_open_case_in_graph, args=(analysis, case),
                      help="Вся сеть вокруг дела. Переводы дела будут выделены.")
            _mark_button(analysis, "дело", case.id)
    with found:
        st.subheader("Что обнаружено")
        for finding in case.findings:
            st.markdown(f"**{REGISTRY[finding.rule_id].title}.** {_plain(finding.summary)}")
        st.subheader("Почему это одно дело")
        st.write(_plain("; ".join(case.joins)) + "." if case.joins else "Все операции — шаги одной найденной схемы.")
        near = len(links.direct(case.id))
        if near:
            st.caption(f"Есть общие счета ещё с {plural(near, 'делом', 'делами', 'делами')}. Они на отдельной вкладке ниже.")
    with check:
        _case_checks(analysis, case)


def _case_flow(analysis: Analysis, case) -> None:
    total = len(case.transactions)
    key = f"step_{case.id}"
    st.session_state.setdefault(key, total)
    step = st.slider("Проследить движение денег: показать шагов", 1, total, key=key)
    visible = {t.id for t in case.transactions[:step]}
    last = case.transactions[step - 1]
    st.markdown(_plain(f"Шаг {step} из {total}: {last.ts:%d.%m %H:%M}, {last.sender} → {last.receiver}, {money(last.amount)}"))
    positions = graph_view.case_positions(case)
    widest = max(Counter(round(x) for x, _ in positions.values()).values())
    st.plotly_chart(
        graph_view.network_figure(
            analysis, list(case.transactions), positions, visible=visible, roles=case.roles,
            label_amounts=True, height=min(760, 230 + 56 * widest),
        ),
        width="stretch", config=CHART, theme=None, key=f"case_chart_{case.id}",
    )
    st.caption(f"Здесь только переводы дела. {NODE_NOTE}")


def _case_checks(analysis: Analysis, case) -> None:
    st.subheader("Что проверить дальше")
    guesses, checks = {}, []
    for finding in case.findings:
        title = REGISTRY[finding.rule_id].title
        guesses[title], check = advice(analysis.context, finding)
        checks.append(f"- **{title}.** {_plain(check)}" if len(case.findings) > 1 else _plain(check))
    st.markdown("\n".join(checks))
    st.subheader("Возможное обычное объяснение")
    st.markdown(_plain(" ".join(guesses.values())))
    st.caption(GUESS)


LINK_NOTE = (
    "Общий счёт не доказывает, что люди действовали вместе, что у счетов один владелец или что было нарушение. "
    "Такие совпадения бывают случайными. На оценки и состав дел они не влияют."
)
MAX_LINKS = 10  # shown one by one; the table lists every one


def _strength(weak: bool) -> str:
    return "слабая" if weak else "более заметная"


def _side_text(side: Side) -> str:
    """What the account did in one case, in facts from the file."""
    parts = [
        f"{word} {transfers(len(txs))} на {money(sum(t.amount for t in txs))}"
        for word, txs in (("отправил", side.sent), ("получил", side.received)) if txs
    ]
    days = sorted({t.ts.date() for t in side.sent + side.received})
    when = f"{days[0]:%d.%m}" if len(days) == 1 else f"{days[0]:%d.%m} – {days[-1]:%d.%m}"
    roles = ", ".join(ROLE_LABELS[r] for r in side.roles)
    return f"{', '.join(parts)}, {when}" + (f". Роль: {roles}" if roles else "")


def _path_text(link) -> str:
    """The path in words. Arrows would look like money moving."""
    names = [f"через {', '.join(a.account for a in step.accounts)}" for step in link.steps]
    return ", затем ".join([f"{name} к {step.case_id}" for name, step in zip(names, link.steps[:-1])] + names[-1:])


def _shared_accounts(analysis: Analysis, case, links: CaseLinks) -> None:
    """Navigation between cases. It reads finished cases and changes nothing."""
    st.subheader("Общие счета между делами")
    direct, indirect = links.direct(case.id), links.indirect(case.id)
    if direct:
        st.info(LINK_NOTE)
        for link in direct[:MAX_LINKS]:
            _direct_link(analysis, case, link)
        if len(direct) > MAX_LINKS:
            st.caption(f"Показано {MAX_LINKS} связанных дел из {len(direct)}. Остальные есть в таблице ниже.")
    else:
        st.write("Ни один счёт этого дела не встречается в других делах.")
    if indirect:
        st.markdown("**Косвенные связи**")
        st.caption("Общих счетов с этими делами нет. К ним ведёт только путь через другие дела, "
                   "поэтому такая связь ещё менее надёжна, чем прямая. Показан один из кратчайших путей.")
        st.markdown("\n".join(
            f"- **{_plain(link.case_id)}:** {_plain(_path_text(link))}"
            + (". На пути есть слабая связь." if link.weak else ".")
            for link in indirect[:MAX_LINKS]
        ))
        if len(indirect) > MAX_LINKS:
            st.caption(f"Показано {MAX_LINKS} косвенных связей из {len(indirect)}.")
    pairs = links.pairs()
    if pairs:
        with st.expander(f"Все общие счета в файле: {len(links.shared)}"):
            if not direct:
                st.info(LINK_NOTE)
            _table(tables.shared_account_table(pairs, _strength))
            st.markdown("\n".join(
                f"- Группа связанных дел: {_plain(', '.join(group))}" for group in links.groups()
            ))


def _direct_link(analysis: Analysis, case, link: DirectLink) -> None:
    other = next(c for c in analysis.cases if c.id == link.case_id)
    with st.container(border=True):
        st.markdown(f"**{_plain(other.id)}**, {_plain(other.title)}: {_strength(link.weak)} связь")
        for shared in link.accounts:
            if shared.weak:
                why = "Слабая связь: в каждом из двух дел счёт только отправлял или только получал деньги."
            elif shared.here.passes_money or shared.there.passes_money:
                why = "Связь заметнее: хотя бы в одном деле счёт и получал, и отправлял деньги."
            else:
                why = "Связь заметнее: счёт был одним из главных в обоих делах."
            st.markdown(
                f"**{_plain(shared.account)}**\n"
                f"- В этом деле: {_plain(_side_text(shared.here))}\n"
                f"- В {_plain(other.id)}: {_plain(_side_text(shared.there))}\n"
                f"- {why}"
            )
        with st.container(horizontal=True):
            st.button(f"Открыть дело {_plain(other.id)}", key=f"linkcase_{other.id}",
                      on_click=_open, args=(CASES,), kwargs={"case_id": other.id})
            for shared in link.accounts:
                st.button(f"Открыть {_plain(shared.account)} в графе", key=f"linkacc_{other.id}_{shared.account}",
                          on_click=_open_in_graph, args=(analysis, shared.account, (ACCOUNT, shared.account)))


GRAPH_STATE = ("graph_account", "graph_steps", "graph_ordinary", "graph_pick", "graph_tx")


def _select(pick: tuple | None) -> None:
    """Select on the graph. A new chart key makes the chart forget its own selection."""
    st.session_state["graph_pick"] = pick
    st.session_state["graph_draw"] = st.session_state.get("graph_draw", 0) + 1


def _chart_clicked(key: str, allowed: list[tuple]) -> None:
    pick = network.clicked(st.session_state[key].selection.points, allowed)
    if pick:
        _select(pick)


def _center_on(account: str) -> None:
    st.session_state["graph_account"] = account


def graph_page(analysis: Analysis) -> None:
    state, scores = st.session_state, analysis.accounts
    theme.page(GRAPH, "Кто кому переводил деньги вокруг выбранного счёта. Нажмите на счёт или стрелку, чтобы выделить их дело.")
    # Streamlit forgets the controls of a closed page, so coming back from a case
    # would lose the place in the network.
    for key, value in state.get("graph_saved", {}).items():
        if key not in state:
            state[key] = value
    ranked = sorted(scores, key=lambda a: (-scores[a].value, a))
    if state.get("graph_account") not in scores:
        state["graph_account"] = ranked[0]

    left, middle, right = st.columns([2, 2, 1.6], gap="medium", vertical_alignment="bottom")
    anchor = left.selectbox(
        "Начальный счёт", ranked, key="graph_account",
        format_func=lambda a: f"{a} · {scores[a].value} · {scores[a].level}",
    )
    ordinary = right.toggle("Показать и обычные переводы", key="graph_ordinary")
    scope = (analysis.dataset.fingerprint, anchor)
    if state.get("graph_scope") != scope:  # another account or file: start afresh
        state["graph_scope"], state["graph_pick"] = scope, None

    net = network.build_network(analysis, anchor, ordinary)
    if not net.steps:
        st.info("У этого счёта нет переводов другим счетам, поэтому рисовать нечего.")
        _graph_account(analysis, anchor)
        return
    state["graph_steps"] = min(max(state.get("graph_steps") or 2, 1), net.steps)
    if net.steps > 1:
        step = middle.slider("Шагов от начального счёта", 1, net.steps, key="graph_steps",
                             help="Шаг 1: переводы самого счёта. Каждый следующий шаг добавляет переводы счетов, найденных на предыдущем.")
    else:
        step = 1
        middle.caption("Вся сеть этого счёта видна за один шаг.")
    view = net.at(step, scores)

    options = network.choices(view, scores)
    if state.get("graph_pick") not in options:
        state["graph_pick"] = None
    choose, reset = st.columns([4, 1.6], vertical_alignment="bottom")
    pick = choose.selectbox(
        "Выбрать счёт или перевод", options, key="graph_pick", index=None,
        placeholder="Ничего не выбрано, показан весь граф",
        format_func=lambda p: _pick_name(p, view), on_change=lambda: _select(state["graph_pick"]),
    )
    reset.button("Сбросить выбор", key="graph_reset", width="stretch", disabled=pick is None,
                 on_click=_select, args=(None,))

    chart, details = st.columns([1.9, 1], gap="large")
    tx_id = None
    with details:  # first, because the chosen transfer decides what is highlighted
        if pick and pick[0] == PAIR:
            tx_id = _arrow_details(analysis, network.pairs(view.transactions)[pick[1:]])
        else:
            _graph_account(analysis, pick[1] if pick else anchor)
    with chart:
        st.markdown(f"Показано: {accounts_text(len(view.levels))}, {transfers(len(view.transactions))}.")
        st.caption(" ".join(_limits(analysis, net, view, step)))
        visible, cases = network.highlight(analysis, view, pick, tx_id) if pick else (None, [])
        if cases:
            parts = [f"{c.id}, {len(visible & set(c.membership))} из {len(c.transactions)}" for c in cases]
            st.markdown(_plain(f"Выделены переводы дела на графе: {'; '.join(parts)}."))
        elif pick:
            st.markdown("Выбранное не входит в дела, поэтому выделены только его собственные переводы.")
        else:  # always one line here, so the chart does not jump after a click
            st.markdown("Ничего не выбрано. Открыта карточка начального счёта.")
        layout = network.flow_layout(net, net.at(net.steps, scores))
        positions = {a: layout[a] for a in view.levels}
        ys = [y for _, y in positions.values()]
        key = f"account_chart_{state.get('graph_draw', 0)}"
        st.plotly_chart(
            graph_view.network_figure(
                analysis, list(view.transactions), positions, focus=anchor, visible=visible, pick=pick, clickable=True,
                label_amounts=len(view.transactions if visible is None else visible) <= 12,
                height=int(max(300, 40 + 56 * (max(ys) - min(ys) + 2))),
            ),
            width="stretch", config=CHART, theme=None, key=key, selection_mode="points",
            on_select=lambda: _chart_clicked(key, options),
        )
        st.caption(f"Стрелка идёт от отправителя к получателю. {NODE_NOTE} "
                   "Белая рамка — начальный счёт, белое кольцо — выбранный.")

    account = pick[1] if pick and pick[0] == ACCOUNT else anchor
    st.subheader("Связанные счета")
    st.caption(_plain(f"Все, с кем {account} обменивался деньгами в файле, даже если на графе они скрыты."))
    _table(tables.partner_table(analysis, network.partners(analysis, account)), height=LIST_HEIGHT)
    state["graph_saved"] = {key: state[key] for key in GRAPH_STATE if key in state}


def _pick_name(pick: tuple, view: network.View) -> str:
    if pick[0] == ACCOUNT:
        return f"Счёт {pick[1]}"
    count = len(network.pairs(view.transactions).get(pick[1:], ()))
    return f"Перевод {pick[1]} → {pick[2]}" + (f" ({transfers(count)})" if count > 1 else "")


def _limits(analysis: Analysis, net: network.Network, view: network.View, step: int) -> list[str]:
    """What the graph leaves out, so that it never looks complete when it is not."""
    notes = []
    if view.more_transactions:
        rest = transfers(view.more_transactions)
        if view.more_accounts:
            rest = f"{accounts_text(view.more_accounts)} и {rest}"
        if step < net.steps:
            notes.append(f"Показана не вся сеть. Дальше ещё {rest}. Увеличьте число шагов.")
        else:
            notes.append(f"Показана не вся сеть. За пределом в {net.limit} шаг{'а' if net.limit < 5 else 'ов'} ещё {rest}. "
                         "Чтобы пойти дальше, сделайте начальным крайний счёт.")
    elif not view.crowded_out:
        notes.append("Это вся связанная сеть" + (" переводов со средним и высоким риском." if net.only_risky else "."))
    if view.crowded_out:
        notes.append(f"Чтобы граф читался, скрыто {accounts_text(view.crowded_out)} с их переводами. "
                     "Показаны ближайшие, затем самые рискованные.")
    if net.only_risky:
        hidden = sum(
            1 for t in analysis.context.txs
            if analysis.transactions[t.id].level == LOW and (t.sender in view.levels or t.receiver in view.levels)
        )
        if hidden:
            notes.append(f"Обычные переводы этих счетов скрыты: {hidden}.")
    elif not st.session_state.get("graph_ordinary"):
        notes.append("У счёта нет переводов со средним и высоким риском, поэтому показаны обычные.")
    return notes


def _arrow_details(analysis: Analysis, txs: list) -> str:
    """The transfers behind one arrow. Returns the one being inspected."""
    by_id = {t.id: t for t in txs}
    if len(txs) == 1:
        tx_id = txs[0].id
    else:
        if st.session_state.get("graph_tx") not in by_id:
            st.session_state["graph_tx"] = max(txs, key=lambda t: analysis.transactions[t.id].value).id
        tx_id = st.selectbox(
            f"В этой стрелке {transfers(len(txs))}, всего {money(sum(t.amount for t in txs))}. Какой показать?",
            list(by_id), key="graph_tx",
            format_func=lambda i: f"{by_id[i].ts:%d.%m %H:%M} · {money(by_id[i].amount)} · "
            f"оценка {analysis.transactions[i].value} · {i}",
        )
    _graph_transfer(analysis, tx_id)
    return tx_id


def _graph_transfer(analysis: Analysis, tx_id: str) -> None:
    """A short card. The calculation, the checks and the form are on the risk page."""
    tx, score = analysis.context.by_id[tx_id], analysis.transactions[tx_id]
    case = network.case_of(analysis, tx_id)
    theme.score_head(tx_id, score.value, score.level)
    theme.transfer(tx.sender, tx.receiver, money(tx.amount))
    theme.facts({**_when_and_where(tx), "Дело": case.id if case else "не входит в дела"})
    with st.container(horizontal=True):
        st.button("Открыть в «Рисках»", key="graph_tx_to_risks", type="primary", on_click=_open_in_risks,
                  args=(analysis, OPERATIONS, tx_id), help="Там расчёт оценки и форма для мнения аналитика.")
        if case:
            st.button("Открыть дело", key="graph_tx_case", on_click=_open_case, args=(case.id, tx_id))
        for title, account in (("Счёт отправителя", tx.sender), ("Счёт получателя", tx.receiver)):
            st.button(title, key=f"graph_to_{account}", on_click=_select, args=((ACCOUNT, account),))
    _why_connected([f"**{_plain(case.id)}.** {_plain(reason)}" for reason in case.membership[tx_id]] if case else [], score)
    feedback_view.written(analysis, tx_id)


def _graph_account(analysis: Analysis, account: str) -> None:
    score, cases = analysis.accounts[account], _account_cases(analysis, account)
    theme.score_head(account, score.value, score.level)
    theme.facts({
        **_turnover(analysis, account), "Связанных счетов": str(len(network.partners(analysis, account))),
        **{f"Роль в {c.id}": ", ".join(ROLE_LABELS[r] for r in c.roles[account]) for c in cases},
    })
    with st.container(horizontal=True):
        st.button("Открыть в «Рисках»", key="graph_account_to_risks", type="primary", on_click=_open_in_risks,
                  args=(analysis, ACCOUNTS, account), help="Там расчёт оценки, операции и отчёт по счёту.")
        _case_buttons(cases)
        if account != st.session_state["graph_account"]:
            st.button("Сделать начальным", key="graph_center", on_click=_center_on, args=(account,))
    _why_connected([
        f"**{REGISTRY[f.rule_id].title}, {_plain(c.id)}.** {_plain(f.summary)}"
        for c in cases for f in c.findings if account in f.roles
    ], score)


def _why_connected(links: list[str], score) -> None:
    if links:
        st.subheader("Почему это связано")
        st.markdown("\n".join(f"- {line}" for line in links))
    else:
        st.subheader("Главная причина оценки")
        st.write(_plain(score.reasons[0]))


def about_page(analysis: Analysis) -> None:
    rules = [r for r in REGISTRY.values() if analysis.config.rules[r.id].enabled]
    gap = plural(analysis.config.cases["max_gap_days"], "дня", "дней", "дней")
    theme.page(ABOUT, "Как из файла получаются оценки и дела, и что система не может знать.")
    st.warning(DISCLAIMER)
    steps, limits = st.columns([1.2, 1], gap="large")
    with steps:
        st.subheader("От файла до решения")
        theme.path([
            ("Чтение файла.", "Строки с ошибками не участвуют в анализе, их список показан в обзоре."),
            ("Поиск признаков.", f"Каждую операцию проверяют {plural(sum(r.kind != CONTEXT for r in rules), 'правило', 'правила', 'правил')} из таблицы ниже."),
            ("Оценка операций.", "Баллы за признаки складываются в число от 0 до 100: 70 и больше — высокий риск, от 40 — средний."),
            ("Оценка счетов.", "Отдельный показатель: самая рискованная операция счёта с учётом его роли в ней."),
            ("Дела.", "Связанные находки собираются вместе. Оценка дела — наибольшая среди его операций."),
            ("Решение человека.", "Система показывает, что проверить. Вывод делает аналитик."),
        ])
    with limits:
        st.subheader("Где система может ошибаться")
        st.markdown(
            "- Покупка машины, квартиры или оплата учёбы выглядит как необычно крупный перевод.\n"
            "- Семья или друзья могут быстро передавать деньги дальше, и это похоже на цепочку.\n"
            "- Сбор на общий подарок похож на сборный счёт, если деньги сразу отправили дальше.\n"
            "- Город может быть указан неточно, например из-за VPN.\n"
            "- Схему, для которой нет правила, система не заметит.\n"
            "- Без разметки точность измерить нельзя. Пороги подобраны на одном файле."
        )

    st.subheader("Подробнее")
    with st.expander("Как складывается оценка"):
        st.markdown(
            "**Основа.** Берётся самый сильный найденный признак, к нему добавляются "
            "баллы за дополнительные. Слабые признаки сами по себе не дают высокий риск. "
            "Размер суммы сам по себе даёт не больше среднего риска. "
            "Город, канал и возраст счёта никогда не бывают единственной причиной высокой оценки: "
            "при «невозможном перемещении» важна скорость, а не сам город.\n\n"
            f"**Предел для дополнительных признаков.** Пример: {_plain(cap_example(analysis.config))}.\n\n"
            "**Пересечения.** Если два признака говорят об одном и том же, баллы даёт только более сильный. "
            "Например, быстрый транзит не добавляется к цепочке посредников. "
            "Такие признаки перечислены в расчёте каждой оценки.\n\n"
            "**Обычное объяснение и проверка.** Рядом с оценкой показано, что могло быть обычной причиной и что стоит узнать. "
            "Это подсказки для человека: на баллы они не влияют и ничего не доказывают."
        )
    with st.expander("Как формируются дела"):
        linking = ", ".join(f"«{r.title}»" for r in rules if r.links_cases)
        st.markdown(
            f"**Из чего состоит дело.** Дела строятся из находок правил {_plain(linking)}. "
            "Остальные признаки меняют оценку, но дел не создают. "
            "Поэтому операция с высоким риском может не входить ни в одно дело.\n\n"
            "**Когда находки объединяются.** Если у них есть общая операция или общий ключевой счёт, а перерыв между ними "
            f"не больше {gap}. Плательщик на сборный счёт и разовый получатель из ночной серии ключевыми не считаются.\n\n"
            "**Общие счета между делами.** На странице дела видно, какие его счета встречаются в других делах. "
            "Это помощь в навигации, а не признак риска: оценки и состав дел от неё не меняются. "
            "Связь слабая, если в обоих делах счёт только отправлял или только получал деньги и не был главным в обоих. "
            "Косвенная связь проходит через промежуточные дела. "
            "В демо-файле пять общих счетов, а при случайной расстановке счетов по делам их в среднем около девяти. "
            "Поэтому общий счёт сам по себе ни о чём не говорит."
        )
    with st.expander("Мнения аналитика и роль человека"):
        st.markdown(
            "**Решает человек.** Система не блокирует счета и не выносит обвинений: она объясняет, что необычно и что стоит узнать.\n\n"
            "**Мнения.** Мнение об операции и комментарий человек записывает в разделе «Риски». "
            "В деле видны мнения о его операциях. "
            "Мнения не меняют оценки, правила и results.csv, и программа на них не обучается. "
            f"{feedback_view.STORAGE} {feedback_view.MAY_BE_LOST} {feedback_view.SHARED}\n\n"
            "**Отметка «для проверки»** — это другое: она временная и пропадает после обновления страницы."
        )

    st.subheader("Правила")
    kinds = {PATTERN: "основной", CONTEXT: "пояснение"}
    _table(
        pd.DataFrame(
            [
                {
                    "Признак": r.title, "Баллы": analysis.config.rules[r.id].points,
                    "Тип": kinds.get(r.kind, "дополнительный"), "Создаёт дела": "да" if r.links_cases else "",
                    "Свой": "да" if r.original else "", "Что проверяет": r.description,
                }
                for r in rules
            ]
        )
    )
    st.subheader("Версия расчёта")
    st.write("Один и тот же файл с теми же настройками всегда даёт одинаковый результат.")
    st.download_button("Скачать полный расчёт (JSON)", audit_json(analysis), "audit.json", "application/json", key="audit",
                       help="Все оценки по шагам, дела, версия правил и контрольные суммы.")
    with st.expander("Версии и контрольные суммы"):
        st.json(analysis.versions)


def _plain(text: str) -> str:
    """Show text from the file literally, without Markdown formatting."""
    for symbol in "\\`*_[]<>$~#|":
        text = text.replace(symbol, "\\" + symbol)
    return text
