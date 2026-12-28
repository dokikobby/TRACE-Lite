"""Explanations must match the calculation, stay cautious and change nothing."""

from pathlib import Path

import pytest
from helpers import Builder
from test_app import go, start
from test_rules import NIGHT, chain
from test_scoring import everything

from trace_lite.config import load_columns, load_config
from trace_lite.explain import _ADVICE, advice, cap_example, explain_account, explain_transaction
from trace_lite.ingest import load_csv
from trace_lite.pipeline import analyze
from trace_lite.report import audit_json, results_csv
from trace_lite.rules import CONTEXT, PATTERN, REGISTRY
from ui import pages, tables, theme

DEMO = Path(__file__).resolve().parent.parent / "transactions.csv"


@pytest.fixture(scope="module")
def demo():
    return analyze(load_csv(DEMO.read_bytes(), load_columns(), DEMO.name), load_config())


def both(analysis):
    for tx_id, score in analysis.transactions.items():
        yield score, explain_transaction(analysis, tx_id)
    for account, score in analysis.accounts.items():
        yield score, explain_account(analysis, account)


@pytest.mark.parametrize("source", ["demo", "synthetic"])
def test_steps_add_up_to_every_score(demo, source):
    for score, why in both(demo if source == "demo" else everything().run()):
        assert bool(why.steps) == bool(score.value)
        total = 0
        for step in why.steps:
            total += step.change
            assert step.total == total
        assert total == score.value


def test_strong_pattern_with_capped_weak_signs(demo):
    """The case explained to the jury: 80 and 60 weak points give 95, not 140."""
    why = explain_transaction(demo, "T000622")
    assert why.formula == "80 + 15 = 95"
    weak = why.steps[1].text
    assert "45" in weak and "10" in weak and " 5" in weak
    assert "вместе 60" in weak and "не больше 15" in weak
    assert "80 + 15 = 95" in cap_example(demo.config)


def test_cap_example_follows_the_settings():
    config = Builder().background().run(limits={"support_with_pattern_max": 7}).config
    assert "не больше 7" in cap_example(config) and "80 + 7 = 87" in cap_example(config)


def test_weak_signs_alone_and_the_amount_limit_are_explained():
    b = Builder().background()
    b.add("A", "NEW", 450000, NIGHT, age=2)
    weak = b.add("NEW", "SHOP1", 440000, NIGHT + 10, age=2)
    car = b.add("PERSON1", "DEALER", 5000000, 0, age=5)
    result = b.run()
    only, = explain_transaction(result, weak).steps
    assert only.total == 60 and "Без основного признака" in only.text and "не больше 60" in only.text
    why = explain_transaction(result, car)
    assert why.formula == "60 + 10 − 1 = 69" and "без подозрительного движения денег" in why.steps[-1].text


def test_every_counted_sign_is_shown(demo):
    longer = 0
    for tx_id, score in demo.transactions.items():
        why = explain_transaction(demo, tx_id)
        counted = [c for c in score.contributions if c.rule_id != "limit"]
        assert len(score.reasons) <= 3
        assert len(why.more_signs) == max(0, len(counted) - 3)
        longer += bool(why.more_signs)
    assert longer == 12
    assert any("Недавно открытый получатель" in s for s in explain_transaction(demo, "T000435").more_signs)


def test_every_uncounted_sign_is_explained_and_never_a_counted_one(demo):
    for tx_id, score in demo.transactions.items():
        counted = {c.rule_id for c in score.contributions}
        found = {f.rule_id for f in demo.findings if tx_id in f.tx_reasons and REGISTRY[f.rule_id].kind != CONTEXT}
        notes = explain_transaction(demo, tx_id).not_added
        assert [n.split("»")[0][1:] for n in notes] == [r.title for r in REGISTRY.values() if r.id in found - counted]


def test_overlaps_name_the_stronger_sign(demo):
    notes = explain_transaction(demo, "T000622").not_added
    assert notes == ("«Быстрый транзит»: о том же уже говорит «Цепочка посредников»",)
    assert "массовую выплату" in explain_transaction(demo, "T000097").not_added[0]


def test_advice_is_given_from_medium_risk_and_only_then(demo):
    for score, why in both(demo):
        assert bool(why.innocent) == bool(why.check) == (score.value >= 40)


def test_every_scoring_pattern_has_advice():
    assert {r.id for r in REGISTRY.values() if r.kind == PATTERN} | {"transit", "unusual_amount"} == set(_ADVICE)


CAUTIOUS = ("мог", "может", "возможно")
VERDICTS = ("мошен", "преступ", "виновен", "виновн", "дроп", "доказ", "заблок", "украл", "очевидно")


def test_advice_is_cautious_and_names_real_accounts(demo):
    for finding in demo.findings:
        innocent, check = advice(demo.context, finding)
        if finding.rule_id not in _ADVICE:
            assert not innocent and not check
            continue
        assert any(word in innocent.casefold() for word in CAUTIOUS), innocent
        assert not any(word in (innocent + check).casefold() for word in VERDICTS)
        assert "ACC" in check and check.endswith(".")


def test_check_tells_what_the_file_shows():
    b = Builder().background()
    chain(b)
    finding = next(f for f in b.run().findings if f.rule_id == "chain")
    assert "дальнейших переводов с него в файле нет" in advice(b.run().context, finding)[1]
    b.add("D", "SHOP1", 5000, 500)
    result = b.run()
    finding = next(f for f in result.findings if f.rule_id == "chain")
    assert "после этого D отправил 1 перевод" in advice(result.context, finding)[1]


def test_a_payer_is_treated_as_a_possible_victim(demo):
    why = explain_account(demo, "ACC0032")
    assert "пострадавшим" in why.innocent and "55%" in why.steps[0].text


def test_explaining_changes_no_result(demo):
    before = results_csv(demo), audit_json(demo)
    for _ in both(demo):
        pass
    for finding in demo.findings:
        advice(demo.context, finding)
    assert (results_csv(demo), audit_json(demo)) == before


def test_tables_mention_hidden_signs_and_show_no_negative_points(demo):
    frame = tables.transaction_table(demo).set_index("Операция")
    assert frame.loc["T000435", "Причины"].endswith("и ещё 1 признак")
    assert "и ещё" not in frame.loc["T000277", "Причины"]
    assert (tables.contribution_table(demo.transactions["T000622"])["Баллы"] > 0).all()


# --- on the screen ----------------------------------------------------------

def shown(app):
    return " ".join(e.value for kind in ("markdown", "caption") for e in getattr(app, kind)) + " ".join(
        str(e.proto.body) for e in app.get("html"))


def test_risks_page_shows_the_explanation():
    app = go(start(), pages.RISKS)
    app.text_input(key="risk_query").set_value("T000622").run()
    text = shown(app)
    assert not app.exception
    assert any(e.label == "Расчёт: 80 + 15 = 95" for e in app.expander)
    for part in ("Возможное обычное объяснение", "Это предположение", "Что проверить дальше", "Также учтено",
                 "Найдено, но не добавлено к оценке", "не больше 15"):
        assert part in text


def test_case_and_about_pages_show_the_explanation():
    app = go(start(), pages.CASES)
    assert "Что проверить дальше" in [h.value for h in app.subheader] and "Это предположение" in shown(app)
    assert "80 + 15 = 95" in shown(go(app, pages.ABOUT))


def test_explanation_text_is_escaped(monkeypatch):
    out = []
    monkeypatch.setattr(theme.st, "html", out.append)
    theme.next_step("<b>1</b>", "<b>2</b>", "<b>3</b>")
    theme.steps([(80, "<script>4</script>"), (-1, "x")], 79)
    text = "".join(out)
    assert "<script>" not in text and not any(f"<b>{n}</b>" in text for n in "123")
    assert "&lt;b&gt;3&lt;/b&gt;" in text and "−1" in text
