import pytest

from trace_lite.config import load_columns
from trace_lite.ingest import IngestError, load_csv

HEADER = "transaction_id,timestamp,sender_account,receiver_account,amount,channel,city,sender_account_age_days"
ROW = "T1,2031-01-02 10:00:00,A1,B1,5000,card,Астана,100"


def load(text, encoding="utf-8", **overrides):
    return load_csv(text.encode(encoding), {**load_columns(), **overrides})


def test_valid_file():
    data = load(f"{HEADER}\n{ROW}\n")
    tx = data.transactions[0]
    assert (tx.id, tx.sender, tx.receiver, tx.amount, tx.sender_age_days) == ("T1", "A1", "B1", 5000, 100)
    assert data.accounts == {"A1", "B1"} and data.total_amount == 5000
    assert not data.issues and not data.warnings


@pytest.mark.parametrize("encoding", ["utf-8", "utf-8-sig", "cp1251"])
@pytest.mark.parametrize("delimiter", [",", ";", "\t"])
def test_encodings_and_delimiters(encoding, delimiter):
    data = load(f"{HEADER}\n{ROW}\n".replace(",", delimiter), encoding)
    assert data.transactions[0].city == "Астана"


def test_other_column_names_and_order():
    data = load("Сумма,sender,receiver,id,datetime\n1 500,A,B,T9,02.01.2031 10:30\n")
    tx = data.transactions[0]
    assert (tx.id, tx.amount, tx.ts.hour, tx.city) == ("T9", 1500, 10, None)
    assert "city" in data.warnings[0]


@pytest.mark.parametrize("text, part", [
    ("", "пустой"),
    (HEADER + "\n", "ни одной транзакции"),
    ("a,b,c\n1,2,3\n", "обязательных колонок"),
    (HEADER.replace("amount", "price") + "\n" + ROW, "amount"),
    (HEADER.replace("channel", "amount") + "\n" + ROW, "несколько раз"),
])
def test_unusable_files_explain_the_problem(text, part):
    with pytest.raises(IngestError, match=part):
        load(text)


def test_binary_file_is_rejected():
    with pytest.raises(IngestError):
        load_csv(b"PK\x03\x04\x00\x00binary", load_columns())


def test_row_limit():
    with pytest.raises(IngestError, match="Слишком большой"):
        load(f"{HEADER}\n{ROW}\n{ROW}\n", max_rows=1)


@pytest.mark.parametrize("bad", [
    ROW.replace("5000", "-5"), ROW.replace("5000", "0"), ROW.replace("5000", "nan"),
    ROW.replace("5000", "inf"), ROW.replace("5000", ""), ROW.replace("5000", "много"),
    ROW.replace("2031-01-02 10:00:00", "вчера"), ROW.replace("2031-01-02", "2031-02-30"),
    ROW.replace("A1", ""), ROW.replace("A1", "<b>A</b>"), ROW.replace("A1", "=1+1"),
    ROW.replace(",100", ",-3"), ROW.replace(",100", ""), "T1,only,three",
])
def test_bad_row_is_reported_and_good_rows_survive(bad):
    data = load(f"{HEADER}\n{bad}\n{ROW.replace('T1', 'T2')}\n")
    assert [t.id for t in data.transactions] == ["T2"]
    assert data.issues[0].line == 2 and data.issues[0].message


def test_ambiguous_thousands_separator_is_not_guessed():
    data = load(f"{HEADER}\n".replace(",", ";") + ROW.replace(",", ";").replace("5000", "5,000")
                + "\n" + ROW.replace(",", ";").replace("T1", "T2") + "\n")
    assert [i.transaction_id for i in data.issues] == ["T1"]


def test_duplicate_ids_are_reported():
    data = load(f"{HEADER}\n{ROW}\n{ROW}\n")
    assert len(data.transactions) == 1 and "повторяющийся" in data.issues[0].message
