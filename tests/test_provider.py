import json
from unittest.mock import patch

import httpx
import pytest
from pydantic import SecretStr

from cleaner.agent import respond
from cleaner.config import Settings, read_settings
from cleaner.loading import load_dataset
from cleaner.session import Session

CONFIG = Settings(api_key=SecretStr("synthetic-test-token"), model="test-model")


def test_environment_precedence_and_redaction(
    monkeypatch: pytest.MonkeyPatch, tmp_path: object
) -> None:
    from pathlib import Path

    monkeypatch.setattr("cleaner.config._ENV_PATH", Path(str(tmp_path)) / ".env")
    monkeypatch.delenv("AI_TIMEOUT", raising=False)
    monkeypatch.delenv("AI_RETRIES", raising=False)
    monkeypatch.delenv("MISSING_PLACEHOLDERS", raising=False)
    monkeypatch.setenv("NVIDIA_API_KEY", "synthetic-test-token")
    monkeypatch.setenv("NVIDIA_MODEL", " test-model ")
    settings = read_settings()
    assert settings == CONFIG
    assert "synthetic-test-token" not in repr(settings)
    assert "synthetic-test-token" not in settings.model_dump_json()
    monkeypatch.setenv("NVIDIA_MODEL", "")
    assert not read_settings().configured


def test_real_sdk_request_contains_only_flags_and_advice_cannot_act() -> None:
    session = Session(load_dataset("private.csv", b"secret_header,x\n000051,\n000051,\n"))
    response = httpx.Response(
        200,
        json={"choices": [{"message": {"content": '{"topic":"missing"}'}}]},
        request=httpx.Request("POST", "https://example.invalid"),
    )
    with patch.object(httpx.Client, "send", return_value=response) as send:
        respond(session, "suggest a next step private_chat", provider=CONFIG)
    send.assert_called_once()
    request = send.call_args.args[0]
    assert str(request.url) == "https://integrate.api.nvidia.com/v1/chat/completions"
    payload = json.loads(request.content)
    assert payload["model"] == CONFIG.model
    assert json.loads(payload["messages"][1]["content"]) == {"duplicates": True, "missing": True}
    for private in ("secret_header", "000051", "private", "synthetic-test-token"):
        assert private not in str(payload)
    assert "NVIDIA" in session.messages[-1][1]
    assert "missing cells first" in session.messages[-1][1]
    assert not session.pending
    assert session.stats.rows == 2


@pytest.mark.parametrize(
    "content",
    [
        None,
        "bad response",
        '{"topic":"missing"}',
        '{"topic":"summary"}',
        '{"topic":"remove"}',
        '{"topic":"duplicates","code":"private"}',
    ],
)
def test_unavailable_or_invalid_advice_falls_back_safely(content: str | None) -> None:
    session = Session(load_dataset("sample.csv", b"id\n01\n01"))
    with patch("cleaner.provider.OpenAI") as sdk:
        create = sdk.return_value.__enter__.return_value.chat.completions.create
        if content is None:
            create.side_effect = RuntimeError("private synthetic-test-token")
        else:
            create.return_value.choices[0].message.content = content
        respond(session, "suggest", provider=CONFIG)
    assert "local rules" in session.messages[-1][1]
    assert "repeated rows" in session.messages[-1][1]
    assert "private" not in repr(session.messages)
    assert not session.pending
    assert session.stats.rows == 2
