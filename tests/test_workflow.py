"""Exercise actual Streamlit widgets. Only HTTP transport is mocked."""

import json
from pathlib import Path
from unittest.mock import patch

import httpx
import pytest
from streamlit.testing.v1 import AppTest

from cleaner.config import Settings

APP = Path(__file__).resolve().parents[1] / "streamlit_app.py"


def start() -> AppTest:
    app = AppTest.from_file(str(APP), default_timeout=20).run()
    app.file_uploader[0].upload(
        "x" * 155 + ".csv", b"amount,private_column\n10,private\n,private\n12,"
    ).run()
    assert not app.exception
    return app


def configure(app: AppTest) -> None:
    app.button(key="open_settings").click().run()
    app.selectbox(key="ai_choice").select("OPENAI").run()
    next(t for t in app.text_input if t.label == "API key").input("mock-secret").run()
    app.text_input(key="ai_model_OPENAI").input("synthetic").run()
    app.button(key="ai_save").click().run()
    assert not app.exception and app.session_state["provider"].settings.provider == "OPENAI"


@pytest.mark.parametrize("mode", ["offline", "online", "outage", "injection"])
def test_complete_workflow(mode: str, tmp_path: Path) -> None:
    def response(request: httpx.Request) -> httpx.Response:
        assert "private" not in request.content.decode()
        assert "mock-secret" not in request.content.decode()
        if mode == "outage":
            raise httpx.ConnectError("mock-secret")
        text = json.dumps(
            {
                "version": 0,
                "steps": [{"operation": "median", "column": 1}, {"operation": "mode", "column": 2}],
            }
        )
        if mode == "injection":
            text = '{"version":0,"steps":[{"operation":"run_sql","column":1}]}'
        return httpx.Response(200, json={"choices": [{"message": {"content": text}}]})

    with (
        patch("cleaner.config._ENV_PATH", tmp_path / ".env"),
        patch("cleaner.config.read_settings", return_value=Settings()),
        patch.object(httpx.HTTPTransport, "handle_request", side_effect=response) as send,
    ):
        app = start()
        if mode != "offline":
            configure(app)
        app.chat_input[0].set_value("Suggest a cleaning plan " + "private" * 55).run()
        s = app.session_state["dataset"]
        assert s.batch and not send.called
        if mode != "offline":
            app.button(key="send_" + s.batch.id).click().run()
            assert not app.exception
            assert send.call_count == (2 if mode == "outage" else 1)
            assert s.batch.source == ("OPENAI" if mode == "online" else "Offline")
            assert "mock-secret" not in str(s.messages) + str(app.error)
        assert s.stats.missing == 2 and not s.history
        app.button(key="commit_" + s.batch.id).click().run()
        assert not app.exception and s.stats.missing == 0
        assert len(s.history) == 2 and s.history[-1].comparison.filled == 1
        assert len(app.get("download_button")) == 2
        app.button(key="undo").click().run()
        app.button(key="approve").click().run()
        assert s.stats.missing == 2
        app.button(key="plan").click().run()
        app.button(key="commit_" + s.batch.id).click().run()
        app.chat_input[0].set_value("Export the cleaned dataset").run()
        app.button(key="prepare").click().run()
        assert len(app.get("download_button")) == 3 and not app.exception
        assert s.exports[-1]["version"] == 3 and s.stats.missing == 0
        assert s.original.isna().sum().sum() == 2
        if mode == "offline":
            send.assert_not_called()


def test_isolation_reset_rename_delete_and_revocation(tmp_path: Path) -> None:
    with (
        patch("cleaner.config._ENV_PATH", tmp_path / ".env"),
        patch("cleaner.config.read_settings", return_value=Settings()),
    ):
        app = start()
        configure(app)
        first = app.session_state["dataset"]
        app.button(key="rename").click().run()
        app.text_input[0].input("January").run()
        app.button(key="save_name").click().run()
        app.button(key="new_chat").click().run()
        assert not app.session_state.get("dataset") and not app.session_state.get("provider")
        app.button(key="sample_button").click().run()
        assert app.session_state["dataset"] is not first
        assert app.button(key="chat_1").label == "January"
        app.button(key="chat_1").click().run()
        assert app.session_state["dataset"] is first and app.session_state["provider"]
        app.button(key="open_settings").click().run()
        app.button(key="ai_clear").click().run()
        assert not app.session_state.get("provider")
        app.button(key="reset_session").click().run()
        assert app.warning and app.session_state["dataset"] is first
        app.button(key="confirm_discard").click().run()
        assert not app.session_state.get("dataset")
        app.button(key="delete").click().run()
        app.button(key="confirm_discard").click().run()
        assert len(app.session_state["chats"]) == 1 and app.session_state["dataset"].stats.rows == 4
        assert not app.exception


def test_preview_skip_and_reject() -> None:
    app = start()
    app.button(key="data_preview").click().run()
    assert len(app.dataframe) == 1 and "private" not in str(app.dataframe[0].value)
    app.checkbox(key="editor_reveal").check().run()
    assert len(app.dataframe) == 2 and "private" in str(app.dataframe[0].value)
    app.button(key="close_tools").click().run()
    app.button(key="plan").click().run()
    app.checkbox[0].uncheck().run()
    app.button(key="revise").click().run()
    assert len(app.session_state["dataset"].batch.steps) == 1
    app.button(key="reject").click().run()
    assert not app.session_state["dataset"].history and not app.exception
