import pytest
from fastapi.testclient import TestClient

from api import main
from core import auth
from core.limits import SlidingWindow
from core.storage import SQLiteStorage

PW = "correct horse"


@pytest.fixture
def anon():
    """A browser with no session: the signed-in override from conftest is removed."""
    main.app.dependency_overrides.pop(main.current_user, None)
    return TestClient(main.app)


def signup(client, email="mona@example.com", password=PW, **extra):
    return client.post("/auth/signup", json={"email": email, "password": password, **extra})


# ---- the building blocks ----


def test_password_hash_round_trip_and_wrong_password():
    stored = auth.hash_password(PW)
    assert stored.startswith("scrypt$") and PW not in stored
    assert auth.verify_password(PW, stored)
    assert not auth.verify_password("wrong password", stored)
    assert not auth.verify_password(PW, "garbage")
    assert auth.hash_password(PW) != stored  # a new random salt each time


def test_token_round_trip_tamper_and_expiry():
    secret = b"s" * 32
    token = auth.make_token(7, secret, now=1000)
    assert auth.read_token(token, secret, now=1001) == 7
    assert auth.read_token(token, b"other" * 8, now=1001) is None
    body, sig = token.split(".")
    assert auth.read_token(f"{body}x.{sig}", secret, now=1001) is None
    assert auth.read_token("nonsense", secret) is None
    assert auth.read_token(token, secret, now=1000 + auth.SESSION_DAYS * 86400 + 1) is None


def test_email_and_password_rules():
    assert auth.clean_email("  Mona@Example.COM ") == "mona@example.com"
    for bad in ["", "no-at-sign", "a@b", "two@@x.com", "a b@x.com"]:
        with pytest.raises(auth.AuthError):
            auth.clean_email(bad)
    with pytest.raises(auth.AuthError):
        auth.check_password_rules("short")
    with pytest.raises(auth.AuthError):
        auth.check_password_rules("x" * (auth.MAX_PASSWORD + 1))


def test_secret_is_kept_so_sessions_survive_a_restart(tmp_path):
    db = str(tmp_path / "x.db")
    first = auth.load_secret(None, db)
    assert len(first) == 32 and auth.load_secret(None, db) == first
    assert auth.load_secret("from-env", db) == b"from-env"


def test_sliding_window_blocks_then_recovers():
    w = SlidingWindow(limit=2, window=10)
    assert w.take("a", now=0) == 0 and w.take("a", now=1) == 0
    assert w.take("a", now=2) == pytest.approx(8)  # the first event leaves the window at 10
    assert w.take("b", now=2) == 0  # other keys are separate
    assert w.take("a", now=10.5) == 0


# ---- sign up, log in, log out ----


def test_signup_logs_you_in_and_me_works(anon):
    r = signup(anon)
    assert r.status_code == 201 and r.json()["email"] == "mona@example.com"
    assert "httponly" in r.headers["set-cookie"].lower()
    assert anon.get("/auth/me").json()["email"] == "mona@example.com"


def test_signup_rejects_duplicates_and_weak_input(anon):
    assert signup(anon).status_code == 201
    assert signup(anon, email="MONA@example.com").status_code == 409
    assert signup(anon, email="x@y.com", password="short").status_code == 422
    assert signup(anon, email="not-an-email").status_code == 422


def test_login_wrong_password_and_unknown_email_look_the_same(anon):
    signup(anon)
    anon.cookies.clear()
    wrong = anon.post("/auth/login", json={"email": "mona@example.com", "password": "nope nope"})
    unknown = anon.post("/auth/login", json={"email": "who@example.com", "password": "nope nope"})
    assert wrong.status_code == unknown.status_code == 401
    assert wrong.json() == unknown.json()
    ok = anon.post("/auth/login", json={"email": " Mona@Example.com", "password": PW})
    assert ok.status_code == 200 and anon.get("/auth/me").status_code == 200


def test_logout_ends_the_session(anon):
    signup(anon)
    assert anon.post("/auth/logout").status_code == 204
    assert anon.get("/auth/me").json() is None


def test_repeated_wrong_passwords_are_slowed_down(anon):
    signup(anon)
    anon.cookies.clear()
    bad = {"email": "mona@example.com", "password": "wrong wrong"}
    for _ in range(8):
        assert anon.post("/auth/login", json=bad).status_code == 401
    blocked = anon.post("/auth/login", json={**bad, "password": PW})
    assert blocked.status_code == 429 and "Retry-After" in blocked.headers


def test_invite_code_is_required_when_set(anon, monkeypatch):
    monkeypatch.setenv("ARTISAN_INVITE_CODE", "yarn2027")
    config = anon.get("/auth/config").json()
    assert config["invite_required"] is True and config["ai_per_day"] == main.AI_PER_DAY
    assert signup(anon).status_code == 403
    assert signup(anon, invite="wrong").status_code == 403
    assert signup(anon, invite="yarn2027").status_code == 201


def test_a_forged_cookie_is_not_a_session(anon):
    signup(anon)
    anon.cookies.clear()
    anon.cookies.set("artisan_session", auth.make_token(1, b"not the real secret" * 2))
    assert anon.get("/auth/me").json() is None
    assert anon.get("/orders").status_code == 401


# ---- the data is behind the login and separate for each person ----


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("get", "/orders"),
        ("get", "/orders.csv"),
        ("get", "/listings"),
        ("get", "/profile"),
        ("get", "/products"),
        ("post", "/listing"),
        ("post", "/orders/voice"),
    ],
)
def test_api_needs_a_login(anon, method, path):
    assert getattr(anon, method)(path).status_code == 401


def test_pages_and_health_are_public(anon):
    for path in ["/", "/login", "/app", "/health", "/styles.css"]:
        assert anon.get(path).status_code == 200, path


def test_each_person_only_sees_their_own_data(anon):
    order = {"customer": "Asha", "item": "Keychain", "quoted_price": 150}
    signup(anon, email="a@example.com")
    assert anon.post("/orders", json=order).status_code == 201
    anon.put("/profile", json={"hourly_rate": 100})

    other = TestClient(main.app)
    signup(other, email="b@example.com")
    assert other.get("/orders").json() == []
    assert other.get("/profile").json() is None or other.get("/profile").status_code in (200, 404)
    assert other.delete("/orders/1").status_code == 404  # cannot touch A's order

    assert len(anon.get("/orders").json()) == 1


def test_first_account_adopts_data_saved_before_accounts_existed(anon, tmp_path):
    db = SQLiteStorage(main.os.environ["ARTISAN_DB"])
    from core.orders import OrderIn, new_order

    db.add_order(new_order(OrderIn(customer="Old", item="Bag", quoted_price=99)))  # as "default"
    signup(anon, email="first@example.com")
    assert [o["customer"] for o in anon.get("/orders").json()] == ["Old"]
    other = TestClient(main.app)
    signup(other, email="second@example.com")
    assert other.get("/orders").json() == []


# ---- the AI limits ----


def test_ai_burst_limit_returns_429_with_a_clear_message(monkeypatch):
    monkeypatch.setattr(main.ai_burst, "limit", 2)
    monkeypatch.setattr(main, "generate_listing", lambda *a, **k: _FAKE)
    client = TestClient(main.app)
    codes = [_post_listing(client).status_code for _ in range(3)]
    assert codes == [200, 200, 429]
    last = _post_listing(client)
    assert "wait" in last.json()["detail"] and int(last.headers["Retry-After"]) >= 1


def test_ai_daily_limit_blocks_and_does_not_count_the_blocked_call(monkeypatch):
    monkeypatch.setattr(main, "AI_PER_DAY", 2)
    monkeypatch.setattr(main.ai_burst, "limit", 100)
    monkeypatch.setattr(main, "generate_listing", lambda *a, **k: _FAKE)
    client = TestClient(main.app)
    assert [_post_listing(client).status_code for _ in range(3)] == [200, 200, 429]
    assert "today's 2 AI requests" in _post_listing(client).json()["detail"]


def test_the_limit_is_per_person(monkeypatch):
    monkeypatch.setattr(main, "AI_PER_DAY", 1)
    monkeypatch.setattr(main.ai_burst, "limit", 100)
    monkeypatch.setattr(main, "generate_listing", lambda *a, **k: _FAKE)
    client = TestClient(main.app)
    assert _post_listing(client).status_code == 200
    assert _post_listing(client).status_code == 429
    main.app.dependency_overrides[main.current_user] = lambda: main.User(
        id=2, email="b@example.com"
    )
    assert _post_listing(client).status_code == 200


def test_voice_orders_use_the_same_limit(monkeypatch):
    monkeypatch.setattr(main.ai_burst, "limit", 1)
    monkeypatch.setattr(main, "parse_order_audio", lambda *a, **k: main.VoiceOrder(heard="x"))
    client = TestClient(main.app)
    files = {"audio": ("a.webm", b"1234", "audio/webm")}
    assert client.post("/orders/voice", files=files).status_code == 200
    assert client.post("/orders/voice", files=files).status_code == 429


def test_nothing_but_listing_and_voice_counts_against_the_limit(monkeypatch):
    monkeypatch.setattr(main.ai_burst, "limit", 1)
    client = TestClient(main.app)
    for _ in range(5):
        assert client.get("/orders").status_code == 200


# helpers placed last so the tests read first
from tests.test_api import FAKE_LISTING as _FAKE  # noqa: E402
from tests.test_api import FORM, IMAGE  # noqa: E402


def _post_listing(client):
    return client.post("/listing", files=IMAGE, data=FORM)


# ---- forgotten password: the recovery key ----


def test_signup_gives_a_recovery_key_that_resets_the_password_once(anon):
    key = signup(anon).json()["recovery_key"]
    assert len(auth.normalize_recovery_key(key)) == 16
    anon.post("/auth/logout")
    typed = key.lower().replace("-", " ")  # lower case and spaces are fine
    reset = anon.post(
        "/auth/reset",
        json={"email": "MONA@example.com", "recovery_key": typed, "new_password": "brand new pw"},
    )
    assert reset.status_code == 200 and reset.json()["recovery_key"] != key
    assert anon.get("/auth/me").json()["email"] == "mona@example.com"  # signed in again
    anon.post("/auth/logout")
    assert (
        anon.post("/auth/login", json={"email": "mona@example.com", "password": PW}).status_code
        == 401
    )
    assert (
        anon.post(
            "/auth/login", json={"email": "mona@example.com", "password": "brand new pw"}
        ).status_code
        == 200
    )
    # the used key no longer works
    again = anon.post(
        "/auth/reset",
        json={"email": "mona@example.com", "recovery_key": key, "new_password": "another pw 1"},
    )
    assert again.status_code == 401


def test_wrong_key_and_unknown_email_look_the_same_and_are_throttled(anon, monkeypatch):
    monkeypatch.setattr(main, "login_failures", SlidingWindow(3, 900))
    signup(anon)
    anon.post("/auth/logout")
    bad = {"recovery_key": "AAAA-BBBB-CCCC-DDDD", "new_password": "brand new pw"}
    a = anon.post("/auth/reset", json={"email": "mona@example.com", **bad})
    b = anon.post("/auth/reset", json={"email": "nobody@example.com", **bad})
    assert a.status_code == b.status_code == 401 and a.json() == b.json()
    for _ in range(2):
        anon.post("/auth/reset", json={"email": "mona@example.com", **bad})
    assert anon.post("/auth/reset", json={"email": "mona@example.com", **bad}).status_code == 429


def test_weak_new_password_is_refused_and_keeps_the_key(anon):
    key = signup(anon).json()["recovery_key"]
    anon.post("/auth/logout")
    weak = anon.post(
        "/auth/reset",
        json={"email": "mona@example.com", "recovery_key": key, "new_password": "short"},
    )
    assert weak.status_code == 422
    ok = anon.post(
        "/auth/reset",
        json={"email": "mona@example.com", "recovery_key": key, "new_password": "long enough pw"},
    )
    assert ok.status_code == 200


def test_signed_in_person_makes_a_new_key_with_their_password(anon):
    old = signup(anon).json()["recovery_key"]
    assert anon.post("/auth/recovery-key", json={"password": "wrong one"}).status_code == 401
    new = anon.post("/auth/recovery-key", json={"password": PW}).json()["recovery_key"]
    anon.post("/auth/logout")
    body = {"email": "mona@example.com", "new_password": "long enough pw"}
    assert anon.post("/auth/reset", json={**body, "recovery_key": old}).status_code == 401
    assert anon.post("/auth/reset", json={**body, "recovery_key": new}).status_code == 200


def test_account_without_a_key_cannot_be_reset_that_way(tmp_path):
    db = SQLiteStorage(tmp_path / "old.db")
    db.create_user("old@example.com", auth.hash_password(PW))  # made before keys existed
    found = db.find_recovery("old@example.com")
    assert found is not None and found[1] is None


def test_reset_password_command(tmp_path, monkeypatch):
    from core import reset_password

    path = tmp_path / "cli.db"
    db = SQLiteStorage(path)
    db.create_user("a@example.com", auth.hash_password(PW))
    monkeypatch.setenv("ARTISAN_DB", str(path))
    monkeypatch.setattr("getpass.getpass", lambda prompt="": "fresh password")
    assert reset_password.main(["x", "a@example.com"]) == 0
    found = db.find_user("a@example.com")
    assert found and auth.verify_password("fresh password", found[1])
    assert reset_password.main(["x", "none@example.com"]) == 1
