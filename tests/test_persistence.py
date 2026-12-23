"""Regressions for opt-in .env persistence, credential removal, and follow-up responses."""

from pathlib import Path
from unittest.mock import patch

import httpx
import pytest
from pydantic import SecretStr
from streamlit.testing.v1 import AppTest

from cleaner import config
from cleaner.agent import respond
from cleaner.config import Settings
from cleaner.loading import load_dataset
from cleaner.planning import ask_provider, prepare
from cleaner.provider import Provider
from cleaner.session import Session

APP = Path(__file__).resolve().parents[1] / "streamlit_app.py"


def test_update_env_preserves_other_entries_and_clears_safely(tmp_path: Path) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text(
        "# User comment\n"
        "MISSING_PLACEHOLDERS=N/A,NULL\n"
        "GROQ_API_KEY=other-key\n"
        "OPENAI_MODEL=old-model\n",
        encoding="utf-8",
    )
    with patch.object(config, "_ENV_PATH", env_file):
        config.update_env(
            {
                "AI_PROVIDER": "OPENAI",
                "OPENAI_MODEL": "gpt-test",
                "OPENAI_API_KEY": 'sk-test"quoted',
            }
        )
        assert config.read_saved_provider() == "OPENAI"
        assert config.env_provider_keys("OPENAI") == {
            "AI_PROVIDER",
            "OPENAI_MODEL",
            "OPENAI_API_KEY",
        }
        assert config.env_provider_keys("GROQ") == {"GROQ_API_KEY"}
        saved = config.read_settings("OPENAI")
        assert saved.model == "gpt-test"
        assert saved.api_key.get_secret_value() == 'sk-test"quoted'
        assert saved.placeholders == ("N/A", "NULL")

        # Removing one provider must leave unrelated entries intact.
        config.update_env(
            {
                "AI_PROVIDER": None,
                "OPENAI_MODEL": None,
                "OPENAI_API_KEY": None,
            }
        )
        assert config.env_provider_keys("OPENAI") == set()
        assert config.env_provider_keys("GROQ") == {"GROQ_API_KEY"}
        content = env_file.read_text(encoding="utf-8")
        assert "# User comment" in content
        assert "MISSING_PLACEHOLDERS=N/A,NULL" in content
        assert "GROQ_API_KEY=other-key" in content
        assert "OPENAI_" not in content


def test_update_env_rejects_control_characters(tmp_path: Path) -> None:
    env_file = tmp_path / ".env"
    with patch.object(config, "_ENV_PATH", env_file), pytest.raises(ValueError):
        config.update_env({"OPENAI_MODEL": "bad\nINJECTED=1"})
    assert not env_file.exists()


def test_column_follow_up_stays_anonymous() -> None:
    frame = load_dataset(
        "orders.csv",
        b"secret_id,secret_region,amount\n001,North,10\n002,,20\n003,north,5000\n",
    )
    session = Session(frame)
    respond(session, "What about column 2?")
    reply = session.messages[-1][1]
    assert "Column 2 looks categorical" in reply
    assert "1 missing" in reply
    assert "secret_region" not in reply
    assert "North" not in reply


def test_ask_provider_reports_safe_error_code() -> None:
    session = Session(load_dataset("orders.csv", b"amount\n10\n\n20\n"))
    plan = prepare(session)
    client = Provider(
        Settings(provider="OPENAI", api_key=SecretStr("synthetic-key"), model="test-model")
    )
    preview = client.preview(plan.request)
    with patch.object(
        httpx.HTTPTransport, "handle_request", side_effect=httpx.ReadTimeout("synthetic-key")
    ):
        error_code = ask_provider(session, client, preview)
    assert error_code == "timeout"
    assert session.batch and session.batch.source == "Offline"


def test_save_configuration_persists_across_refresh_chats_and_uploads(tmp_path: Path) -> None:
    env_file = tmp_path / ".env"
    with patch.object(config, "_ENV_PATH", env_file):
        app = AppTest.from_file(str(APP), default_timeout=20).run()
        # Save OpenAI configuration explicitly.
        app.button(key="open_settings").click().run()
        app.selectbox(key="ai_choice").select("OPENAI").run()
        next(t for t in app.text_input if t.label == "API key").input("sk-openai-test").run()
        app.text_input(key="ai_model_OPENAI").input("gpt-test").run()
        app.button(key="ai_save").click().run()
        assert not app.exception
        assert env_file.is_file()
        assert config.read_saved_provider() == "OPENAI"
        assert config.read_settings("OPENAI").api_key.get_secret_value() == "sk-openai-test"
        assert config.read_settings("OPENAI").model == "gpt-test"

        # New chat and dataset upload preserve saved configuration.
        app.button(key="new_chat").click().run()
        assert app.session_state["provider"].settings.provider == "OPENAI"
        assert app.session_state["provider"].settings.model == "gpt-test"
        app.file_uploader[0].upload("sample.csv", b"amount\n10\n20\n").run()
        assert app.session_state["provider"].settings.provider == "OPENAI"

        # Switch to Ollama (local base URL) without losing OpenAI credentials.
        app.button(key="open_settings").click().run()
        app.selectbox(key="ai_choice").select("OLLAMA").run()
        app.text_input(key="ai_model_OLLAMA").input("llama3-local").run()
        app.button(key="ai_save").click().run()
        assert config.read_saved_provider() == "OLLAMA"
        assert config.read_settings("OLLAMA").base_url == "http://127.0.0.1:11434/v1"
        assert config.read_settings("OPENAI").api_key.get_secret_value() == "sk-openai-test"
        assert config.read_settings("OPENAI").model == "gpt-test"

        # Simulated browser refresh / server restart restores Ollama automatically.
        fresh = AppTest.from_file(str(APP), default_timeout=20).run()
        assert not fresh.exception
        assert fresh.session_state["provider"].settings.provider == "OLLAMA"
        assert fresh.session_state["provider"].settings.model == "llama3-local"

        # Explicit removal deletes only the selected provider's saved keys.
        fresh.button(key="open_settings").click().run()
        fresh.button(key="ai_remove_env").click().run()
        assert not fresh.exception
        assert config.env_provider_keys("OLLAMA") == set()
        assert config.read_saved_provider() == ""
        assert config.read_settings("OPENAI").api_key.get_secret_value() == "sk-openai-test"
        assert config.read_settings("OPENAI").model == "gpt-test"

        # Next restart starts offline while OpenAI keys remain preserved in .env.
        after_remove = AppTest.from_file(str(APP), default_timeout=20).run()
        assert not after_remove.session_state.get("provider")
        assert config.env_provider_keys("OPENAI") == {"OPENAI_API_KEY", "OPENAI_MODEL"}
