from pathlib import Path
from unittest.mock import patch

from pydantic import SecretStr
from streamlit.testing.v1 import AppTest

from cleaner.config import Settings

APP = Path(__file__).resolve().parents[1] / "streamlit_app.py"


def test_app_upload_review_and_reset() -> None:
    with patch("cleaner.config.read_settings", return_value=Settings()):
        app = AppTest.from_file(str(APP), default_timeout=15).run()
        assert not app.exception
        assert app.chat_input[0].disabled
        app.file_uploader[0].upload("input.csv", b"private_header\n0004\n0004\n0007").run()
        assert not app.exception
        assert app.session_state["dataset"].stats.rows == 3
        app.chat_input[0].set_value("review duplicates").run()
        assert not app.exception
        assert app.session_state["dataset"].pending
        app.button(key="cancel").click().run()
        assert not app.exception
        assert app.session_state["dataset"].stats.rows == 3
        app.button(key="duplicates").click().run()
        assert not app.exception
        app.button(key="approve").click().run()
        assert not app.exception
        assert app.session_state["dataset"].stats.rows == 2
        assert all("private_header" not in item.value for item in app.markdown)
        app.file_uploader[0].clear().run()
        assert not app.exception
        assert app.session_state.get("dataset") is None


def test_invalid_file_does_not_retain_sample() -> None:
    app = AppTest.from_file(str(APP), default_timeout=15).run()
    assert not app.exception
    app.button(key="sample_button").click().run()
    assert not app.exception
    app.button(key="duplicates").click().run()
    assert not app.exception
    app.file_uploader[0].upload("example.json", b"secret-value").run()
    assert not app.exception
    assert app.error and "secret-value" not in app.error[0].value
    assert app.session_state.get("dataset") is None


def test_nvidia_requires_opt_in_and_only_runs_on_suggestion() -> None:
    settings = Settings(api_key=SecretStr("synthetic"), model="test-model")
    with (
        patch("cleaner.config.read_settings", return_value=settings),
        patch("cleaner.config.read_saved_provider", return_value=""),
        patch("cleaner.agent.request_advice", return_value="missing") as advice,
    ):
        app = AppTest.from_file(str(APP), default_timeout=15).run()
        assert not app.exception
        app.button(key="sample_button").click().run()
        assert not app.exception
        assert not app.toggle[0].value
        app.button(key="suggest").click().run()
        assert not app.exception
        app.toggle[0].set_value(True).run()
        assert not app.exception
        app.button(key="missing").click().run()
        assert not app.exception
        advice.assert_not_called()
        app.button(key="suggest").click().run()
        assert not app.exception
        advice.assert_called_once()
        app.file_uploader[0].upload("fresh.csv", b"code\n001").run()
        assert not app.exception
        assert not app.toggle[0].value
        assert not app.session_state["dataset"].messages


def test_all_analysis_prompts_remain_local_when_provider_enabled() -> None:
    settings = Settings(api_key=SecretStr("synthetic"), model="test-model")
    with (
        patch("cleaner.config.read_settings", return_value=settings),
        patch("cleaner.config.read_saved_provider", return_value=""),
        patch("cleaner.agent.request_advice") as advice,
    ):
        app = AppTest.from_file(str(APP), default_timeout=15).run()
        assert not app.exception
        content = (
            b"private_header,amount,event_date\n"
            b"SensitiveTown,1,2024-01-01\nSensitiveTown,1,2024-01-01\n"
            b"Other,2,03/04/2024\n,100,2024-12-01\n"
        )
        app.file_uploader[0].upload("sample.csv", content).run()
        assert not app.exception
        app.toggle[0].set_value(True).run()
        assert not app.exception
        for prompt, view in [
            ("Analyze my dataset", "overview"),
            ("Show missing values", "missing"),
            ("Analyze numerical columns", "numeric"),
            ("Analyze categorical columns", "categories"),
            ("Detect outliers", "outliers"),
            ("Analyze dates", "dates"),
            ("Generate data quality report", "quality"),
        ]:
            app.chat_input[0].set_value(prompt).run()
            assert not app.exception
            assert app.session_state["dataset"].view == view
            assert app.dataframe
            for grid in app.dataframe:
                assert "SensitiveTown" not in str(grid.value)
                assert "private_header" not in str(grid.value)
        app.chat_input[0].set_value("Find duplicates").run()
        assert not app.exception and app.session_state["dataset"].pending
        assert not app.dataframe
        app.button(key="approve").click().run()
        assert not app.exception and app.session_state["dataset"].stats.rows == 3
        app.button(key="overview").click().run()
        assert not app.exception and app.dataframe[0].value["Present"].tolist() == [2, 3, 3]
        advice.assert_not_called()


def test_chat_preview_undo_restore_export_and_reset() -> None:
    with patch("cleaner.agent.request_advice") as advice:
        app = AppTest.from_file(str(APP), default_timeout=15).run()
        assert not app.exception
        app.file_uploader[0].upload("test.csv", b"amount,code\n1,001\n,002\n5,003").run()
        assert not app.exception
        app.chat_input[0].set_value("Clean missing values").run()
        assert not app.exception
        app.button(key="preview").click().run()
        assert not app.exception and app.session_state["dataset"].pending
        assert app.session_state["dataset"].stats.missing == 1
        app.button(key="approve").click().run()
        assert not app.exception and app.session_state["dataset"].stats.missing == 0
        app.button(key="history").click().run()
        assert not app.exception and app.dataframe
        app.button(key="undo").click().run()
        assert not app.exception
        app.button(key="cancel").click().run()
        assert not app.exception and app.session_state["dataset"].stats.missing == 0
        app.chat_input[0].set_value("Restore original data").run()
        assert not app.exception
        app.button(key="approve").click().run()
        assert not app.exception and app.session_state["dataset"].stats.missing == 1
        app.chat_input[0].set_value("Export cleaned dataset").run()
        assert not app.exception
        app.button(key="prepare").click().run()
        assert not app.exception and app.get("download_button")
        app.file_uploader[0].clear().run()
        assert not app.exception and app.session_state.get("dataset") is None
        advice.assert_not_called()


def test_category_mapping_and_rule_review() -> None:
    app = AppTest.from_file(str(APP), default_timeout=15).run()
    assert not app.exception
    app.button(key="sample_button").click().run()
    assert not app.exception
    app.chat_input[0].set_value("Fix inconsistent categories").run()
    assert not app.exception
    app.text_input[0].set_value('{"north":"North"}').run()
    assert not app.exception
    app.button(key="preview").click().run()
    assert not app.exception and app.session_state["dataset"].pending.rows == 1
    app.button(key="approve").click().run()
    assert not app.exception and app.session_state["dataset"].working.iloc[-1, 1] == "North"
    app.chat_input[0].set_value("Detect invalid values").run()
    assert not app.exception
    app.button(key="preview").click().run()
    assert not app.exception and app.info and not app.session_state["dataset"].pending
