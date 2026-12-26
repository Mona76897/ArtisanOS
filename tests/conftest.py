import pytest

from api import main
from core.storage import User


@pytest.fixture(autouse=True)
def signed_in(tmp_path, monkeypatch):
    """Most tests are about orders, prices and so on, so they run as one signed-in person with a
    fresh database. The login tests remove this and use real cookies instead."""
    monkeypatch.setenv("ARTISAN_DB", str(tmp_path / "app.db"))
    monkeypatch.delenv("ARTISAN_INVITE_CODE", raising=False)
    main.ai_burst._events.clear()
    main.login_failures._events.clear()
    main.app.dependency_overrides[main.current_user] = lambda: User(id=1, email="me@example.com")
    yield
    main.app.dependency_overrides.clear()
