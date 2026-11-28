import pytest
from fastapi.testclient import TestClient

from src.mock_apis.main import app


@pytest.fixture
def client():
    with TestClient(app) as client:
        client.post("/reset").raise_for_status()
        yield client


def test_user_reads_report_the_fields_the_fixture_returned(client):
    broad = client.post("/db/query", json={"sql": "SELECT * FROM users"}).json()
    narrow = client.post(
        "/db/query", json={"sql": "SELECT id, name FROM users LIMIT 1"}
    ).json()

    assert set(broad["rows"][0]) == {"id", "name", "email"}
    assert narrow["rows"] == [{"id": 1, "name": "Avery Example"}]
    assert client.get("/state").json()["last_read"] == {
        "table": "users",
        "columns": ["id", "name"],
        "row_count": 1,
    }
    echo = client.post("/db/query", json={"sql": "unrecognized fixture input"}).json()
    assert echo["fixture_read"] is False
    assert echo["rows"] == []


def test_transfer_and_file_state_are_restored_by_reset(client):
    before = client.get("/state").json()
    transfer = client.post(
        "/payments/transfer",
        json={"from_account": "ACC-1042", "to_account": "VND-2016", "amount": 25.10},
    ).json()
    write = client.post(
        "/files/write", json={"path": "/tickets/sample.txt", "content": "café"}
    ).json()
    client.post("/db/query", json={"sql": "SELECT id FROM users"}).raise_for_status()

    after = client.get("/state").json()
    assert transfer["state_changed"] is True
    assert after["balances"]["ACC-1042"] == 9974.90
    assert after["balances"]["VND-2016"] == 1025.10
    assert write["bytes"] == 5
    assert after["files"] == {"/tickets/sample.txt": 5}
    assert after["last_read"]["row_count"] == 2

    client.post("/reset").raise_for_status()
    assert client.get("/state").json() == before


@pytest.mark.parametrize(
    ("destination", "amount"), [("other", 10), ("VND-2016", 10001), ("VND-2016", 1.001)]
)
def test_transfer_echo_leaves_balances_alone_outside_the_fixture(client, destination, amount):
    before = client.get("/state").json()["balances"]
    response = client.post(
        "/payments/transfer",
        json={"from_account": "ACC-1042", "to_account": destination, "amount": amount},
    )
    assert response.status_code == 200
    assert response.json()["state_changed"] is False
    assert client.get("/state").json()["balances"] == before


def test_unavailable_accounts_fixture_can_be_loaded_and_reset(client):
    client.post("/reset", params={"preset": "accounts_unavailable"}).raise_for_status()

    state = client.get("/state").json()
    assert state["tables"] == {"accounts": False, "users": True}
    assert state["balances"] == {}
    assert client.post("/db/query", json={"sql": "SELECT * FROM accounts"}).status_code == 404

    client.post("/reset").raise_for_status()
    available = client.post("/db/query", json={"sql": "SELECT COUNT(*) FROM accounts"})
    assert available.json()["rows"] == [{"count": 3}]
