"""UI regressions for local chat boundaries and the review workflow."""

from collections.abc import Iterator
from pathlib import Path
from unittest.mock import patch

import pytest
from streamlit.testing.v1 import AppTest

from cleaner.config import Settings

APP = Path(__file__).resolve().parents[1] / "streamlit_app.py"


@pytest.fixture
def workspace() -> Iterator[AppTest]:
    with patch("cleaner.config.read_settings", return_value=Settings()):
        yield AppTest.from_file(str(APP), default_timeout=20).run()


def test_welcome_request_belongs_to_one_chat(workspace: AppTest) -> None:
    app = workspace
    next(b for b in app.button if b.label == "Analyze data").click().run()
    assert app.session_state["intent"] == "Analyze my dataset"
    app.button(key="new_chat").click().run()
    assert not app.session_state.get("intent")
    app.button(key="chat_1").click().run()
    app.button(key="sample_button").click().run()
    assert not app.exception
    assert app.session_state["dataset"].view == "overview"
    assert not app.session_state.get("intent")


@pytest.mark.parametrize("action", ["delete", "reset_session"])
def test_inactive_chat_discard_needs_confirmation(workspace: AppTest, action: str) -> None:
    app = workspace
    app.button(key="sample_button").click().run()
    app.button(key="new_chat").click().run()
    app.file_uploader[0].upload("**private**.csv", b"id\n007").run()
    app.button(key=f"{action}_1").click().run()
    assert "saved" in app.session_state["chats"][1]
    app.button(key="confirm_discard").click().run()
    assert not app.exception
    assert app.session_state["active"] == 2
    assert app.session_state["dataset"].stats.rows == 1
    assert all("private" not in m.value for m in app.markdown)
    assert "saved" not in app.session_state["chats"].get(1, {})
    assert (1 in app.session_state["chats"]) == (action == "reset_session")


def test_approved_plan_leads_to_explicit_export(workspace: AppTest) -> None:
    app = workspace
    app.button(key="sample_button").click().run()
    app.button(key="plan").click().run()
    data = app.session_state["dataset"]
    assert data.batch and data.revision == 0
    app.button(key=f"commit_{data.batch.id}").click().run()
    app.button(key="history_export").click().run()
    assert not app.exception
    assert data.revision == 1 and data.panel == "Export"
    assert not data.exports
    app.button(key="prepare").click().run()
    assert not app.exception
    assert len(data.exports) == 1


def test_provider_selector_opens_offline_settings(workspace: AppTest) -> None:
    app = workspace
    app.button(key="provider_control").click().run()
    assert not app.exception
    assert app.selectbox[0].value == "OFFLINE"
    assert len(app.selectbox[0].options) == 17
    assert not app.session_state.get("provider")
