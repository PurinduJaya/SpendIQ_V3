import os
import pytest

os.environ["AUTH_MODE"] = "dev"  # these tests use the dev header
from fastapi.testclient import TestClient
from app.ai import get_provider
from app.main import create_app
from app.models import AppUser, OpCo, UserOpCoAccess

ADMIN = {"X-Dev-User": "dev-admin@local"}


@pytest.fixture
def client():
    app = create_app("sqlite://")
    with TestClient(app) as c:
        yield c


def DEFAULT_SESSIONS(client):
    ts = client.app.state.tenants
    return ts.get(ts.default_slug()).session_factory


def test_health_open(client):
    assert client.get("/api/health").json()["status"] == "ok"


def test_unknown_user_401(client):
    assert client.get("/api/me").status_code == 401
    assert client.get("/api/me", headers={"X-Dev-User": "x@y"}).status_code == 401


def test_navigation_has_17_sections(client):
    nav = client.get("/api/navigation", headers=ADMIN).json()
    assert len(nav) == 17 and nav[0]["label"] == "Executive Overview"


def test_opco_create_and_audit(client):
    r = client.post("/api/opcos", json={"code": "TST1", "name": "Test OpCo"}, headers=ADMIN)
    assert r.status_code == 201
    assert client.post("/api/opcos", json={"code": "TST1", "name": "Dup"}, headers=ADMIN).status_code == 409
    log = client.get("/api/audit", headers=ADMIN).json()
    assert log[0]["action"] == "create" and log[0]["entity"] == "opco"


def test_opco_scoping_and_role_enforcement(client):
    client.post("/api/opcos", json={"code": "A", "name": "A"}, headers=ADMIN)
    client.post("/api/opcos", json={"code": "B", "name": "B"}, headers=ADMIN)
    sf = DEFAULT_SESSIONS(client)
    with sf() as db:
        u = AppUser(email="opco@local", display_name="O", role="OpCoDataReviewer")
        db.add(u); db.flush()
        db.add(UserOpCoAccess(user_id=u.id, opco_id=db.query(OpCo).filter_by(code="A").one().id))
        db.commit()
    h = {"X-Dev-User": "opco@local"}
    assert [o["code"] for o in client.get("/api/opcos", headers=h).json()] == ["A"]
    assert client.post("/api/opcos", json={"code": "C", "name": "C"}, headers=h).status_code == 403
    assert client.get("/api/audit", headers=h).status_code == 403


def test_config_roundtrip_is_audited(client):
    assert client.get("/api/config/x", headers=ADMIN).status_code == 404
    client.put("/api/config/x", json={"value": 5}, headers=ADMIN)
    assert client.get("/api/config/x", headers=ADMIN).json()["value"] == {"v": 5}
    assert client.get("/api/audit", headers=ADMIN).json()[0]["action"] == "update_config"


def test_ai_provider_abstraction():
    with pytest.raises(RuntimeError):
        get_provider("none").complete("s", "p")
    with pytest.raises(ValueError):
        get_provider("nope")
