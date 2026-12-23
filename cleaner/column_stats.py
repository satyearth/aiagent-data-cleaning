"""Local column measurements. No source cell is rewritten during inference."""

import re
from datetime import date, datetime
from math import isfinite

import numpy as np
import pandas as pd
from pydantic import BaseModel, ConfigDict, Field

FORMAT_LIMIT = 50_000


class Measurement(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", allow_inf_nan=False)


class Numeric(Measurement):
    count: int
    invalid: int
    infinite: int
    distinct: int
    zeros: int
    negatives: int
    mean: float | None = None
    median: float | None = None
    mode: float | None = None
    modes: int = 0
    minimum: float | None = None
    maximum: float | None = None
    std: float | None = None
    variance: float | None = None
    q1: float | None = None
    q3: float | None = None
    iqr: float | None = None
    skewness: float | None = None
    kurtosis: float | None = None
    iqr_outliers: int | None = None
    iqr_pct: float | None = None
    z_outliers: int | None = None
    z_pct: float | None = None


def percent(part: int, total: int) -> float:
    return 100 * part / total if total else 0.0


def _finite(value: float) -> float | None:
    return float(value) if isfinite(value) else None


def numeric_stats(parsed: np.ndarray) -> Numeric:
    """Use finite observations only. Scale extreme data before computing moments."""
    values = parsed[np.isfinite(parsed)]
    n = len(values)
    unique, counts = np.unique(values, return_counts=True)
    basic = dict(
        count=n,
        invalid=int(np.isnan(parsed).sum()),
        infinite=int(np.isinf(parsed).sum()),
        distinct=len(unique),
        zeros=int((values == 0).sum()),
        negatives=int((values < 0).sum()),
    )
    if not n:
        return Numeric(**basic)
    modes = unique[counts == counts.max()] if counts.max() > 1 else unique[:0]
    scale = max(abs(float(unique[0])), abs(float(unique[-1]))) or 1.0
    # Ordinary inputs retain their original precision, including exact IQR fences.
    if 1e-50 < scale < 1e50:
        scale = 1.0
    x = values if scale == 1.0 else values / scale
    q1, median, q3 = np.quantile(x, [0.25, 0.5, 0.75])
    spread = q3 - q1
    mean = float(x.mean())
    std = float(x.std(ddof=1)) if n > 1 else None
    if len(unique) == 1:
        # Repeated decimals such as 0.1 can give a tiny nonzero sample deviation.
        mean = float(x[0])
        std = 0.0 if n > 1 else None
    iqr_count = z_count = None
    if n >= 4:
        iqr_count = int(((x < q1 - 1.5 * spread) | (x > q3 + 1.5 * spread)).sum())
    skew = kurtosis = None
    if n >= 10:
        z_count = 0
    if std and len(unique) > 1:
        z = (x - mean) / std
        if n >= 10:
            z_count = int((np.abs(z) > 3).sum())
        if n >= 3:
            skew = n * float((z**3).sum()) / ((n - 1) * (n - 2))
        if n >= 4:
            fourth = n * (n + 1) * float((z**4).sum()) / (n - 1)
            kurtosis = (fourth - 3 * (n - 1) ** 2) / ((n - 2) * (n - 3))
    real_std = std * scale if std is not None else None
    return Numeric(
        **basic,
        mean=_finite(mean * scale),
        median=float(median) * scale,
        minimum=float(unique[0]),
        maximum=float(unique[-1]),
        mode=float(modes[0]) if len(modes) else None,
        modes=len(modes),
        std=_finite(real_std) if real_std is not None else None,
        variance=_finite(real_std * real_std) if real_std is not None else None,
        q1=float(q1) * scale,
        q3=float(q3) * scale,
        iqr=_finite(float(spread) * scale),
        skewness=skew,
        kurtosis=kurtosis,
        iqr_outliers=iqr_count,
        iqr_pct=percent(iqr_count, n) if iqr_count is not None else None,
        z_outliers=z_count,
        z_pct=percent(z_count, n) if z_count is not None else None,
    )


class Frequency(Measurement):
    # Only the local Python caller can inspect the actual category.
    value: object = Field(exclude=True, repr=False)
    count: int
    percentage: float


class Categories(Measurement):
    top: tuple[Frequency, ...]
    rare: int
    whitespace: int
    capitalization: int
    checked: int


def category_stats(counts: pd.Series, total: int, mixed: bool) -> Categories:
    def original(key: object) -> object:
        return key[1] if mixed and isinstance(key, tuple) else key

    top = tuple(
        Frequency(value=original(key), count=int(n), percentage=percent(int(n), total))
        for key, n in counts.nlargest(5).items()
    )
    spellings: dict[str, str] = {}
    variants: set[str] = set()
    whitespace = 0
    for key, n in counts.iloc[:FORMAT_LIMIT].items():
        value = original(key)
        if isinstance(value, str):
            stripped = " ".join(value.split())
            if stripped != value or not stripped:
                whitespace += int(n)
            folded = stripped.casefold()
            if spellings.setdefault(folded, stripped) != stripped:
                variants.add(folded)
    return Categories(
        top=top,
        rare=int(((counts == 1) | (counts < total * 0.01)).sum()),
        whitespace=whitespace,
        capitalization=len(variants),
        checked=min(len(counts), FORMAT_LIMIT),
    )


class Dates(Measurement):
    valid: int
    invalid: int
    ambiguous: int
    missing: int
    minimum: date | None
    maximum: date | None
    formats: tuple[str, ...]

    @property
    def mixed(self) -> bool:
        return len(self.formats) > 1


_DATE = re.compile(r"(\d{1,4})([./-])(\d{1,2})\2(\d{1,4})")


def _calendar(value: object) -> tuple[date | None, str]:
    if isinstance(value, datetime):
        return value.date(), "timestamp"
    if isinstance(value, date):
        return value, "date"
    text = str(value).strip()
    if len(text) > 64:
        raise ValueError
    if len(text) > 10 and text[10] in ("T", " ") and text[4] == "-" and text[7] == "-":
        return datetime.fromisoformat(text).date(), "ISO timestamp"
    match = _DATE.fullmatch(text)
    if not match:
        raise ValueError
    first, sep, middle, last = match.groups()
    a, b, c = int(first), int(middle), int(last)
    if len(first) == 4:
        return date(a, b, c), sep.join("YMD")
    if len(last) != 4:
        raise ValueError
    if 1 <= a <= 12 and 1 <= b <= 12:
        if not c:
            raise ValueError
        if a != b:
            return None, "ambiguous"
        return date(c, a, b), f"D{sep}M or M{sep}D"
    if a > 12:
        return date(c, b, a), sep.join("DMY")
    return date(c, a, b), sep.join("MDY")


def date_stats(values: pd.Series, missing: int) -> Dates:
    formats: set[str] = set()
    valid = invalid = ambiguous = 0
    first = last = None
    for value, n in values.value_counts(sort=False).items():
        if n == 0:
            continue
        try:
            day, shape = _calendar(value)
        except (ValueError, OverflowError):
            invalid += int(n)
            continue
        if day is None:
            ambiguous += int(n)
            continue
        valid += int(n)
        formats.add(shape)
        first = day if first is None else min(day, first)
        last = day if last is None else max(day, last)
    return Dates(
        valid=valid,
        invalid=invalid,
        ambiguous=ambiguous,
        missing=missing,
        minimum=first,
        maximum=last,
        formats=tuple(sorted(formats)),
    )
