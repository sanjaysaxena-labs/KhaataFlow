from decimal import Decimal as D

from fastapi.testclient import TestClient

from khaataflow.server import create_app


def client(svc):
    return TestClient(create_app(svc))


def test_supervisor_flow_over_http(svc):
    c = client(svc)
    p = svc.propose_delivery("gupta", ["das peti tel"])
    svc.confirm_action(p["proposal_id"])
    pend = c.get("/api/approvals").json()
    assert len(pend) == 1 and pend[0]["reasons"] == ["CREDIT_LIMIT_BREACH"]
    aid = pend[0]["approval_id"]
    assert c.post(f"/api/approvals/{aid}/approve").status_code == 401                       # no token
    assert c.post(f"/api/approvals/{aid}/approve", headers={"x-supervisor-token": "wrong"}).status_code == 401
    ok = c.post(f"/api/approvals/{aid}/approve", headers={"x-supervisor-token": "dev-supervisor"})
    assert ok.status_code == 200 and ok.json()["status"] == "COMMITTED"
    assert c.post(f"/api/approvals/{aid}/approve", headers={"x-supervisor-token": "dev-supervisor"}).status_code == 409
    assert D(c.get("/api/ledger/R002").json()["balance"]) == D("21128.00")


def test_trace_and_eod_endpoints(svc):
    c = client(svc)
    svc.propose_delivery("sharma", ["do peti maggi"])
    assert c.get("/api/trace").json()[0]["tool"] == "propose_delivery"
    assert "summary" in c.get("/api/eod").json()["speak"]


def test_upi_webhook_idempotent(svc):
    c = client(svc)
    body = {"retailer_id": "R001", "amount": 500, "txn_ref": "T9"}
    assert c.post("/api/upi/webhook", json=body).json()["status"] == "RECORDED"
    assert c.post("/api/upi/webhook", json=body).json()["status"] == "DUPLICATE"


def test_websocket_route_registered(svc):
    app = create_app(svc)
    assert any(getattr(r, "path", "") == "/ws/{user_id}/{session_id}" for r in app.routes)
