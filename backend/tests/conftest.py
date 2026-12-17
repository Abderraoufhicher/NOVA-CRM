import os, tempfile
os.environ.setdefault("DATABASE_URL",
                      f"sqlite:///{tempfile.mkdtemp()}/nova_crm_test.db")
os.environ.setdefault("JWT_SECRET", "test-secret")
os.environ.setdefault("AUTH_RATE_LIMIT", "1000")
import pytest
from fastapi.testclient import TestClient
from app.db import Base, engine
from app.main import app

@pytest.fixture(scope="session")
def client():
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    with TestClient(app) as c:
        yield c

_counter = [0]
def register(client, hosting="cloud", language="ar"):
    _counter[0] += 1
    n = _counter[0]
    r = client.post("/api/auth/register", json={
        "company_name": f"Company {n}", "email": f"owner{n}@example.com",
        "password": "password123", "full_name": "Owner",
        "hosting_mode": hosting, "language": language})
    assert r.status_code == 201, r.text
    return r.json()

def auth(token):
    return {"Authorization": f"Bearer {token}"}

def make_user(client, manager_token, email, role):
    r = client.post("/api/team/invite", headers=auth(manager_token),
                    json={"email": email, "password": "password123",
                          "full_name": email, "role": role})
    assert r.status_code == 201, r.text
    login = client.post("/api/auth/login",
                        json={"email": email, "password": "password123"})
    assert login.status_code == 200, login.text
    return login.json()["token"], r.json()["id"]
