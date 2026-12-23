"""Build isolated candidates and position-only previews. Never mutate source data."""

import re
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal, InvalidOperation
from math import isfinite

import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.compute as pc

from cleaner.cleaning import REGISTRY, Action, comparison_keys, duplicate_mask, standard_names
from cleaner.profiling import Column, Profile
from cleaner.validation import DatasetError, validate_table

SAMPLE_SIZE = 8
MAX_TEXT_BYTES = 128 * 1024**2
NUMBER = re.compile(r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?")
MONEY = re.compile(r"([+-]?)[\$€£₹¥]?((?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?)")
BOOLEANS = {"true": True, "yes": True, "1": True, "false": False, "no": False, "0": False}


@dataclass(repr=False)
class Candidate:
    frame: pd.DataFrame
    rows: int
    sample: tuple[int, ...]
    positions: tuple[int, ...]
    failures: int = 0
    names: tuple[tuple[object, str], ...] = field(default=(), repr=False)
    bounds: tuple[float, float] | None = None
    affected_mask: bytes = b""


def _result(
    frame: pd.DataFrame, mask: np.ndarray, positions: tuple[int, ...], *, failed: bool = False
) -> Candidate:
    n = int(np.count_nonzero(mask))
    sample = tuple(int(i) + 1 for i in np.flatnonzero(mask)[:SAMPLE_SIZE])
    return Candidate(
        frame, n, sample, positions, n if failed else 0, affected_mask=np.packbits(mask).tobytes()
    )


def _number(value: object, operation: str) -> int | float:
    if isinstance(value, (bool, np.bool_)):
        raise ValueError
    text = str(value).strip()
    if len(text) > 128:
        raise ValueError
    if operation == "currency":
        match = MONEY.fullmatch(text)
        if not match:
            raise ValueError
        text = match[1] + match[2].replace(",", "")
    if operation == "percentage":
        if not text.endswith("%"):
            raise ValueError
        text = text[:-1].strip()
    if not NUMBER.fullmatch(text):
        raise ValueError
    number = Decimal(text)
    if operation == "percentage":
        number = number.scaleb(-2)
    if operation == "integer" or (operation == "numeric" and number == number.to_integral_value()):
        if number != number.to_integral_value() or not -(2**63) <= number < 2**63:
            raise ValueError
        return int(number)
    converted = float(number)
    if not isfinite(converted) or Decimal(str(converted)) != number:
        raise ValueError
    return converted


def _datetime(value: object, fmt: str) -> datetime:
    if isinstance(value, datetime):
        return value
    text = str(value).strip()
    if len(text) > 128:
        raise ValueError
    if fmt:
        return datetime.strptime(text, fmt)
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}(?:[ T].+)?", text):
        raise ValueError
    if re.search(r"[.,]\d{7,}", text):
        # datetime.fromisoformat would silently truncate sub-microsecond digits.
        raise ValueError
    return datetime.fromisoformat(text)


def _convert(s: pd.Series, action: Action) -> tuple[pd.Series, np.ndarray]:
    op = action.operation
    missing = s.isna().to_numpy()
    failed = np.zeros(len(s), dtype=bool)
    currencies: set[str] = set()
    values: list[object] = []
    for i, value in enumerate(s):
        if missing[i]:
            values.append(None)
            continue
        try:
            if op == "datetime":
                item = _datetime(value, action.parameters.date_format)
            elif op == "boolean":
                item = BOOLEANS[str(value).strip().casefold()]
            else:
                item = _number(value, op)
                if op == "currency":
                    currencies.update(set(str(value)) & set("$€£₹¥"))
            values.append(item)
        except (ValueError, OverflowError, KeyError, InvalidOperation):
            failed[i] = True
            values.append(None)
    if len(currencies) > 1:
        raise DatasetError("Multiple currency symbols found. Resolve the units before parsing.")
    if failed.any():
        return s, failed
    if op == "datetime":
        try:
            result = pd.Series(pd.to_datetime(values, errors="raise"), index=s.index)
        except (ValueError, TypeError, OverflowError):
            # The individual dates parsed but cannot share a uniform datetime dtype.
            return s, ~missing
    elif op == "boolean":
        result = pd.Series(values, index=s.index, dtype="boolean")
    else:
        integral = op == "integer" or (
            op == "numeric" and all(x is None or isinstance(x, int) for x in values)
        )
        result = pd.Series(values, index=s.index, dtype="Int64" if integral else "Float64")
        if not integral:
            failed = np.array(
                [isinstance(x, int) and int(float(x)) != x for x in values], dtype=bool
            )
    if not np.array_equal(result.isna().to_numpy(), missing):
        raise DatasetError("The conversion would introduce new nulls.")
    return result, failed


def _numbers(s: pd.Series) -> np.ndarray:
    if pd.api.types.infer_dtype(s) in {"boolean", "datetime", "datetime64", "date", "timedelta"}:
        raise DatasetError("Choose a numerical column.")
    numbers = pd.to_numeric(s, errors="coerce").to_numpy(dtype=float, na_value=np.nan)
    if ((~np.isfinite(numbers)) & s.notna().to_numpy()).any():
        raise DatasetError("Resolve invalid or infinite values before numerical cleaning.")
    return numbers


def _replace(s: pd.Series, mask: np.ndarray, values: object) -> pd.Series:
    """Patch only selected cells. Do not coerce existing CSV text or large integers."""
    items = s.to_numpy(dtype=object, copy=True)
    items[mask] = values
    inferred = pd.api.types.infer_dtype(s)
    if inferred in {"string", "unicode"}:
        for i in np.flatnonzero(mask):
            if items[i] is not None:
                items[i] = str(items[i])
    result = pd.Series(items, index=s.index, dtype=object)
    if s.dtype == object:
        return result
    try:
        cast = result.astype(s.dtype)
        if not ((cast.astype(object) == result) | (cast.isna() & result.isna())).all():
            return result
        return cast
    except (TypeError, OverflowError, ValueError):
        return result


def _impute(s: pd.Series, action: Action, col: Column) -> pd.Series:
    op = action.operation
    mask = s.isna().to_numpy()
    if not mask.any():
        return s
    if col.type_conflict or col.kind == "unavailable":
        raise DatasetError("Resolve mixed types before filling this column.")
    if op == "constant":
        value = action.parameters.value
        if isinstance(value, str) and len(value.encode()) * int(mask.sum()) > MAX_TEXT_BYTES:
            raise DatasetError("Replacement text would exceed the in-memory limit.")
        kind = pd.api.types.infer_dtype(s)
        if col.kind == "numerical" or pd.api.types.is_numeric_dtype(s.dtype) and kind != "boolean":
            if not isinstance(value, (int, float)) or isinstance(value, bool):
                raise DatasetError("Use a numeric constant.")
        elif kind == "boolean" or pd.api.types.is_bool_dtype(s.dtype):
            if type(value) is not bool:
                raise DatasetError("Use true or false.")
        elif col.kind == "date":
            raise DatasetError("For dates, choose an observed value with mode or directional fill.")
        elif not isinstance(value, str) and kind != "empty":
            raise DatasetError("Use a text constant.")
        return _replace(s, mask, value)
    if s.count() == 0:
        raise DatasetError("No populated cells are available for this method.")
    if op == "mode":
        counts = s.value_counts()
        if (counts == counts.max()).sum() != 1:
            raise DatasetError("There is no single most frequent value. Choose a constant.")
        return _replace(s, mask, counts.index[0])
    if op == "forward_fill":
        return s.ffill()
    if op == "backward_fill":
        return s.bfill()
    if col.kind != "numerical":
        raise DatasetError("Choose a numerical column.")
    x = _numbers(s)
    if op == "interpolate":
        filled = pd.Series(x).interpolate(limit_area="inside").to_numpy()
        mask = mask & ~np.isnan(filled)
        if not np.isfinite(filled[mask]).all():
            raise DatasetError("Interpolation exceeds the numerical range.")
        return _replace(s, mask, filled[mask])
    value = (
        col.numeric.mean
        if op == "mean" and col.numeric
        else (col.numeric.median if col.numeric else None)
    )
    if value is None:
        raise DatasetError("No finite replacement is available.")
    return _replace(s, mask, value)


def _text(s: pd.Series, action: Action) -> pd.Series:
    if pd.api.types.infer_dtype(s) not in {"string", "unicode", "empty"} and not (
        pd.api.types.is_string_dtype(s.dtype) and s.dtype != object
    ):
        raise DatasetError("Choose a text-only column.")
    mapping = action.parameters.mapping
    if mapping and max(len(v.encode()) for v in mapping.values()) * len(s) > MAX_TEXT_BYTES:
        counts = s.value_counts(sort=False)
        if (
            sum(len(v.encode()) * int(counts.get(k, 0)) for k, v in mapping.items())
            > MAX_TEXT_BYTES
        ):
            raise DatasetError("Replacement text would exceed the in-memory limit.")
    operations: dict[str, Callable[[str], str | None]] = {
        "trim": str.strip,
        "collapse_spaces": lambda x: re.sub(r"[ \t]{2,}", " ", x),
        "lower": str.lower,
        "upper": str.upper,
        "title": str.title,
        "unicode_nfc": lambda x: unicodedata.normalize("NFC", x),
        "empty_to_null": lambda x: x if x.strip() else None,
        "map_categories": lambda x: mapping.get(x, x),
    }
    return s.map(operations[action.operation], na_action="ignore")


def _invalid(s: pd.Series, action: Action) -> np.ndarray:
    op, p = action.operation, action.parameters
    present = s.notna()
    if op == "required":
        return (s.isna() | s.map(lambda v: isinstance(v, str) and not v.strip())).to_numpy(bool)
    if op == "unique":
        bad = comparison_keys(s).duplicated(keep=False)
    elif op == "allowed":
        allowed = {(type(v), v) for v in p.allowed}
        bad = ~s.map(lambda x: (type(x), x) in allowed)
    elif op == "regex":
        # Arrow's RE2 engine avoids unbounded regex backtracking.
        strings = pa.array(s.astype("string"), type=pa.string())
        ok = pc.call_function(
            "match_substring_regex",
            [strings],
            options=pc.MatchSubstringOptions(r"\A(?:" + p.pattern + r")\z"),
        )
        bad = pd.Series(~ok.fill_null(False).to_numpy(zero_copy_only=False), index=s.index)
    else:
        if pd.api.types.infer_dtype(s) in {
            "boolean",
            "datetime",
            "datetime64",
            "date",
            "timedelta",
        }:
            raise DatasetError("Choose a numerical column for a range constraint.")
        numbers = pd.to_numeric(s, errors="coerce").to_numpy(dtype=float, na_value=np.nan)
        if p.limit is None:
            raise DatasetError("A numeric limit is required.")
        outside = numbers < p.limit if op == "minimum" else numbers > p.limit
        bad = pd.Series(outside | ~np.isfinite(numbers), index=s.index)
    return (bad & present).to_numpy(bool)


def _bounds(x: np.ndarray, col: Column, action: Action) -> tuple[float, float]:
    n = col.numeric
    if not n or n.count < 4:
        raise DatasetError("Outlier handling requires at least four finite values.")
    if action.operation == "winsorize":
        lo, hi = np.nanquantile(x, [action.parameters.lower, action.parameters.upper])
    elif action.operation.endswith("iqr"):
        if n.iqr is None or n.q1 is None or n.q3 is None:
            raise DatasetError("IQR bounds are unavailable.")
        lo, hi = n.q1 - 1.5 * n.iqr, n.q3 + 1.5 * n.iqr
    else:
        if n.count < 10 or n.mean is None or n.std is None:
            raise DatasetError("Z-score requires at least ten finite observations.")
        lo, hi = n.mean - 3 * n.std, n.mean + 3 * n.std
    if not isfinite(lo) or not isfinite(hi):
        raise DatasetError("Outlier bounds are not finite.")
    return float(lo), float(hi)


def candidate(
    frame: pd.DataFrame, stats: Profile, action: Action, protected: frozenset[int]
) -> Candidate:
    """Run a single verified operation without modifying the supplied frame."""
    op = action.operation
    group = REGISTRY[op]
    positions = action.columns or tuple(range(1, frame.shape[1] + 1))
    if not positions or max(positions) > frame.shape[1]:
        raise DatasetError("Choose an existing column position.")
    idx = [p - 1 for p in positions]
    if op == "snake_case":
        result = frame.copy(deep=False)
        result.columns = pd.Index(standard_names(frame.columns))
        names = tuple(zip(frame.columns, result.columns, strict=True))
        changed = tuple(i for i, (a, b) in enumerate(names, 1) if a != b)
        return Candidate(result, 0, (), changed, names=names)
    if op == "drop_columns":
        dropped = tuple(p for p in positions if stats.details[p - 1].missing)
        result = frame.iloc[:, [i for i in range(frame.shape[1]) if i + 1 not in dropped]]
        return Candidate(result, len(frame) if dropped else 0, (), dropped)
    if op in {"drop_rows", "deduplicate"}:
        selected = frame.iloc[:, idx] if action.columns else frame
        mask = (
            selected.isna().any(axis=1)
            if op == "drop_rows"
            else duplicate_mask(selected, action.parameters.keep)
        ).to_numpy(bool)
        return _result(frame.iloc[~mask], mask, positions)
    i = idx[0]
    s = frame.iloc[:, i]
    col = stats.details[i]
    if group == "Validate":
        return _result(frame, _invalid(s, action), positions)
    if positions[0] in protected or col.identifier:
        raise DatasetError("Identifier values are protected. Select another column.")
    bounds = None
    if group == "Convert":
        updated, failed = _convert(s, action)
        if failed.any():
            return _result(frame, failed, positions, failed=True)
        changed = (
            s.notna().to_numpy()
            if s.dtype != updated.dtype
            else ~s.eq(updated).fillna(True).to_numpy(bool)
        )
    elif group == "Outliers":
        numbers = _numbers(s)
        bounds = _bounds(numbers, col, action)
        lo, hi = bounds
        changed = (numbers < lo) | (numbers > hi)
        if op.startswith("remove"):
            result = _result(frame.iloc[~changed], changed, positions)
            result.bounds = bounds
            return result
        updated = _replace(s, changed, np.clip(numbers[changed], lo, hi))
    elif group == "Missing values":
        updated = _impute(s, action, col)
        changed = (s.isna() & updated.notna()).to_numpy()
    elif group == "Text":
        updated = _text(s, action)
        changed = (
            (s.isna() != updated.isna()) | (s.notna() & ~s.eq(updated).fillna(False))
        ).to_numpy(bool)
    else:
        raise DatasetError("This operation requires a history entry.")
    result = frame.copy(deep=False)
    result.isetitem(i, updated)
    if op != "empty_to_null" and (s.notna() & updated.isna()).any():
        raise DatasetError("The proposed change would lose populated cells.")
    validate_table(result)
    preview = _result(result, changed, positions)
    preview.bounds = bounds
    return preview
