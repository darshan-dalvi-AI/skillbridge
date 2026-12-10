"""Account endpoints: password change, account deletion, login brute-force guard."""
import os
import tempfile

import pytest
from fastapi.testclient import TestClient

from backend import database as db
from backend import main


@pytest.fixture()
def client(monkeypatch):
    if db.IS_PG:                                  # never touch a real Postgres from tests
        pytest.skip("DATABASE_URL points at Postgres")
    path = os.path.join(tempfile.mkdtemp(), "accounts-test.db")
    monkeypatch.setattr(db, "DB_PATH", path)
    db.init_db()
    main.login_limiter.reset()
    yield TestClient(main.app)
    main.login_limiter.reset()


def _register(client, name="asha", pw="secret123"):
    r = client.post("/register", json={"username": name, "password": pw})
    assert r.status_code == 200, r.text
    return r.json()


def _auth(tok):
    return {"Authorization": f"Bearer {tok}"}


def test_register_requires_six_char_password(client):
    assert client.post("/register", json={"username": "ravi", "password": "abc"}).status_code == 400


def test_change_password(client):
    u = _register(client)
    r = client.put(f"/users/{u['user_id']}/password", json={"password": "newpass456"},
                   headers=_auth(u["token"]))
    assert r.status_code == 200
    assert client.post("/login", json={"username": "asha", "password": "secret123"}).status_code == 401
    assert client.post("/login", json={"username": "asha", "password": "newpass456"}).status_code == 200


def test_change_password_needs_token(client):
    u = _register(client)
    r = client.put(f"/users/{u['user_id']}/password", json={"password": "hijack999"},
                   headers=_auth("wrong-token"))
    assert r.status_code == 401


def test_delete_account_removes_everything(client):
    u = _register(client)
    uid, h = u["user_id"], _auth(u["token"])
    client.put(f"/profile/{uid}", json={"target_role": "Data Analyst", "skills": ["SQL"],
                                        "resume_text": "phone 98xxxx"}, headers=h)
    client.post(f"/chats/{uid}", json={"role": "Data Analyst", "sender": "user",
                                       "content": "hi"}, headers=h)
    client.post(f"/analyses/{uid}", json={"role": "Data Analyst", "match_percent": 40}, headers=h)
    assert client.delete(f"/users/{uid}", headers=_auth("wrong")).status_code == 401
    assert client.delete(f"/users/{uid}", headers=h).status_code == 200
    conn = db.get_conn()
    for table in ("profiles", "chats", "analyses", "progress_history", "jd_matches"):
        assert conn.execute(f"SELECT COUNT(*) AS n FROM {table} WHERE user_id=?",
                            (uid,)).fetchone()["n"] == 0
    assert conn.execute("SELECT id FROM users WHERE id=?", (uid,)).fetchone() is None
    conn.close()
    assert client.post("/login", json={"username": "asha", "password": "secret123"}).status_code == 404


def test_login_is_rate_limited_per_username(client):
    _register(client)
    codes = [client.post("/login", json={"username": "asha", "password": "guess"}).status_code
             for _ in range(main.login_limiter.per_minute + 1)]
    assert codes[0] == 401 and codes[-1] == 429
    # another username is not affected by asha's lockout
    assert client.post("/login", json={"username": "someone", "password": "x"}).status_code == 404


def test_health_answers_head_for_uptime_monitors():
    c = TestClient(main.app)
    assert c.head("/").status_code == 200          # UptimeRobot free plan uses HEAD
    assert c.get("/").json()["status"] == "ok"
