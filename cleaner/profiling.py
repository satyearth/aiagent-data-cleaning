"""Exact local counts, conservative type inference and evidence for review."""

import re
from collections.abc import Iterable
from functools import partial
from typing import Literal

import numpy as np
import pandas as pd
from pydantic import Field, NonNegativeInt

from cleaner.cleaning import comparison_keys, duplicate_mask
from cleaner.column_stats import (
    Categories,
    Dates,
    Measurement,
    Numeric,
    category_stats,
    date_stats,
    numeric_stats,
    percent,
)
from cleaner.validation import check_size

DEFAULT_PLACEHOLDERS = ("N/A", "NULL", "Unknown")
_DATE_SHAPE = re.compile(r"\d{1,4}[./-]\d{1,2}[./-]\d{1,4}(?:[ T].*)?")
_PADDED = re.compile(r"0\d+")
_CODE = re.compile(r"(?!\d+[eE]-?\d+$)(?=.*[A-Za-z])(?=.*\d)[A-Za-z0-9_-]{4,64}")


class Column(Measurement):
    position: int
    name: str = Field(repr=False, exclude=True)
    dtype: str
    missing: int
    present: int
    missing_pct: float
    distinct: int
    placeholders: int
    kind: Literal["empty", "identifier", "numerical", "categorical", "date", "unavailable"]
    identifier: str | None = None
    type_conflict: bool = False
    numeric: Numeric | None = None
    categories: Categories | None = None
    dates: Dates | None = None


class Pattern(Measurement):
    positions: tuple[int, ...]
    rows: int


class Finding(Measurement):
    severity: Literal["High", "Medium", "Low"]
    issue: str
    evidence: str
    position: int | None = None


class Profile(Measurement):
    rows: NonNegativeInt
    columns: NonNegativeInt
    missing: NonNegativeInt
    duplicates: NonNegativeInt
    memory_bytes: int = 0
    empty_rows: int = 0
    details: tuple[Column, ...] = Field(default=(), repr=False)
    patterns: tuple[Pattern, ...] = ()
    findings: tuple[Finding, ...] = ()

    @property
    def present(self) -> int:
        return self.rows * self.columns - self.missing

    @property
    def missing_pct(self) -> float:
        return percent(self.missing, self.rows * self.columns)

    @property
    def completeness(self) -> float:
        return percent(self.present, self.rows * self.columns)

    @property
    def empty_columns(self) -> tuple[int, ...]:
        return tuple(c.position for c in self.details if self.rows and not c.present)


def _patterns(mask: np.ndarray) -> tuple[Pattern, ...]:
    """Count the five most frequent nonempty masks in packed form."""
    if not mask.any():
        return ()
    packed = np.ascontiguousarray(np.packbits(mask, axis=1))
    keys = packed.view(np.dtype((np.void, packed.shape[1]))).ravel()
    unique, counts = np.unique(keys, return_counts=True)
    result = []
    for i in np.argsort(-counts)[:6]:
        bits = np.unpackbits(np.frombuffer(unique[i], dtype=np.uint8))
        if bits.any():
            result.append(
                Pattern(
                    positions=tuple(int(p) + 1 for p in np.flatnonzero(bits)), rows=int(counts[i])
                )
            )
    return tuple(result[:5])


def _identifier(words: set[str], sample: list[str], distinct: int, n: int) -> str | None:
    if words & {"zip", "zipcode", "postal", "postcode", "pincode", "postalcode"}:
        return "Postal code"
    if words & {
        "id",
        "identifier",
        "uuid",
        "guid",
        "key",
        "code",
        "sku",
        "ref",
        "isbn",
        "ssn",
        "phone",
        "barcode",
        "customerid",
        "transactionid",
        "productcode",
    } or (
        words & {"account", "order", "customer", "product", "transaction", "invoice"}
        and words & {"number", "no", "num"}
    ):
        if words & {"customer", "customerid", "client"}:
            return "Customer ID"
        if words & {"transaction", "transactionid", "invoice", "order"}:
            return "Transaction ID"
        if words & {"product", "productcode", "sku"}:
            return "Product code"
        return "Identifier"
    if any(_PADDED.fullmatch(v) for v in sample):
        return "Zero-padded code"
    if any(v.isdigit() and len(v) >= 16 for v in sample):
        return "Long integer"
    if n >= 3 and distinct >= n * 0.9 and all(_CODE.fullmatch(v) for v in sample):
        return "Alphanumeric code"
    return None


def _column(series: pd.Series, position: int, missing: int, markers: set[str]) -> Column:
    values = series.dropna() if missing else series
    n = len(values)
    name = str(series.name)
    words = set(re.findall("[a-z]+", re.sub(r"([a-z])([A-Z])", r"\1 \2", name).lower()))
    inferred = pd.api.types.infer_dtype(values)
    mixed = inferred.startswith("mixed") and inferred != "mixed-integer-float"
    text = (
        inferred in {"string", "unicode", "categorical"}
        or mixed
        or (pd.api.types.is_string_dtype(series.dtype) and series.dtype != object)
    )
    keys = comparison_keys(values)
    mixed_keys = keys is not values
    counts = keys.value_counts(sort=False)
    counts = counts[counts > 0]
    distinct = len(counts)
    sample = [str(v).strip() for v in values.iloc[np.linspace(0, n - 1, min(256, n), dtype=int)]]
    placeholders = 0
    if text and markers and distinct:
        for key, freq in counts.items():
            raw = key[1] if mixed_keys and isinstance(key, tuple) else key
            if isinstance(raw, str) and raw.strip().casefold() in markers:
                placeholders += int(freq)
    describe = partial(
        Column,
        position=position,
        name=name,
        dtype=str(series.dtype),
        missing=missing,
        present=n,
        missing_pct=percent(missing, len(series)),
        distinct=distinct,
        placeholders=placeholders,
    )
    identifier = _identifier(words, sample, distinct, n)
    if identifier:
        return describe(kind="identifier", identifier=identifier, type_conflict=mixed)
    date_like = bool(words & {"date", "datetime", "timestamp", "dob", "birthdate"}) or (
        inferred in {"date", "datetime", "datetime64"}
        or (n > 0 and sum(bool(_DATE_SHAPE.fullmatch(v)) for v in sample) >= len(sample) / 2)
    )
    if date_like:
        return describe(kind="date", dates=date_stats(values, missing), type_conflict=mixed)
    numeric = pd.api.types.is_numeric_dtype(series.dtype) and inferred != "boolean"
    if not n and not numeric:
        return describe(kind="empty")
    conflict = mixed
    if inferred != "boolean" and (
        numeric or text or inferred in {"integer", "floating", "decimal", "mixed-integer-float"}
    ):
        # Check unique values so a late padded ID is still caught without rescanning duplicates.
        if text and distinct:
            for key in counts.index:
                value = key[1] if mixed_keys and isinstance(key, tuple) else key
                if isinstance(value, str):
                    digits = value.strip()
                    if (
                        len(digits) > 1
                        and digits.isdigit()
                        and (digits[0] == "0" or len(digits) >= 16)
                    ):
                        reason = "Zero-padded code" if digits[0] == "0" else "Long integer"
                        return describe(kind="identifier", identifier=reason, type_conflict=mixed)
        need_full_parse = numeric or distinct >= n // 2
        if not need_full_parse and distinct:
            uniq_vals = [
                None if isinstance(v, bool) else v
                for key in counts.index
                for v in (key[1] if mixed_keys and isinstance(key, tuple) else key,)
            ]
            uniq_parsed = pd.to_numeric(
                pd.Series(uniq_vals, dtype=object), errors="coerce"
            ).to_numpy(dtype=float, na_value=np.nan)
            valid = int(counts.to_numpy()[~np.isnan(uniq_parsed)].sum())
            need_full_parse = valid >= n / 2
            if not need_full_parse:
                conflict = conflict or valid > 0
        if need_full_parse:
            if mixed:
                values_for_numbers = values.map(lambda v: None if isinstance(v, bool) else v)
            else:
                values_for_numbers = values
            parsed = pd.to_numeric(values_for_numbers, errors="coerce").to_numpy(
                dtype=float, na_value=np.nan
            )
            valid = int((~np.isnan(parsed)).sum())
            if numeric or valid >= n / 2:
                return describe(
                    kind="numerical",
                    numeric=numeric_stats(parsed),
                    type_conflict=mixed or valid < n,
                )
            conflict = conflict or valid > 0
    return describe(
        kind="categorical",
        type_conflict=conflict,
        categories=category_stats(counts, n, mixed_keys),
    )


def _findings(stats: Profile) -> Iterable[Finding]:
    if stats.missing:
        yield Finding(
            severity="High"
            if stats.missing_pct >= 20 or stats.empty_columns or stats.empty_rows
            else "Medium",
            issue="Missing data",
            evidence=f"{stats.missing:,} nulls ({stats.missing_pct:.2f}%), "
            f"{stats.empty_rows:,} empty rows, {len(stats.empty_columns)} empty columns.",
        )
    if stats.duplicates:
        yield Finding(
            severity="Medium",
            issue="Duplicate records",
            evidence=f"{stats.duplicates:,} repeated rows match across all columns.",
        )
    for col in stats.details:
        p = col.position
        if col.kind == "unavailable":
            yield Finding(
                position=p,
                severity="High",
                issue="Incomplete profile",
                evidence="This column could not be measured reliably.",
            )
        if col.placeholders:
            yield Finding(
                position=p,
                severity="Low",
                issue="Possible placeholders",
                evidence=f"{col.placeholders:,} text matches. Verify before treating as missing.",
            )
        if col.type_conflict:
            yield Finding(
                position=p,
                severity="Medium",
                issue="Type inconsistency",
                evidence="Multiple stored types or a mix of numeric and nonnumeric values.",
            )
        if d := col.dates:
            if d.invalid or d.ambiguous:
                yield Finding(
                    position=p,
                    severity="Medium",
                    issue="Date validity",
                    evidence=f"{d.invalid:,} invalid and {d.ambiguous:,} ambiguous dates excluded.",
                )
            if d.mixed:
                yield Finding(
                    position=p,
                    severity="Low",
                    issue="Mixed date formats",
                    evidence=f"{len(d.formats)} distinct calendar formats.",
                )
        if (cat := col.categories) and (cat.whitespace or cat.capitalization):
            yield Finding(
                position=p,
                severity="Low",
                issue="Suspicious formatting",
                evidence=f"{cat.whitespace:,} spacing issues and "
                f"{cat.capitalization:,} groups with case variants.",
            )
        if num := col.numeric:
            if num.invalid or num.infinite:
                yield Finding(
                    position=p,
                    severity="Medium",
                    issue="Invalid numbers",
                    evidence=f"Excluded {num.invalid:,} nonnumeric and {num.infinite:,} infinite.",
                )
            if num.iqr_outliers or num.z_outliers:
                yield Finding(
                    position=p,
                    severity="Low",
                    issue="Potential outliers",
                    evidence=f"IQR flagged {num.iqr_outliers}. Z-score flagged {num.z_outliers}."
                    if num.z_outliers is not None
                    else f"IQR flagged {num.iqr_outliers}. Too few values for Z-score.",
                )


def profile(frame: pd.DataFrame, *, placeholders: Iterable[str] = DEFAULT_PLACEHOLDERS) -> Profile:
    check_size(*frame.shape)
    markers = {value.strip().casefold() for value in placeholders if value.strip()}
    mask = frame.isna().to_numpy(dtype=bool)
    details = []
    for i, (_, series) in enumerate(frame.items()):
        missing = int(mask[:, i].sum())
        try:
            column = _column(series, i + 1, missing, markers)
        except (ValueError, TypeError, ArithmeticError):
            column = Column(
                position=i + 1,
                name=str(series.name),
                dtype=str(series.dtype),
                missing=missing,
                present=len(series) - missing,
                missing_pct=percent(missing, len(series)),
                distinct=0,
                placeholders=0,
                kind="unavailable",
            )
        details.append(column)
    stats = Profile(
        rows=len(frame),
        columns=len(frame.columns),
        missing=int(mask.sum()),
        duplicates=int(duplicate_mask(frame).sum()),
        memory_bytes=int(frame.memory_usage(index=True, deep=True).sum()),
        empty_rows=int(mask.all(axis=1).sum()) if frame.shape[1] else 0,
        details=tuple(details),
        patterns=_patterns(mask),
    )
    return stats.model_copy(update={"findings": tuple(_findings(stats))})
