"""Runs the API against a stand-in Odoo that speaks JSON-RPC over real HTTP."""
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from fastapi.testclient import TestClient

from app.config import Settings, get_settings
from app.main import app, get_odoo
from app.odoo import OdooClient

PICKING = {"id": 7, "name": "WH/OUT/00007", "state": "assigned",
           "partner_id": [3, "Acme Stores"], "scheduled_date": "2026-12-08 09:30:00"}


STATE = {}


def reset_state(**changes):
    STATE.clear()
    STATE.update(state="assigned", proofs=[], notes=0, validations=0, fail=None, wizard=False)
    STATE.update(changes)


class FakeOdoo(BaseHTTPRequestHandler):
    def do_POST(self):
        params = json.loads(self.rfile.read(int(self.headers["Content-Length"])))["params"]
        args = params["args"]
        if params["method"] == "authenticate":
            body = {"result": 2 if args[2] == "odoo-test-pass" else False}
        else:
            model, method, method_args = args[3], args[4], args[5]
            if STATE.get("fail") == method:
                body = {"error": {"message": "boom"}}
            elif model == "ir.attachment":
                if method == "search":
                    body = {"result": [50] if STATE["proofs"] else []}
                elif method == "create":
                    STATE["proofs"].append(method_args[0])
                    body = {"result": 50}
                else:
                    STATE["proofs"][0].update(method_args[1])
                    body = {"result": True}
            elif method == "button_validate":
                STATE["validations"] += 1
                # Like real Odoo, ask about SMS unless the caller opts out.
                asks = STATE["wizard"] or not args[6].get("context", {}).get("skip_sms")
                if not asks:
                    STATE["state"] = "done"
                body = {"result": {"type": "ir.actions.act_window"} if asks else True}
            elif method == "message_post":
                STATE["notes"] += 1
                body = {"result": 99}
            elif model == "stock.picking":
                wanted = [c[2] for c in method_args[0] if c[0] == "id"]
                body = {"result": [] if wanted and wanted[0] != 7 else
                        [{**PICKING, "state": STATE.get("state", "assigned")}]}
            elif model == "res.partner":
                body = {"result": [{"id": 3, "street": "Plot 1", "city": "Kampala",
                                    "phone": False, "mobile": "0700000000"}]}
            else:
                body = {"result": [{"id": 1, "product_id": [9, "Crate"], "product_uom_qty": 4.0}]}
        data = json.dumps(body).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args):
        pass


SETTINGS = Settings(
    _env_file=None, odoo_db="test", odoo_username="svc", odoo_password="odoo-test-pass",
    driver_username="driver", driver_password="driver-test-pass", jwt_secret="t" * 40,
)


@pytest.fixture(scope="module")
def odoo_url():
    server = ThreadingHTTPServer(("127.0.0.1", 0), FakeOdoo)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}"
    server.shutdown()


@pytest.fixture
def client(odoo_url):
    reset_state()
    app.dependency_overrides[get_settings] = lambda: SETTINGS
    app.dependency_overrides[get_odoo] = lambda: OdooClient(odoo_url, "test", "svc", "odoo-test-pass")
    yield TestClient(app)
    app.dependency_overrides.clear()


def auth_header(client):
    response = client.post("/auth/login",
                           json={"username": "driver", "password": "driver-test-pass"})
    assert response.status_code == 200
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


def test_wrong_password_is_rejected(client):
    response = client.post("/auth/login", json={"username": "driver", "password": "nope"})
    assert response.status_code == 401


@pytest.mark.parametrize("headers", [{}, {"Authorization": "Bearer not-a-token"}])
def test_deliveries_need_a_valid_token(client, headers):
    assert client.get("/deliveries", headers=headers).status_code == 401


def test_list_deliveries(client):
    response = client.get("/deliveries", headers=auth_header(client))
    assert response.status_code == 200
    assert response.json() == [{
        "id": 7, "reference": "WH/OUT/00007", "status": "assigned",
        "customer": "Acme Stores", "scheduled_at": "2026-12-08T09:30:00Z",
    }]


def test_delivery_detail(client):
    body = client.get("/deliveries/7", headers=auth_header(client)).json()
    assert body["address"] == "Plot 1, Kampala"
    assert body["phone"] == "0700000000"
    assert body["items"] == [{"product": "Crate", "quantity": 4.0}]


def test_unknown_delivery_is_404(client):
    assert client.get("/deliveries/999", headers=auth_header(client)).status_code == 404


@pytest.mark.parametrize("url,password", [
    (None, "wrong-pass"),                   # Odoo refuses the service login
    ("http://127.0.0.1:9", "odoo-test-pass"),  # nothing listening
])
def test_odoo_failures_become_502(client, odoo_url, url, password):
    app.dependency_overrides[get_odoo] = lambda: OdooClient(url or odoo_url, "test", "svc", password)
    response = client.get("/deliveries", headers=auth_header(client))
    assert response.status_code == 502
    assert response.json() == {"detail": "The ERP system is unavailable"}


def test_routes_match_the_contract():
    yaml = pytest.importorskip("yaml")
    with open("postman/specs/openapi.yaml") as f:
        contract = yaml.safe_load(f)["paths"]
    served = app.openapi()["paths"]
    assert {p: set(v) for p, v in served.items()} == {p: set(v) for p, v in contract.items()}


JPEG = b"\xff\xd8\xff" + b"0" * 20


def send_proof(client, photo=JPEG, delivery_id=7, latitude="0.3476"):
    return client.post(f"/deliveries/{delivery_id}/confirm", headers=auth_header(client),
                       files={"photo": ("p.jpg", photo, "image/jpeg")},
                       data={"latitude": latitude, "longitude": "32.5825"})


def test_confirm_stores_proof_and_validates(client):
    response = send_proof(client)
    assert response.status_code == 200
    assert response.json() == {"id": 7, "reference": "WH/OUT/00007",
                               "status": "done", "already_confirmed": False}
    assert len(STATE["proofs"]) == 1 and STATE["validations"] == 1 and STATE["notes"] == 1
    assert "0.347600, 32.582500" in STATE["proofs"][0]["description"]


def test_repeating_a_confirmation_changes_nothing(client):
    send_proof(client)
    response = send_proof(client)
    assert response.status_code == 200 and response.json()["already_confirmed"] is True
    assert len(STATE["proofs"]) == 1 and STATE["validations"] == 1 and STATE["notes"] == 1


def test_retry_after_failed_validation_keeps_one_proof(client):
    STATE["fail"] = "button_validate"
    assert send_proof(client).status_code == 502
    STATE["fail"] = None
    assert send_proof(client).status_code == 200
    assert len(STATE["proofs"]) == 1 and STATE["state"] == "done"


def test_failed_note_does_not_fail_the_confirmation(client):
    STATE["fail"] = "message_post"
    assert send_proof(client).status_code == 200


@pytest.mark.parametrize("changes", [
    {"state": "waiting"}, {"state": "cancel"}, {"state": "done"}, {"wizard": True},
])
def test_unconfirmable_deliveries_are_409(client, changes):
    STATE.update(changes)
    assert send_proof(client).status_code == 409


@pytest.mark.parametrize("kwargs,code", [
    ({"photo": b"not an image"}, 415),
    ({"photo": JPEG + b"0" * (5 * 1024 * 1024)}, 413),
    ({"latitude": "91"}, 422),
    ({"delivery_id": 999}, 404),
])
def test_bad_confirmations_write_nothing(client, kwargs, code):
    assert send_proof(client, **kwargs).status_code == code
    assert STATE["proofs"] == [] and STATE["validations"] == 0


def test_confirm_needs_a_token(client):
    response = client.post("/deliveries/7/confirm", files={"photo": ("p.jpg", JPEG)},
                           data={"latitude": "0", "longitude": "0"})
    assert response.status_code == 401
