"""Run with pytest where FastAPI is installed (pip install -r requirements.txt pytest httpx).
Proves, through the real web API, that: only the platform owner creates organisations and their structure; organisations cannot see each other;
a platform support session is read-only and leaves a trace the customer can see."""
import base64
import json
import pytest
from fastapi.testclient import TestClient
from app import platform_ops
from app.main import create_app

OWNER, OWNER_PW = "owner@platform.test", "owner-password-1"


@pytest.fixture
def client(monkeypatch):
    for k, v in (("AUTH_MODE", "local"), ("DEPLOYMENT_MODE", "platform"), ("SIGNUP_ENABLED", "true"), ("PLATFORM_ADMIN_EMAIL", OWNER), ("PLATFORM_ADMIN_PASSWORD", OWNER_PW)):
        monkeypatch.setenv(k, v)
    platform_ops.HITS.clear()  # sign-in and sign-up limits are per process: start every test clean
    with TestClient(create_app("sqlite://")) as c:
        yield c


def owner(c):
    r = c.post("/api/platform/login", json={"email": OWNER, "password": OWNER_PW})
    assert r.status_code == 200, r.text
    return {"Authorization": "Bearer " + r.json()["token"]}


def onboard(c, org, email, kind="company", plan="enterprise", entities=({"code": "MAIN", "name": "Main"},)):
    """The owner creates the organisation; its administrator then chooses a password from the one-time link."""
    r = c.post("/api/platform/orgs", headers=owner(c), json={"organisation": org, "kind": kind, "name": "N", "email": email, "plan": plan, "entities": list(entities)})
    assert r.status_code == 201, r.text
    s = c.post("/api/setup", json={"code": r.json()["setup_url"].split("code=")[1], "password": "a-long-password-1"})
    assert s.status_code == 200, s.text
    return {"Authorization": "Bearer " + s.json()["token"]}, r.json()["org"]


def csv_supplier(name):
    cols = "opco_code,supplier_id,supplier_name,legal_name,tax_registration_no,supplier_country,supplier_type,supplier_status,parent_supplier_id"
    return (cols + "\nMAIN,S1,%s,,,,,,\n" % name).encode()


def test_customers_cannot_create_organisations_or_structure(client):
    a, _ = onboard(client, "Acme Ltd", "boss@acme.com")
    assert client.post("/api/org", json={"code": "NEW", "name": "New"}, headers=a).status_code == 403   # only the owner sets up structure
    assert client.post("/api/opcos", json={"code": "NEW", "name": "New"}, headers=a).status_code == 403
    assert client.put("/api/org/MAIN", json={"name": "Renamed"}, headers=a).status_code == 403
    for path in ("/api/platform/orgs", "/api/platform/requests", "/api/platform/audit"):
        assert client.get(path, headers=a).status_code == 401                                          # a customer token is not an owner token
    assert client.post("/api/platform/orgs", headers=a, json={"organisation": "X", "name": "X", "email": "x@x.com"}).status_code == 401


def test_two_organisations_are_completely_separate(client):
    a, _ = onboard(client, "Acme Ltd", "boss@acme.com")
    b, _ = onboard(client, "Solo Buyer", "me@solo.com", "individual", "individual", [])
    r = client.post("/api/data/upload/supplier", files={"file": ("s.csv", csv_supplier("Only Acme"))}, headers=a)
    assert r.status_code == 200, r.text
    sa = {s["dataset"]: s for s in client.get("/api/data/status", headers=a).json()}
    sb = {s["dataset"]: s for s in client.get("/api/data/status", headers=b).json()}
    assert sa["supplier"]["current_rows"] == 1 and sb["supplier"]["current_rows"] == 0
    assert client.get("/api/org", headers=b).json() != client.get("/api/org", headers=a).json()
    assert [u["email"] for u in client.get("/api/admin/users", headers=b).json()] == ["me@solo.com"]


def test_a_token_cannot_be_pointed_at_another_organisation(client):
    (a, _), (b, _) = onboard(client, "Acme Ltd", "boss@acme.com"), onboard(client, "Other Co", "boss@other.com")
    tok = a["Authorization"].split(" ")[1]
    body, sig = tok.split(".")
    d = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
    d["o"] = json.loads(base64.urlsafe_b64decode(b["Authorization"].split(" ")[1].split(".")[0] + "==")).get("o")
    forged = base64.urlsafe_b64encode(json.dumps(d).encode()).decode().rstrip("=") + "." + sig
    assert client.get("/api/me", headers={"Authorization": "Bearer " + forged}).status_code == 401


def test_request_approve_setup_login(client):
    r = client.post("/api/signup", json={"organisation": "Newco", "kind": "company", "name": "Nia", "email": "nia@newco.com", "message": "hi"})
    assert r.status_code == 202 and client.get("/api/platform/orgs", headers=owner(client)).json() == []        # asking creates nothing
    assert client.post("/api/auth/login", json={"email": "nia@newco.com", "password": "a-long-password-1"}).status_code == 401
    h = owner(client)
    (req,) = client.get("/api/platform/requests", headers=h).json()
    ok = client.post(f"/api/platform/requests/{req['id']}/approve", headers=h, json={"plan": "team", "entities": [{"code": "QAT", "name": "Qatar"}]})
    assert ok.status_code == 201
    code = ok.json()["setup_url"].split("code=")[1]
    assert client.post("/api/setup", json={"code": code, "password": "short"}).status_code == 422
    assert client.post("/api/setup", json={"code": code, "password": "a-long-password-1"}).status_code == 200
    assert client.post("/api/setup", json={"code": code, "password": "another-long-pw-1"}).status_code == 400   # the link works once
    assert client.post("/api/auth/login", json={"email": "nia@newco.com", "password": "a-long-password-1"}).status_code == 200
    # the same reply for someone who already has an account: the form cannot be used to find out who is a customer
    assert client.post("/api/signup", json={"organisation": "Again", "name": "N", "email": "nia@newco.com"}).status_code == 202


def test_plan_features_and_entity_rules(client):
    a, slug = onboard(client, "Acme Ltd", "boss@acme.com", "individual", "individual", [])
    assert client.get("/api/admin/erp-sources", headers=a).status_code == 402
    assert client.get("/api/me", headers=a).json()["org"]["plan"] == "individual"
    h = owner(client)
    assert client.post(f"/api/platform/orgs/{slug}/entities", headers=h, json={"code": "TWO", "name": "Second"}).status_code == 402  # individual plan: one entity
    client.put(f"/api/platform/orgs/{slug}", headers=h, json={"plan": "team"})
    assert client.post(f"/api/platform/orgs/{slug}/entities", headers=h, json={"code": "TWO", "name": "Second"}).status_code == 201


def test_support_session_is_read_only_audited_and_visible_to_the_customer(client):
    a, slug = onboard(client, "Acme Ltd", "boss@acme.com")
    h = owner(client)
    assert client.post(f"/api/platform/orgs/{slug}/support-session", headers=h, json={"reason": "no"}).status_code == 422   # a reason is required
    t = client.post(f"/api/platform/orgs/{slug}/support-session", headers=h, json={"reason": "Investigating ticket 1042"}).json()["token"]
    s = {"Authorization": "Bearer " + t}
    assert client.get("/api/me", headers=s).json()["support"] is True
    assert client.get("/api/data/status", headers=s).status_code == 200
    assert client.post("/api/admin/users", headers=s, json={"email": "x@x.com", "name": "X", "role": "Administrator", "password": "a-long-password-1"}).status_code == 403
    assert client.post("/api/data/upload/supplier", files={"file": ("s.csv", csv_supplier("X"))}, headers=s).status_code == 403
    assert client.get("/api/platform/orgs", headers=s).status_code == 401                                               # a support token cannot act as the owner
    trail = client.get("/api/audit", headers=a).json()                                                                  # the customer sees the visit
    assert any(e["action"] == "support_access" and "ticket 1042" in json.dumps(e["after"]) for e in trail)
    assert any(e["action"] == "support_session" for e in client.get("/api/platform/audit", headers=h).json())


def test_support_session_cannot_reach_another_organisation_or_a_suspended_one(client):
    (a, sa), (b, sb) = onboard(client, "Acme Ltd", "boss@acme.com"), onboard(client, "Other Co", "boss@other.com")
    client.post("/api/data/upload/supplier", files={"file": ("s.csv", csv_supplier("Only Acme"))}, headers=a)
    h = owner(client)
    s = {"Authorization": "Bearer " + client.post(f"/api/platform/orgs/{sb}/support-session", headers=h, json={"reason": "Checking Other Co load"}).json()["token"]}
    seen = {x["dataset"]: x for x in client.get("/api/data/status", headers=s).json()}
    assert seen["supplier"]["current_rows"] == 0                                                                       # Other Co's view holds none of Acme's data
    client.put(f"/api/platform/orgs/{sb}", headers=h, json={"status": "suspended"})
    assert client.get("/api/me", headers=s).status_code == 403
    assert client.post(f"/api/platform/orgs/{sb}/support-session", headers=h, json={"reason": "Checking Other Co load"}).status_code == 409


def test_owner_sign_in_is_protected(client):
    for _ in range(5):
        assert client.post("/api/platform/login", json={"email": OWNER, "password": "wrong"}).status_code == 401
    assert client.post("/api/platform/login", json={"email": OWNER, "password": OWNER_PW}).status_code == 429


def test_hosted_platform_hides_its_docs_and_sets_security_headers(client):
    assert client.get("/docs").status_code == 404 and client.get("/openapi.json").status_code == 404
    r = client.get("/api/health")
    assert r.headers["X-Content-Type-Options"] == "nosniff" and r.headers["X-Frame-Options"] == "DENY" and "Strict-Transport-Security" in r.headers and r.headers["Cache-Control"] == "no-store"
    assert r.json()["structure_by_owner"] is True


def test_closed_sign_up_refuses_requests(client, monkeypatch):
    monkeypatch.setenv("SIGNUP_ENABLED", "false")
    with TestClient(create_app("sqlite://")) as c2:
        assert c2.post("/api/signup", json={"organisation": "Acme", "name": "N", "email": "a@b.com"}).status_code == 403
