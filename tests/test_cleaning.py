from unittest.mock import patch

import numpy as np
import pandas as pd
import pytest
from pydantic import ValidationError

from cleaner.agent import respond
from cleaner.cleaning import Action, Parameters
from cleaner.session import Session
from cleaner.validation import DatasetError


def action(op: str, columns: tuple[int, ...] = (1,), /, **options: object) -> Action:
    return Action(
        operation=op,
        columns=columns,
        reason="Review synthetic example",
        parameters=Parameters.model_validate(options),
    )


def run(session: Session, change: Action) -> None:
    before = session.working.copy()
    plan = session.propose(change)
    pd.testing.assert_frame_equal(before, session.working)
    assert plan.executable
    session.apply(plan, approved=True)
    assert not session.pending


@pytest.mark.parametrize(
    ("op", "options", "expected"),
    [
        ("mean", {}, 4.0),
        ("median", {}, 2.0),
        ("constant", {"value": 42}, 42.0),
        ("forward_fill", {}, 1.0),
        ("backward_fill", {}, 2.0),
        ("interpolate", {}, 1.5),
    ],
)
def test_fill_preserves_observed_values(op: str, options: dict, expected: float) -> None:
    session = Session(pd.DataFrame({"v": [1.0, None, 2.0, 9.0]}))
    run(session, action(op, **options))
    assert session.working.v.tolist() == [1.0, expected, 2.0, 9.0]
    assert session.stats.missing == 0
    assert pd.isna(session.original.v.iloc[1])
    assert session.history[-1].rows == 1
    assert session.history[-1].affected_mask == bytes([0b01000000])


def test_mode_ties_and_interpolation_boundaries() -> None:
    s = Session(pd.DataFrame({"v": ["cat", "cat", "dog", None]}))
    run(s, action("mode"))
    assert s.working.v.iloc[-1] == "cat"
    s = Session(pd.DataFrame({"v": ["a", "b", None]}))
    for op in ("mode", "mean", "median", "interpolate"):
        with pytest.raises(DatasetError):
            s.propose(action(op))
    s = Session(pd.DataFrame({"v": [None, 1.0, None, 3.0, None]}))
    run(s, action("interpolate"))
    assert s.stats.missing == 2
    assert s.working.v.iloc[2] == 2
    with pytest.raises(DatasetError):
        s.propose(action("constant", value="not numeric"))


def test_csv_numeric_fill_preserves_lexical_values() -> None:
    s = Session(pd.DataFrame({"v": ["1.00", None, "3.00"]}, dtype=object))
    run(s, action("mean"))
    assert s.working.v.tolist() == ["1.00", "2.0", "3.00"]


def test_drops_selected_columns_and_rows_with_missing_data() -> None:
    s = Session(pd.DataFrame({"a": [1, None, 3], "b": [None, 2, 3], "id": ["001", "002", "003"]}))
    run(s, action("drop_rows"))
    assert s.working.id.tolist() == ["001", "003"]
    run(s, action("drop_columns", (2,)))
    assert s.working.columns.tolist() == ["a", "id"]
    assert s.protected == frozenset({2})
    with pytest.raises(DatasetError):
        s.propose(action("integer", (2,)))
    all_null = Session(pd.DataFrame({"v": [None, None]}))
    for op in ("mean", "drop_rows", "drop_columns"):
        with pytest.raises(DatasetError):
            all_null.propose(action(op))


@pytest.mark.parametrize(("keep", "expected"), [("first", [1, 3]), ("last", [2, 3])])
def test_selected_duplicate_keys(keep: str, expected: list[int]) -> None:
    s = Session(pd.DataFrame({"id": ["001", "001", "002"], "value": [1, 2, 3]}))
    assert not s.propose(action("deduplicate", ())).executable
    plan = s.propose(action("deduplicate", keep=keep))
    assert plan.sample == ((2,) if keep == "first" else (1,))
    assert plan.action.estimated_impact == 1
    s.apply(plan, approved=True)
    assert s.working.value.tolist() == expected
    assert len(s.original) == 3


@pytest.mark.parametrize(
    ("op", "text", "expected"),
    [
        ("trim", "  One  Two  ", "One  Two"),
        ("collapse_spaces", "A  B\nC", "A B\nC"),
        ("lower", "Ab", "ab"),
        ("upper", "Ab", "AB"),
        ("title", "hello world", "Hello World"),
        ("unicode_nfc", "e\u0301", "é"),
        ("map_categories", "N", "North"),
        ("empty_to_null", "  ", None),
    ],
)
def test_text_actions(op: str, text: str, expected: str | None) -> None:
    s = Session(pd.DataFrame({"v": [text, None, "other"]}))
    options = {"mapping": {"N": "North"}} if op == "map_categories" else {}
    run(s, action(op, **options))
    if expected is None:
        assert pd.isna(s.working.v.iloc[0])
    else:
        assert s.working.v.iloc[0] == expected
    assert pd.isna(s.working.v.iloc[1])
    assert s.original.v.iloc[0] == text


@pytest.mark.parametrize(
    ("op", "values", "expected", "dtype"),
    [
        ("numeric", ["4", "3.5"], [4.0, 3.5], "Float64"),
        ("integer", ["42", "-4"], [42, -4], "Int64"),
        ("float", ["3.0", "4"], [3.0, 4.0], "Float64"),
        ("boolean", ["Yes", "false"], [True, False], "boolean"),
        ("currency", ["$1,250.25", "-$3.50"], [1250.25, -3.5], "Float64"),
        ("percentage", ["45%", "-1.5%"], [0.45, -0.015], "Float64"),
    ],
)
def test_conversion(op: str, values: list, expected: list, dtype: str) -> None:
    s = Session(pd.DataFrame({"v": [*values, None]}, dtype=object))
    run(s, action(op))
    assert str(s.working.v.dtype) == dtype
    assert s.working.v.iloc[:2].tolist() == expected
    assert s.stats.missing == 1


@pytest.mark.parametrize(
    ("op", "bad"),
    [
        ("integer", "1.2"),
        ("numeric", "NaN"),
        ("float", "-inf"),
        ("boolean", "maybe"),
        ("currency", "$1,00.0"),
        ("percentage", "50"),
        ("datetime", "2023-02-29"),
    ],
)
def test_reject_invalid_conversion_as_a_unit(op: str, bad: str) -> None:
    s = Session(pd.DataFrame({"v": [None, bad]}))
    plan = s.propose(action(op))
    assert plan.failures == 1 and plan.sample == (2,)
    assert s.failures[-1].count == 1 and s.failures[-1].sample == (2,)
    assert not s.pending and not plan.executable
    with pytest.raises(DatasetError):
        s.apply(plan, approved=True)
    pd.testing.assert_frame_equal(s.working, s.original)


def test_ambiguous_dates_require_declared_format() -> None:
    s = Session(pd.DataFrame({"date": ["01/02/2024", "13/02/2024", None]}))
    assert s.propose(action("datetime")).failures == 2
    run(s, action("datetime", date_format="%d/%m/%Y"))
    assert s.working.date.iloc[0] == pd.Timestamp("2024-02-01")
    assert s.stats.missing == 1


@pytest.mark.parametrize(
    ("op", "params", "rows"),
    [
        ("allowed", {"allowed": ("a", "b")}, (4,)),
        ("required", {}, (3, 4)),
        ("unique", {}, (1, 2)),
        ("regex", {"pattern": "[ab]"}, (4,)),
    ],
)
def test_validation_reports_positions_without_mutating(op: str, params: dict, rows: tuple) -> None:
    s = Session(pd.DataFrame({"v": ["a", "a", None, " ", "b"]}))
    plan = s.propose(action(op, **params))
    assert plan.sample == rows and not plan.executable and not s.history
    pd.testing.assert_frame_equal(s.working, s.original)


@pytest.mark.parametrize(("op", "rows"), [("minimum", (1, 3)), ("maximum", (2, 3))])
def test_numeric_rules_flag_malformed(op: str, rows: tuple) -> None:
    s = Session(pd.DataFrame({"v": ["2", "10", "invalid", None]}))
    assert s.propose(action(op, limit=5)).sample == rows


@pytest.mark.parametrize(
    "op", ["cap_iqr", "cap_zscore", "winsorize", "remove_iqr", "remove_zscore"]
)
def test_outliers_only_after_approval(op: str) -> None:
    s = Session(pd.DataFrame({"amount": [10.0] * 19 + [10000.0, None]}))
    plan = s.propose(action(op))
    assert plan.rows == 1 and plan.sample == (20,) and plan.bounds
    assert s.working.amount.iloc[19] == 10000
    s.apply(plan, approved=True)
    if op.startswith("remove"):
        assert len(s.working) == 20
    else:
        assert s.working.amount.iloc[19] == pytest.approx(plan.bounds[1])
    assert s.stats.missing == 1 and s.original.amount.iloc[19] == 10000


def test_rename_collisions_preserve_mapping_and_original() -> None:
    frame = pd.DataFrame([[1, 2, 3, 4]], columns=["first Name", "first-Name", "first Name", "!"])
    s = Session(frame)
    run(s, action("snake_case", ()))
    assert list(s.working) == ["first_name", "first_name_2", "first_name_3", "column_4"]
    assert s.history[-1].names == tuple(zip(frame.columns, s.working.columns, strict=True))
    assert not frame.columns.is_unique


@pytest.mark.parametrize("op", ["mean", "forward_fill", "lower", "integer", "boolean", "cap_iqr"])
def test_identifiers_are_immutable(op: str) -> None:
    s = Session(pd.DataFrame({"customer_id": ["001", None, "003"]}))
    with pytest.raises(DatasetError, match="Identifier"):
        s.propose(action(op))
    assert not s.pending


def test_reject_unsupported_actions_and_invalid_targets() -> None:
    for op, params in [
        ("eval", {}),
        ("trim", {"keep": "last"}),
        ("integer", {"anything": "x"}),
        ("maximum", {"limit": "12"}),
        ("constant", {}),
        ("winsorize", {"upper": 0.0}),
    ]:
        with pytest.raises(ValidationError):
            action(op, **params)
    with pytest.raises(ValidationError):
        Action(operation="drop_rows", reason="unsafe", approval_required=False)
    s = Session(pd.DataFrame({"v": [1, 2]}))
    with pytest.raises(DatasetError):
        s.propose(action("trim", (2,)))


def test_rejection_replay_and_rollback_are_atomic() -> None:
    s = Session(pd.DataFrame({"v": [" x ", "y"]}))
    plan = s.propose(action("trim"))
    with pytest.raises(PermissionError):
        s.apply(plan)
    replacement = s.propose(action("upper"))
    with pytest.raises(DatasetError):
        s.apply(plan, approved=True)
    with (
        patch("cleaner.session.profile", side_effect=RuntimeError("sensitive")),
        pytest.raises(DatasetError, match="unchanged") as exc,
    ):
        s.apply(replacement, approved=True)
    assert "sensitive" not in str(exc.value)
    assert not s.history and not s.pending and not s.undo
    pd.testing.assert_frame_equal(s.original, s.working)
    run(s, action("trim"))
    with pytest.raises(DatasetError):
        s.apply(plan, approved=True)


def test_undo_and_restore_require_separate_approvals_and_bound_memory() -> None:
    s = Session(pd.DataFrame({"v": [" a ", " b "]}))
    run(s, action("trim"))
    run(s, action("upper"))
    respond(s, "Undo last cleaning")
    assert s.pending and s.working.v.iloc[0] == "A"
    s.apply(s.pending, approved=True)
    assert s.working.v.iloc[0] == "a"
    run(s, action("restore", ()))
    pd.testing.assert_frame_equal(s.working, s.original)
    with patch("cleaner.session.MAX_UNDO_BYTES", 1), patch("cleaner.session.MAX_HISTORY", 2):
        run(s, action("upper"))
    assert not s.undo and len(s.history) == 2


def test_two_million_cell_transaction() -> None:
    s = Session(pd.DataFrame(np.ones((100_000, 20))))
    run(s, action("deduplicate", ()))
    assert s.stats.rows == 1 and s.original.shape == (100_000, 20)
    run(s, action("undo", ()))
    pd.testing.assert_frame_equal(s.original, s.working)


def test_reject_silent_unit_and_time_precision_changes() -> None:
    s = Session(pd.DataFrame({"amount": ["$1.25", "€2.50"]}))
    with pytest.raises(DatasetError, match="currency"):
        s.propose(action("currency"))
    s = Session(pd.DataFrame({"date": ["2025-02-01T12:13:14.123456789"]}))
    assert s.propose(action("datetime")).failures == 1


def test_incompatible_approval_and_failure_never_change_data() -> None:
    s = Session(pd.DataFrame({"v": ["x", "x", None]}))
    plan = s.propose(action("mode"))
    other = Session(s.original.copy())
    with pytest.raises(DatasetError):
        other.apply(plan, approved=True)
    assert not s.propose(action("integer")).executable
    with pytest.raises(DatasetError):
        s.apply(plan, approved=True)
    assert not s.pending
    pd.testing.assert_frame_equal(s.working, s.original)


@pytest.mark.parametrize(
    ("prompt", "panel"),
    [
        ("Clean missing values", "Missing values"),
        ("Standardize text", "Text"),
        ("Convert data types", "Convert"),
        ("Fix inconsistent categories", "Mapping"),
        ("Detect invalid values", "Validate"),
        ("Handle outliers", "Outliers"),
        ("Export cleaned dataset", "Export"),
        ("Standardize column names", "Headers"),
        ("Find duplicates using selected columns", "Duplicates"),
    ],
)
def test_cleaning_routes_are_local(prompt: str, panel: str) -> None:
    from cleaner.config import Settings

    s = Session(pd.DataFrame({"v": ["one", "two"]}))
    with patch("cleaner.agent.request_advice") as mock:
        respond(s, prompt, provider=Settings())
        mock.assert_not_called()
    assert s.panel == panel and s.revision == 0 and not s.pending
