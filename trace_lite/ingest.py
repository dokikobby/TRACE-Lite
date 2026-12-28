"""Input adapters: turn an external source into a normalized Dataset.

CSV is the only adapter implemented. A new source needs a function that
returns a Dataset; no other module has to change.
"""

from __future__ import annotations

import csv
import hashlib
import io
import re
from datetime import datetime, timezone

from .model import Dataset, RowIssue, Transaction

REQUIRED = ("transaction_id", "timestamp", "sender_account", "receiver_account", "amount")
OPTIONAL = ("channel", "city", "sender_account_age_days")

# No leading symbol and no markup characters: identifiers are shown on screen
# and written to CSV files that may be opened in a spreadsheet.
_ID = re.compile(r"^\w[\w\-.:/ ]{0,63}$")
_AMOUNT = re.compile(r"^\d{1,15}([.,]\d{1,2})?$")
_AGE = re.compile(r"^\d{1,6}$")


class IngestError(ValueError):
    """The file as a whole cannot be used. The message is shown to the user."""


def load_csv(data: bytes, columns_config: dict, source_name: str = "") -> Dataset:
    if not data.strip():
        raise IngestError("Файл пустой.")
    text = _decode(data)
    rows = _parse(text)
    header = [cell.strip() for cell in rows[0]]
    index = _map_columns(header, columns_config["columns"])

    body = [(n, row) for n, row in enumerate(rows[1:], start=2) if any(c.strip() for c in row)]
    if not body:
        raise IngestError("В файле есть заголовок, но нет ни одной транзакции.")
    limit = columns_config["max_rows"]
    if len(body) > limit:
        raise IngestError(f"Слишком большой файл: {len(body)} строк при пределе {limit}.")

    accepted: list[Transaction] = []
    issues: list[RowIssue] = []
    seen: set[str] = set()
    formats = columns_config.get("timestamp_formats", [])
    for line, row in body:
        raw_id = row[index["transaction_id"]].strip() if len(row) > index["transaction_id"] else ""
        try:
            if len(row) != len(header):
                raise ValueError(f"ожидалось полей: {len(header)}, найдено: {len(row)}")
            tx = _to_transaction(row, index, formats)
            if tx.id in seen:
                raise ValueError("повторяющийся номер операции")
        except ValueError as error:
            issues.append(RowIssue(line, raw_id[:64], str(error)))
            continue
        seen.add(tx.id)
        accepted.append(tx)

    if not accepted:
        first = issues[0]
        raise IngestError(
            f"Ни одну строку не удалось прочитать. Строка {first.line}: {first.message}."
        )
    return Dataset(
        transactions=tuple(accepted),
        fingerprint=hashlib.sha256(data).hexdigest(),
        source_name=source_name,
        issues=tuple(issues),
        warnings=tuple(_warnings(index, accepted)),
    )


def _decode(data: bytes) -> str:
    if b"\x00" in data:
        raise IngestError("Это не текстовый CSV-файл. Сохраните таблицу в формате CSV.")
    for encoding in ("utf-8-sig", "cp1251"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    raise IngestError("Не удалось определить кодировку. Сохраните файл в UTF-8.")


def _parse(text: str) -> list[list[str]]:
    first_line = text.lstrip("\r\n").split("\n", 1)[0]
    delimiter = max(",;\t", key=first_line.count)
    try:
        rows = list(csv.reader(io.StringIO(text.lstrip("\r\n"), newline=""), delimiter=delimiter))
    except csv.Error as error:
        raise IngestError(f"Файл повреждён или это не CSV: {error}.") from error
    if not rows:
        raise IngestError("Файл пустой.")
    return rows


def _map_columns(header: list[str], aliases: dict[str, list[str]]) -> dict[str, int]:
    lowered = [name.casefold() for name in header]
    index: dict[str, int] = {}
    for field in REQUIRED + OPTIONAL:
        names = [name.casefold() for name in aliases.get(field, [field])]
        matches = [i for i, name in enumerate(lowered) if name in names]
        if len(matches) > 1:
            raise IngestError(f"Колонка «{field}» встречается несколько раз.")
        if matches:
            index[field] = matches[0]
    missing = [field for field in REQUIRED if field not in index]
    if missing:
        raise IngestError("Не хватает обязательных колонок: " + ", ".join(missing) + ".")
    return index


def _to_transaction(row: list[str], index: dict[str, int], formats: list[str]) -> Transaction:
    def get(field: str) -> str:
        return row[index[field]].strip() if field in index else ""

    for field in ("transaction_id", "sender_account", "receiver_account"):
        if not get(field):
            raise ValueError(f"пустое поле {field}")
        if not _ID.match(get(field)):
            raise ValueError(f"недопустимые символы в поле {field}")

    amount_text = re.sub(r"\s", "", get("amount"))
    if not _AMOUNT.match(amount_text):
        raise ValueError("сумма должна быть положительным числом")
    amount = float(amount_text.replace(",", "."))
    if amount <= 0:
        raise ValueError("сумма должна быть больше нуля")

    age_text = get("sender_account_age_days")
    if age_text and not _AGE.match(age_text):
        raise ValueError("возраст счёта должен быть целым числом от 0")

    return Transaction(
        id=get("transaction_id"),
        ts=_to_datetime(get("timestamp"), formats),
        sender=get("sender_account"),
        receiver=get("receiver_account"),
        amount=amount,
        channel=get("channel")[:64] or None,
        city=get("city")[:64] or None,
        sender_age_days=int(age_text) if age_text else None,
    )


def _to_datetime(text: str, formats: list[str]) -> datetime:
    try:
        value = datetime.fromisoformat(text)
    except ValueError:
        for fmt in formats:
            try:
                value = datetime.strptime(text, fmt)
                break
            except ValueError:
                continue
        else:
            raise ValueError("не удалось прочитать дату и время") from None
    if value.tzinfo is not None:
        value = value.astimezone(timezone.utc).replace(tzinfo=None)
    return value


def _warnings(index: dict[str, int], accepted: list[Transaction]) -> list[str]:
    notes = []
    absent = [field for field in OPTIONAL if field not in index]
    if absent:
        notes.append(
            "Нет колонок: " + ", ".join(absent) + ". Признаки, которым они нужны, не проверяются."
        )
    own = sum(t.sender == t.receiver for t in accepted)
    if own:
        notes.append(f"Переводов самому себе: {own}. В поиске цепочек они не участвуют.")
    return notes
