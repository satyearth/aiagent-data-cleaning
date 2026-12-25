from io import BytesIO
from unittest.mock import patch
from zipfile import ZipFile

import httpx
import pyarrow as pa
import pyarrow.parquet as pq
import pytest
from openpyxl import DEFUSEDXML
from pydantic import SecretStr

from cleaner.config import Settings, read_settings
from cleaner.loading import load_dataset
from cleaner.provider import Provider, Unavailable
from cleaner.validation import DatasetError


def test_parquet_expansion_limit() -> None:
    out = BytesIO()
    pq.write_table(pa.table({"values": ["a" * 80] * 100}), out)
    with patch("cleaner.loading.MAX_EXPANDED", 1024), pytest.raises(DatasetError):
        load_dataset("small.parquet", out.getvalue())


def test_workbooks_require_safe_parser_and_limited_zip() -> None:
    assert DEFUSEDXML
    buf = BytesIO()
    with ZipFile(buf, "w") as z:
        z.writestr("sheet.xml", b"x" * 1025)
    with patch("cleaner.loading.MAX_EXPANDED", 1024), pytest.raises(DatasetError, match="100 MB"):
        load_dataset("book.xlsx", buf.getvalue())
    with patch("cleaner.loading.DEFUSEDXML", False), pytest.raises(DatasetError, match="defused"):
        load_dataset("book.xlsx", buf.getvalue())


def test_config_errors_and_env_scope(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "synthetic-only")
    monkeypatch.setenv("OPENAI_MODEL", "testing")
    monkeypatch.setenv("AI_TIMEOUT", "3")
    monkeypatch.setenv("AI_RETRIES", "0")
    monkeypatch.setenv("GROQ_API_KEY", "")
    settings = read_settings("OPENAI")
    assert settings.configured and settings.retries == 0 and settings.timeout == 3
    assert not read_settings("GROQ").configured
    assert "synthetic-only" not in str(settings)
    monkeypatch.setenv("AI_TIMEOUT", "9999")
    assert not read_settings("OPENAI").configured


def test_private_dns_and_local_canonicalization() -> None:
    local = Provider(Settings(provider="LM_STUDIO", base_url="http://LOCALHOST:1235/v1"))
    assert local.base == "http://127.0.0.1:1235/v1"
    custom = Provider(
        Settings(
            provider="CUSTOM",
            base_url="https://models.example/v1",
            api_key=SecretStr("synthetic-only"),
            model="test",
        )
    )
    with (
        patch(
            "socket.getaddrinfo",
            return_value=[(0, 0, 0, 0, ("93.184.216.34", 443)), (0, 0, 0, 0, ("::1", 443))],
        ),
        patch.object(httpx.HTTPTransport, "handle_request") as send,
        pytest.raises(Unavailable),
    ):
        custom.test_connection()
    send.assert_not_called()


def test_user_edits_cannot_change_approved_payload() -> None:
    client = Provider(Settings(provider="OLLAMA", model="test"))
    preview = client.preview().model_copy(update={"endpoint": "http://wrong.example/v1"})
    with (
        patch.object(httpx.HTTPTransport, "handle_request") as send,
        pytest.raises(Unavailable, match="consent"),
    ):
        client.generate_response(None, preview)
    send.assert_not_called()


def test_output_cap_and_credential_echo() -> None:
    client = Provider(
        Settings(provider="OPENAI", model="test", api_key=SecretStr("synthetic-only"))
    )
    for content in ("x" * 70000, "synthetic-only"):
        with (
            patch.object(
                httpx.HTTPTransport,
                "handle_request",
                return_value=httpx.Response(
                    200, json={"choices": [{"message": {"content": content}}]}
                ),
            ),
            pytest.raises(Unavailable, match="malformed"),
        ):
            client.test_connection()


def test_wide_ui_and_empty_upload() -> None:
    from fastapi.testclient import TestClient

    import app as main_app

    client = TestClient(main_app.app)
    cid = client.get("/api/state").json()["active_id"]
    empty = client.post(
        f"/api/chats/{cid}/upload",
        files={"file": ("empty.csv", b"empty\n", "text/csv")},
    )
    assert empty.status_code == 400
    data = ",".join("item_" + str(i) for i in range(250)) + "\n" + ",".join(["item"] * 250)
    wide = client.post(
        f"/api/chats/{cid}/upload",
        files={"file": ("wide.csv", data.encode(), "text/csv")},
    )
    assert wide.status_code == 200
    assert wide.json()["chat"]["profile"]["columns"] == 250
