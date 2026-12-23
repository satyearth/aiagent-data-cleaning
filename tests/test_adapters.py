import json
import socket
from threading import Event
from unittest.mock import patch

import httpx
import pytest
from pydantic import SecretStr

from cleaner.config import Settings
from cleaner.provider import PROVIDERS, Choice, PlanningRequest, Provider, Unavailable

REQUEST = PlanningRequest(
    version=0,
    goal="general",
    rows=9,
    columns=1,
    duplicates=2,
    missing=1,
    metrics=(),
    options=(Choice(operation="median", column=1),),
)


def adapter(name: str = "OPENAI", base: str = "") -> Provider:
    if not base:
        base = {
            "CUSTOM": "https://custom.example.org/v1",
            "AZURE": "https://tenant.openai.azure.com/openai/v1",
        }.get(name, "")
    return Provider(
        Settings(
            provider=name, api_key=SecretStr("test-key-" + name), model="synthetic", base_url=base
        )
    )


@pytest.mark.parametrize("name", PROVIDERS)
def test_http_contracts(name: str) -> None:
    client = adapter(name)
    calls = []

    def handle(self: httpx.HTTPTransport, req: httpx.Request) -> httpx.Response:
        calls.append(req)
        assert req.headers["host"] == httpx.URL(client.base).host or client.spec.local
        if name == "ANTHROPIC":
            assert req.headers["x-api-key"] == "test-key-ANTHROPIC"
            assert req.headers["anthropic-version"] == "2023-06-01"
        elif name == "AZURE":
            assert req.headers["api-key"] == "test-key-AZURE"
        elif name == "GEMINI" and req.method == "GET":
            assert req.headers["x-goog-api-key"] == "test-key-GEMINI"
        else:
            assert req.headers["authorization"] == "Bearer test-key-" + name
        if req.method == "GET":
            assert req.url.path.endswith("/models")
            models = [{"id": "synthetic"}]
            body = (
                {"models": [{"name": "models/synthetic"}]}
                if name == "GEMINI"
                else (models if name == "TOGETHER" else {"data": models})
            )
            return httpx.Response(200, json=body)
        payload = json.loads(req.content)
        assert payload["model"] == "synthetic"
        assert req.url.path.endswith("/messages" if name == "ANTHROPIC" else "/chat/completions")
        answer = json.dumps({"version": 0, "steps": [{"operation": "median", "column": 1}]})
        return httpx.Response(
            200,
            json={"content": [{"type": "text", "text": answer}]}
            if name == "ANTHROPIC"
            else {"choices": [{"message": {"content": answer}}]},
        )

    with (
        patch.object(httpx.HTTPTransport, "handle_request", handle),
        patch.object(socket, "getaddrinfo", return_value=[(0, 0, 0, 0, ("93.184.216.34", 443))]),
    ):
        if client.spec.discovery:
            assert client.list_models()[0].id == "synthetic"
            client.list_models()
            assert len(calls) == 1
        assert client.test_connection()
        preview = client.preview(REQUEST)
        assert client.generate_structured_plan(REQUEST, preview).steps == REQUEST.options
        assert calls[-1].content == preview.body.encode()
        assert "test-key" not in str(preview)


@pytest.mark.parametrize(
    ("status", "count"), [(401, 1), (403, 1), (302, 1), (429, 2), (503, 2), (400, 1), (200, 1)]
)
def test_errors_and_bounded_retry(status: int, count: int) -> None:
    with (
        patch.object(
            httpx.HTTPTransport,
            "handle_request",
            side_effect=lambda req: httpx.Response(
                status, content=b"secret", headers={"Location": "http://localhost"}
            ),
        ) as send,
        patch.object(Event, "wait"),
    ):
        with pytest.raises(Unavailable) as exc:
            adapter().test_connection()
        assert send.call_count == count and "secret" not in str(exc.value)


@pytest.mark.parametrize(
    "bad",
    [
        "http://external.example/v1",
        "https://127.0.0.1/v1",
        "https://example.com@localhost",
        "https://server.example:3000/v1",
        "https://site.example/v1?key=abc",
        "https://[::1]/v1",
        "https://a.test/../v1",
    ],
)
def test_refuse_unsafe_endpoints(bad: str) -> None:
    with pytest.raises(Unavailable):
        adapter("CUSTOM", bad)


def test_switching_consent_private_dns_and_cancellation() -> None:
    src = adapter()
    with patch.object(httpx.HTTPTransport, "handle_request") as network:
        with pytest.raises(Unavailable, match="consent"):
            adapter("GROQ").generate_structured_plan(REQUEST, src.preview(REQUEST))
        with pytest.raises(Unavailable):
            Provider(Settings()).test_connection()
        with pytest.raises(Unavailable):
            adapter("OLLAMA", "http://external.example:1234/v1")
        with (
            patch.object(socket, "getaddrinfo", return_value=[(0, 0, 0, 0, ("10.1.2.3", 443))]),
            pytest.raises(Unavailable),
        ):
            adapter("CUSTOM").test_connection()
        stop = Event()
        stop.set()
        with pytest.raises(Unavailable, match="cancelled"):
            src.generate_structured_plan(REQUEST, src.preview(REQUEST), stop)
        network.assert_not_called()
