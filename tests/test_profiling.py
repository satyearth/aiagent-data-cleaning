from datetime import date
from unittest.mock import patch

import numpy as np
import pandas as pd
import pytest

from cleaner.agent import resolve_review, respond
from cleaner.config import read_settings
from cleaner.loading import load_dataset
from cleaner.profiling import profile
from cleaner.reporting import tables
from cleaner.session import Session
from cleaner.validation import DatasetError


@pytest.mark.parametrize("shape", [(0, 0), (0, 3), (5, 0)])
def test_empty_tables_have_defined_counts(shape: tuple[int, int]) -> None:
    stats = profile(pd.DataFrame(index=range(shape[0]), columns=range(shape[1])))
    assert (stats.rows, stats.columns) == shape
    assert stats.duplicates == stats.present == stats.empty_rows == stats.missing == 0
    assert not stats.patterns and not stats.empty_columns
    assert stats.completeness == stats.missing_pct == 0


def test_duplicate_labels_are_distinguished_by_position() -> None:
    frame = pd.DataFrame(
        [[True, None], [1, None], [1, None]], columns=["same", "same"], dtype=object
    )
    before = frame.copy()
    stats = profile(frame)
    assert stats.duplicates == 1
    assert stats.empty_columns == (2,)
    assert [c.name for c in stats.details] == ["same", "same"]
    assert [c.position for c in stats.details] == [1, 2]
    assert [c.distinct for c in stats.details] == [2, 0]
    assert stats.memory_bytes == frame.memory_usage(deep=True).sum()
    pd.testing.assert_frame_equal(frame, before)


def test_patterns_and_completeness_span_multiple_bytes() -> None:
    frame = pd.DataFrame(np.zeros((5, 12)))
    frame.iloc[:2, [0, 10]] = np.nan
    frame.iloc[2, :] = np.nan
    stats = profile(frame)
    assert (stats.empty_rows, stats.missing, stats.present) == (1, 16, 44)
    assert stats.completeness == pytest.approx(100 * 44 / 60)
    assert stats.missing_pct == pytest.approx(100 * 16 / 60)
    assert stats.patterns[0].positions == (1, 11)
    assert stats.patterns[0].rows == 2
    assert stats.details[0].missing_pct == 60
    assert stats.details[0].present == 2


def test_pattern_limit() -> None:
    frame = pd.DataFrame(np.eye(8)).replace(1, np.nan)
    assert len(profile(frame).patterns) == 5


def test_placeholder_detection_is_configurable_and_non_destructive(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    frame = pd.DataFrame({"state": ["N/A", " unknown ", "nUll", "NA", "TBD", None]})
    before = frame.copy()
    assert profile(frame).details[0].placeholders == 3
    monkeypatch.setenv("MISSING_PLACEHOLDERS", "TBD,NA")
    stats = profile(frame, placeholders=read_settings().placeholders)
    assert stats.details[0].placeholders == 2
    assert stats.missing == 1 and stats.details[0].distinct == 5
    assert profile(frame, placeholders=()).details[0].placeholders == 0
    pd.testing.assert_frame_equal(frame, before)


def test_numerical_summary_excludes_invalid_and_infinite_text() -> None:
    data = load_dataset("file.csv", b"x\n-2\n0\n2\n2\n3\nbad\ninf\n-inf\n")
    c = profile(data).details[0]
    x = c.numeric
    assert x and c.type_conflict
    assert (x.invalid, x.infinite, x.count, x.distinct) == (1, 2, 5, 4)
    expected = pd.Series([-2.0, 0.0, 2.0, 2.0, 3.0])
    assert (x.mode, x.modes, x.minimum, x.maximum, x.negatives, x.zeros) == (2, 1, -2, 3, 1, 1)
    assert (x.q1, x.median, x.q3, x.iqr) == (0, 2, 2, 2)
    assert x.mean == pytest.approx(expected.mean())
    assert x.std == pytest.approx(expected.std())
    assert x.variance == pytest.approx(expected.var())
    assert x.skewness == pytest.approx(expected.skew())
    assert x.kurtosis == pytest.approx(expected.kurt())
    assert data.at[0, "x"] == "-2"


def test_tied_modes_and_sample_sizes() -> None:
    n = profile(pd.DataFrame({"x": [3, 2, 2, 3]})).details[0].numeric
    assert n and n.modes == 2 and n.mode == 2
    n = profile(pd.DataFrame({"x": [1]})).details[0].numeric
    assert n and n.std is n.mode is n.iqr_outliers is n.z_outliers is None
    n = profile(pd.DataFrame({"x": [np.inf, -np.inf]})).details[0].numeric
    assert n and n.count == 0 and n.infinite == 2 and n.mean is None


def test_constants_and_extremes_are_safe() -> None:
    frame = pd.DataFrame({"constant": [7] * 12, "extreme": [1e308, -1e308] * 6})
    stats = profile(frame)
    n = stats.details[0].numeric
    assert n and n.std == n.iqr_outliers == n.z_outliers == 0
    assert n.skewness is n.kurtosis is None
    extreme = stats.details[1].numeric
    assert extreme and extreme.variance is None and extreme.mean == 0
    assert "NaN" not in stats.model_dump_json()


def test_outlier_counts_use_finite_denominator_and_no_mutation() -> None:
    frame = pd.DataFrame({"reading": [0] * 19 + [100, np.inf, None]})
    before = frame.copy()
    n = profile(frame).details[0].numeric
    assert n and n.count == 20
    assert n.iqr_outliers == n.z_outliers == 1
    assert n.iqr_pct == n.z_pct == 5
    assert n.skewness and n.skewness > 1
    pd.testing.assert_frame_equal(frame, before)


def test_category_frequencies_and_private_reports() -> None:
    frame = pd.DataFrame(
        {"private_field": ["SecretTown", "SecretTown", " secrettown ", "Other", None]}
    )
    stats = profile(frame)
    c = stats.details[0]
    cat = c.categories
    assert cat and c.distinct == 3 and c.missing_pct == 20
    assert cat.top[0].value == "SecretTown"
    assert cat.top[0].count == 2 and cat.top[0].percentage == 50
    assert cat.rare == 2 and cat.whitespace == 1 and cat.capitalization == 1
    for output in (repr(stats), stats.model_dump_json(), str(tables(stats, "categories"))):
        assert "private_field" not in output and "SecretTown" not in output


def test_bounded_category_work() -> None:
    with patch("cleaner.column_stats.FORMAT_LIMIT", 3):
        cat = profile(pd.DataFrame({"v": list("abcdefgh")})).details[0].categories
    assert cat and cat.checked == 3 and len(cat.top) == 5 and cat.rare == 8


def test_dates_exclude_ambiguity_and_invalid_calendar_days() -> None:
    frame = pd.DataFrame(
        {
            "event_date": [
                "2024-02-29",
                "13/04/2024",
                "12/31/2024",
                "02/03/2020",
                "2023-02-29",
                "bad",
                None,
                "2024-05-01T22:00:00Z",
            ]
        }
    )
    d = profile(frame).details[0].dates
    assert d and (d.valid, d.invalid, d.ambiguous, d.missing) == (4, 2, 1, 1)
    assert d.mixed and d.minimum == date(2024, 2, 29) and d.maximum == date(2024, 12, 31)
    d = profile(pd.DataFrame({"when": ["01/02/2024", "02/03/2024"]})).details[0].dates
    assert d and d.ambiguous == 2 and d.minimum is d.maximum is None


def test_datetime_dtype_and_missing_dates() -> None:
    dates = pd.to_datetime(["2024-01-01", None, "2025-01-01"])
    d = profile(pd.DataFrame({"when": dates})).details[0].dates
    assert d and d.valid == 2 and d.missing == 1 and d.maximum == date(2025, 1, 1)


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("customer_id", "Customer ID"),
        ("TransactionID", "Transaction ID"),
        ("productCode", "Product code"),
        ("ZIP", "Postal code"),
        ("other", "Zero-padded code"),
        ("account_number", "Identifier"),
    ],
)
def test_identifiers_never_enter_numeric_profile(name: str, expected: str) -> None:
    frame = pd.DataFrame({name: ["001", "002", "003"]})
    c = profile(frame).details[0]
    assert c.identifier == expected and c.numeric is None
    assert frame[name][0] == "001"


def test_padded_id_outside_inference_sample() -> None:
    frame = pd.DataFrame({"field": ["1"] * 1000})
    frame.iloc[1, 0] = "0008"
    assert profile(frame).details[0].kind == "identifier"


def test_quality_issues_are_evidence_based() -> None:
    df = pd.DataFrame(
        {
            "date": ["bad"] * 5,
            "v": ["a", "a", "A ", "a", None],
            "number": ["1", "1", "2", "100", "bad"],
        }
    )
    stats = profile(df)
    assert {
        "Missing data",
        "Duplicate records",
        "Invalid numbers",
        "Type inconsistency",
        "Date validity",
        "Suspicious formatting",
        "Potential outliers",
    } <= {finding.issue for finding in stats.findings}
    assert all(f.evidence and f.severity in {"High", "Medium", "Low"} for f in stats.findings)


def test_profile_refreshes_only_on_approved_change() -> None:
    session = Session(pd.DataFrame({"v": ["X", "X", "Y"]}), placeholders=("X",))
    before = session.stats
    respond(session, "find duplicates")
    respond(session, "generate data quality report")
    assert not session.pending and session.stats is before
    respond(session, "find duplicates")
    resolve_review(session, approved=True)
    assert before.details[0].placeholders == 2
    assert session.stats.details[0].placeholders == 1
    assert session.stats.rows == 2 and len(session.original) == 3


def test_direct_profile_enforces_limits_before_calculating() -> None:
    with pytest.raises(DatasetError):
        profile(pd.DataFrame(index=range(1001), columns=range(2000)))
