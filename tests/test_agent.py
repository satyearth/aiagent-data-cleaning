from unittest.mock import patch

import pandas as pd
import pytest

from cleaner.agent import resolve_review, respond
from cleaner.cleaning import remove_duplicates
from cleaner.config import Settings
from cleaner.loading import load_dataset
from cleaner.session import Session


@pytest.fixture
def session() -> Session:
    return Session(load_dataset("orders.csv", b"id,amount\n001,5\n001,5\n002,\n001,6\n"))


def test_approval_required_and_bound_to_active_review(session: Session) -> None:
    with pytest.raises(PermissionError):
        remove_duplicates(session.working)
    with pytest.raises(ValueError):
        resolve_review(session, approved=True)
    respond(session, "remove duplicates")
    assert session.pending
    assert session.stats.duplicates == 1
    assert session.stats.missing == 1
    pd.testing.assert_frame_equal(session.working, session.original)
    resolve_review(session, approved=False)
    pd.testing.assert_frame_equal(session.working, session.original)
    assert not session.pending
    with pytest.raises(ValueError):
        resolve_review(session, approved=True)


def test_approved_removal_is_stable_and_non_destructive(session: Session) -> None:
    before = session.original.copy()
    respond(session, "review repeated rows")
    resolve_review(session, approved=True)
    pd.testing.assert_frame_equal(session.original, before)
    pd.testing.assert_frame_equal(session.working, before.iloc[[0, 2, 3]])
    assert session.stats.rows == 3
    assert session.stats.duplicates == 0
    respond(session, "review duplicates")
    assert not session.pending


def test_chat_cannot_approve_or_replay_sensitive_input(session: Session) -> None:
    respond(session, "duplicates")
    respond(session, "yes approve now private-token")
    assert not session.pending
    assert session.stats.rows == 4
    assert "private-token" not in repr(session)
    assert "amount" not in repr(session)


def test_offline_review_never_calls_sdk(session: Session) -> None:
    with patch("cleaner.provider.OpenAI") as sdk:
        respond(session, "suggest a next step")
        assert "Local suggestion" in session.messages[-1][1]
        respond(session, "What should I do next?", provider=Settings())
        respond(session, "missing values")
        assert "1 missing" in session.messages[-1][1]
        sdk.assert_not_called()
    assert not session.pending
