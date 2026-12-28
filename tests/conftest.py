import pytest

from feedback.store import PATH_VARIABLE


@pytest.fixture(autouse=True)
def journal(tmp_path, monkeypatch):
    """Tests write to their own journal and never touch the user's."""
    path = tmp_path / "journal" / "feedback.db"
    monkeypatch.setenv(PATH_VARIABLE, str(path))
    return path
