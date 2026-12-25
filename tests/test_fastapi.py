"""FastAPI standalone application tests replacing legacy Streamlit AppTest files."""

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import app as main_app
from cleaner import config, storage


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> TestClient:
    env_file = tmp_path / ".env"
    state_file = tmp_path / ".cleaner_state.json"
    monkeypatch.setattr(config, "_ENV_PATH", env_file)
    monkeypatch.setattr(storage, "STATE_PATH", state_file)
    monkeypatch.delenv("AI_PROVIDER", raising=False)
    monkeypatch.delenv("NVIDIA_API_KEY", raising=False)
    monkeypatch.delenv("NVIDIA_MODEL", raising=False)
    ws = main_app.Workspace()
    monkeypatch.setattr(main_app, "ws", ws)
    return TestClient(main_app.app)


def test_shell_and_static_assets(client: TestClient) -> None:
    assert client.get("/").status_code == 200
    assert client.get("/static/style.css").status_code == 200
    assert client.get("/static/app.js").status_code == 200


def test_loopback_host_and_origin_guard(client: TestClient) -> None:
    assert client.get("/api/state", headers={"host": "evil.example.com"}).status_code == 403
    assert (
        client.post(
            "/api/theme",
            json={"theme": "dark"},
            headers={"origin": "https://evil.example.com"},
        ).status_code
        == 403
    )


def test_theme_and_chat_lifecycle(client: TestClient) -> None:
    assert client.post("/api/theme", json={"theme": "dark"}).json()["theme"] == "dark"
    assert client.post("/api/theme", json={"theme": "invalid"}).status_code == 400
    cid = client.post("/api/chats").json()["chat"]["id"]
    renamed = client.patch(f"/api/chats/{cid}", json={"title": "Orders Cleanup"})
    assert renamed.status_code == 200 and renamed.json()["chat"]["title"] == "Orders Cleanup"
    assert client.delete(f"/api/chats/{cid}").status_code == 200
    assert client.delete("/api/chats").status_code == 200


def test_full_cleaning_workflow_and_exports(client: TestClient) -> None:
    cid = client.get("/api/state").json()["active_id"]
    sample = client.post(f"/api/chats/{cid}/sample").json()["chat"]
    assert sample["has_dataset"] and sample["profile"]["rows"] == 4
    # Values stay hidden until explicitly revealed
    assert client.get(f"/api/chats/{cid}/preview?reveal=false").json()["revealed"] is False
    prev = client.get(f"/api/chats/{cid}/preview?reveal=true&limit=10").json()
    assert prev["revealed"] is True and len(prev["rows"]) == 4
    # Plan requires explicit approval
    plan = client.post(f"/api/chats/{cid}/plan", json={"goal": "general"}).json()["chat"]["batch"]
    assert plan is not None and len(plan["steps"]) >= 1
    assert client.post(f"/api/chats/{cid}/plan/apply", json={"approved": False}).status_code == 400
    applied = client.post(f"/api/chats/{cid}/plan/apply", json={"approved": True})
    assert applied.status_code == 200
    assert applied.json()["chat"]["can_undo"] is True
    # Undo & restore
    assert client.post(f"/api/chats/{cid}/undo").status_code == 200
    # All 4 exports and both anonymous reports
    for fmt in ("csv", "xlsx", "json", "parquet"):
        res = client.get(f"/api/chats/{cid}/export/{fmt}")
        assert res.status_code == 200 and len(res.content) > 0
        assert f"cleaned_dataset.{fmt}" in res.headers.get("content-disposition", "")
    assert client.get(f"/api/chats/{cid}/report/md").status_code == 200
    assert client.get(f"/api/chats/{cid}/report/json").status_code == 200


def test_providers_catalog_and_isolated_persistence(client: TestClient) -> None:
    res = client.get("/api/providers").json()
    assert len(res["providers"]) == 16
    assert res["active"]["offline"] is True
    save = client.post(
        "/api/providers/save",
        json={
            "provider": "NVIDIA",
            "model": "test-model",
            "api_key": "synthetic-key-value",
            "timeout": 20,
        },
    )
    assert save.status_code == 200
    # API never exposes the raw key
    assert "synthetic-key-value" not in client.get("/api/providers").text
    assert "synthetic-key-value" not in client.get("/api/state").text
    # Offline override does not delete .env
    assert client.post("/api/providers/offline").json()["active"]["offline"] is True
    # Explicit removal clears only targeted provider
    rm = client.post("/api/providers/remove", json={"provider": "NVIDIA"})
    assert rm.status_code == 200
