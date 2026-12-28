"""A local journal of analyst reviews, kept in one SQLite file.

The journal is separate from the analysis in both directions: nothing in
trace_lite imports it, and it only receives plain values to write down.
Entries are added, never changed or deleted, so a newer review cannot silently
replace an older one. The file lives in the user's home folder, not in the
project, so it cannot be published together with the code by accident.
"""

from __future__ import annotations

import csv
import io
import os
import re
import sqlite3
from collections.abc import Iterable
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

TRANSACTION, CASE = "transaction", "case"
NEEDS_REVIEW, SUSPICIOUS, NO_ISSUE = "needs_review", "suspicious", "no_issue"
STATUSES = (NEEDS_REVIEW, SUSPICIOUS, NO_ISSUE)
MAX_COMMENT = 1000

PATH_VARIABLE = "TRACE_FEEDBACK_DB"
DEFAULT_PATH = "~/.trace_lite/feedback.db"

_APP_ID = 0x54524C46  # marks the file as ours, so another program's file is never written to
_VERSION = 1
_WAIT = 3.0  # seconds to wait while another window is saving
_SHA = re.compile(r"[0-9a-f]{64}")
_SCHEMA = f"""
CREATE TABLE feedback (
  id             INTEGER PRIMARY KEY AUTOINCREMENT,
  created_at     TEXT NOT NULL,
  dataset_sha256 TEXT NOT NULL CHECK (length(dataset_sha256) = 64),
  subject_type   TEXT NOT NULL CHECK (subject_type IN ('{TRANSACTION}', '{CASE}')),
  subject_id     TEXT NOT NULL CHECK (length(subject_id) BETWEEN 1 AND 100),
  status         TEXT NOT NULL CHECK (status IN ('{NEEDS_REVIEW}', '{SUSPICIOUS}', '{NO_ISSUE}')),
  comment        TEXT NOT NULL CHECK (length(comment) <= {MAX_COMMENT}),
  score_shown    INTEGER NOT NULL CHECK (score_shown BETWEEN 0 AND 100),
  config_sha256  TEXT NOT NULL CHECK (length(config_sha256) = 64)
);
CREATE INDEX feedback_by_dataset ON feedback (dataset_sha256, id);
CREATE TRIGGER feedback_no_update BEFORE UPDATE ON feedback
  BEGIN SELECT RAISE(ABORT, 'entries are never changed'); END;
CREATE TRIGGER feedback_no_delete BEFORE DELETE ON feedback
  BEGIN SELECT RAISE(ABORT, 'entries are never deleted'); END;
PRAGMA application_id = {_APP_ID};
PRAGMA user_version = {_VERSION};
"""
_COLUMNS = "id, created_at, dataset_sha256, subject_type, subject_id, status, comment, score_shown, config_sha256"


class FeedbackError(Exception):
    """The journal cannot be used now. The message is ready for the user."""


@dataclass(frozen=True)
class Entry:
    id: int
    created_at: datetime  # with time zone, UTC
    dataset_sha256: str
    subject_type: str
    subject_id: str
    status: str
    comment: str
    score_shown: int  # what the analyst saw; a note, never an input to scoring
    config_sha256: str

    @property
    def subject(self) -> tuple[str, str]:
        return self.subject_type, self.subject_id


def default_path() -> Path:
    try:
        return Path(os.environ.get(PATH_VARIABLE) or DEFAULT_PATH).expanduser()
    except RuntimeError as error:  # the system has no home folder for this user
        raise FeedbackError(
            f"Журнал мнений недоступен: у пользователя нет домашней папки. Задайте путь в {PATH_VARIABLE}. "
            "Оценки и остальные разделы работают как обычно."
        ) from error


def add(
    path: Path, *, dataset_sha256: str, subject_type: str, subject_id: str, status: str,
    comment: str = "", score_shown: int, config_sha256: str,
) -> None:
    """Write one new entry. Earlier entries stay as they are."""
    comment = comment.replace("\x00", "").encode("utf-8", "replace").decode("utf-8").strip()
    if status not in STATUSES:
        raise FeedbackError("Выберите мнение перед сохранением.")
    if len(comment) > MAX_COMMENT:
        raise FeedbackError(f"Комментарий длиннее {MAX_COMMENT} знаков.")
    if not (_SHA.fullmatch(dataset_sha256) and _SHA.fullmatch(config_sha256)):
        raise FeedbackError("Не удалось определить файл с данными, поэтому запись не сохранена.")
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    try:
        _prepare(path)
        with closing(_connect(path)) as db, db:
            _check(db)
            db.execute(
                f"INSERT INTO feedback ({_COLUMNS}) VALUES (NULL, ?, ?, ?, ?, ?, ?, ?, ?)",
                (now, dataset_sha256, subject_type, subject_id, status, comment, score_shown, config_sha256),
            )
    except (sqlite3.Error, OSError, ValueError) as error:
        raise FeedbackError(_explain(error, "Мнение не сохранено")) from error


def entries(path: Path, dataset_sha256: str) -> list[Entry]:
    """Every entry for one data file, newest first. A missing journal is empty."""
    try:
        if not path.exists():
            return []
        with closing(_connect(path)) as db:
            if _is_empty(db):
                return []
            _check(db)
            rows = db.execute(
                f"SELECT {_COLUMNS} FROM feedback WHERE dataset_sha256 = ? ORDER BY id DESC", (dataset_sha256,)
            ).fetchall()
        return [_entry(row) for row in rows]
    except (sqlite3.Error, OSError, ValueError, TypeError) as error:
        raise FeedbackError(_explain(error, "Журнал мнений не читается")) from error


def latest(items: Iterable[Entry]) -> dict[tuple[str, str], Entry]:
    """The newest entry for each transaction or case, from a newest-first list."""
    found: dict[tuple[str, str], Entry] = {}
    for entry in items:
        found.setdefault(entry.subject, entry)
    return found


def journal_csv(items: Iterable[Entry], labels: dict[str, str]) -> str:
    """The whole history of one data file, oldest first."""
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(["Время (UTC)", "Тип", "Номер", "Мнение аналитика", "Комментарий", "Оценка системы в тот момент"])
    for e in sorted(items, key=lambda e: e.id):
        writer.writerow([f"{e.created_at:%Y-%m-%d %H:%M:%S}", labels[e.subject_type], _safe(e.subject_id),
                         labels[e.status], _safe(e.comment), e.score_shown])
    return "\ufeff" + out.getvalue()  # the mark makes Excel read Cyrillic correctly


def _safe(text: str) -> str:
    """Stop a spreadsheet from running a comment as a formula."""
    return "'" + text if text.lstrip()[:1] in ("=", "+", "-", "@") and text else text


def _entry(row: tuple) -> Entry:
    entry = Entry(row[0], datetime.fromisoformat(row[1]), *row[2:])
    if entry.created_at.tzinfo is None or entry.status not in STATUSES or not isinstance(entry.comment, str):
        raise ValueError("unexpected values in the journal")
    return entry


def _connect(path: Path) -> sqlite3.Connection:
    # "rw" opens an existing file only, so reading never creates one.
    return sqlite3.connect(f"{path.resolve().as_uri()}?mode=rw", uri=True, timeout=_WAIT)


def _prepare(path: Path) -> None:
    """Create the journal on the first save. An existing file is never replaced."""
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    try:
        os.close(os.open(path, os.O_CREAT | os.O_EXCL | os.O_RDWR, 0o600))
    except FileExistsError:
        pass
    with closing(_connect(path)) as db:
        if _is_empty(db):
            try:
                db.executescript(f"BEGIN IMMEDIATE;{_SCHEMA}COMMIT;")
            except sqlite3.OperationalError:
                db.rollback()
                if _is_empty(db):  # otherwise another window has just created it
                    raise


def _is_empty(db: sqlite3.Connection) -> bool:
    return db.execute("SELECT count(*) FROM sqlite_master").fetchone()[0] == 0


def _check(db: sqlite3.Connection) -> None:
    app_id, version = (db.execute(f"PRAGMA {name}").fetchone()[0] for name in ("application_id", "user_version"))
    if app_id != _APP_ID:
        raise ValueError("not a TRACE Lite journal")
    if version != _VERSION:
        raise ValueError("the journal has another version")


def _explain(error: Exception, what: str) -> str:
    text = str(error)
    if "locked" in text or "busy" in text:
        why = "Журнал занят другим окном. Попробуйте ещё раз."
    elif isinstance(error, sqlite3.DatabaseError) and not isinstance(error, sqlite3.OperationalError) or isinstance(
        error, (ValueError, TypeError)
    ):
        why = "Файл журнала повреждён или создан другой программой. Программа его не меняла. Чтобы начать новый, переименуйте этот файл."
    else:
        why = "Нет доступа к файлу журнала."
    return f"{what}. {why} Оценки и остальные разделы работают как обычно."
