import json
from unittest.mock import patch

import pandas as pd
import pytest

from cleaner.audit import compare, markdown, report
from cleaner.cleaning import Action, Parameters
from cleaner.planning import commit, prepare
from cleaner.session import Session
from cleaner.validation import DatasetError


def apply(s: Session, op: str, *columns: int) -> None:
    proposal = s.propose(Action(operation=op, columns=columns, reason="private"))
    s.apply(proposal, approved=True)


def test_lineage_rules_and_report_privacy() -> None:
    s = Session(
        pd.DataFrame(
            {
                "a": [None, "private"],
                "private_id": ["001", "002"],
                "private header": ["private", "other"],
            }
        )
    )
    for p in (1, 3):
        s.propose(
            Action(
                operation="allowed",
                columns=(p,),
                reason="private",
                parameters=Parameters(allowed=("other", "private option")),
            )
        )
    apply(s, "drop_columns", 1)
    apply(s, "snake_case")
    data = report(s)
    assert data["constraints"][0]["violations"] is None
    assert data["constraints"][1]["violations"] == 1
    assert data["history"][0]["comparison"]["ids_checked"] == 1
    for text in (json.dumps(data), markdown(data)):
        assert "private" not in text and "001" not in text and "other" not in text
    apply(s, "restore")
    assert report(s)["constraints"][0]["violations"] == 1


def test_batch_rule_results_and_type_change() -> None:
    s = Session(pd.DataFrame({"value": ["1", "3", None]}))
    s.propose(Action(operation="required", columns=(1,), reason="check"))
    commit(s, prepare(s, "sql"), approved=True)
    data = report(s)
    assert data["history"][0]["comparison"]["rules"] == ((1, "required", 1, 0),)
    assert data["history"][1]["comparison"]["types"]
    apply(s, "undo")
    assert report(s)["history"][-1]["comparison"]["new_nulls"] == 1


def test_block_unexpected_changes() -> None:
    s = Session(pd.DataFrame({"id": ["001", "002"], "value": [" a", "b"]}))
    for pos in (0, 1):
        frame = s.working.copy()
        frame.iloc[0, pos] = None if pos else "bad"
        with pytest.raises(DatasetError):
            compare(s, frame, s.stats, s.lineage)
    with (
        patch("cleaner.session.compare", side_effect=RuntimeError("secret")),
        pytest.raises(DatasetError, match="unchanged"),
    ):
        apply(s, "trim", 2)
    assert not s.undo and not s.history
    pd.testing.assert_frame_equal(s.original, s.working)


def test_blocked_conversions_and_retained_rows() -> None:
    s = Session(pd.DataFrame({"id": ["001", "001", "003"], "v": ["bad", "bad", "3"]}))
    s.propose(Action(operation="numeric", columns=(2,), reason="check"))
    apply(s, "deduplicate")
    data = report(s)
    assert data["blocked"][0]["failures"] == 2
    assert data["history"][0]["comparison"]["ids_changed"] == 0
    assert "bad" not in markdown(data)


def test_incompatible_rule_does_not_block_recovery() -> None:
    s = Session(pd.DataFrame({"date": ["2024-01-01", "2024-02-01"]}))
    s.propose(
        Action(operation="minimum", columns=(1,), reason="check", parameters=Parameters(limit=1))
    )
    apply(s, "datetime", 1)
    assert report(s)["constraints"][0]["violations"] is None
    apply(s, "restore")
    assert report(s)["constraints"][0]["violations"] == 2
