"""Only explicit user approval can authorize a change to a working copy."""

import re
from typing import Literal, Self

import pandas as pd
from pydantic import BaseModel, ConfigDict, Field, model_validator


def comparison_keys(column: pd.Series) -> pd.Series:
    """Compare mixed cells by type too, so true and 1 cannot collapse into one row."""
    if column.dtype == object and pd.api.types.infer_dtype(column).startswith("mixed"):
        return column.map(lambda value: (type(value), value), na_action="ignore")
    return column


def duplicate_mask(frame: pd.DataFrame, keep: Literal["first", "last"] = "first") -> pd.Series:
    if frame.empty:
        return pd.Series(False, index=frame.index)
    comparable = frame.copy(deep=False)
    comparable.columns = pd.RangeIndex(frame.shape[1])
    for name, column in comparable.items():
        keys = comparison_keys(column)
        if keys is not column:
            comparable[name] = keys
    return comparable.duplicated(keep=keep)


def remove_duplicates(frame: pd.DataFrame, *, approved: bool = False) -> pd.DataFrame:
    if approved is not True:
        raise PermissionError("Approve duplicate removal first.")
    return frame.loc[~duplicate_mask(frame)].copy()


# Only these operations and their declared options can reach the executor.
GROUPS = {
    "Missing values": (
        "mean",
        "median",
        "mode",
        "constant",
        "forward_fill",
        "backward_fill",
        "interpolate",
        "drop_rows",
        "drop_columns",
    ),
    "Duplicates": ("deduplicate",),
    "Text": (
        "trim",
        "collapse_spaces",
        "lower",
        "upper",
        "title",
        "unicode_nfc",
        "empty_to_null",
        "map_categories",
    ),
    "Convert": ("numeric", "integer", "float", "boolean", "datetime", "currency", "percentage"),
    "Validate": ("required", "unique", "allowed", "minimum", "maximum", "regex"),
    "Outliers": ("cap_iqr", "cap_zscore", "winsorize", "remove_iqr", "remove_zscore"),
    "Headers": ("snake_case",),
    "History": ("undo", "restore"),
}
REGISTRY = {op: group for group, ops in GROUPS.items() for op in ops}
OPTIONS = {
    "constant": {"value"},
    "deduplicate": {"keep"},
    "map_categories": {"mapping"},
    "datetime": {"date_format"},
    "allowed": {"allowed"},
    "minimum": {"limit"},
    "maximum": {"limit"},
    "regex": {"pattern"},
    "winsorize": {"lower", "upper"},
}
type Scalar = str | int | float | bool


class StrictModel(BaseModel):
    model_config = ConfigDict(
        frozen=True, extra="forbid", strict=True, allow_inf_nan=False, hide_input_in_errors=True
    )


class Parameters(StrictModel):
    keep: Literal["first", "last"] = "first"
    value: Scalar | None = None
    mapping: dict[str, str] = Field(default_factory=dict, max_length=500)
    date_format: str = Field(default="", max_length=64)
    allowed: tuple[Scalar, ...] = Field(default=(), max_length=500)
    limit: float | None = None
    pattern: str = Field(default="", max_length=256)
    lower: float = Field(default=0.01, ge=0, lt=1)
    upper: float = Field(default=0.99, gt=0, le=1)


class Action(StrictModel):
    operation: str
    columns: tuple[int, ...] = ()
    parameters: Parameters = Field(default_factory=Parameters, repr=False)
    reason: str = Field(min_length=1, max_length=240, repr=False)
    approval_required: bool = True
    estimated_impact: int = Field(default=0, ge=0)

    @model_validator(mode="after")
    def check_action(self) -> Self:
        op, p = self.operation, self.parameters
        if op not in REGISTRY or not self.reason.strip() or not self.approval_required:
            raise ValueError("Unknown operation, missing reason or disabled approval.")
        if p.model_fields_set - OPTIONS.get(op, set()):
            raise ValueError("Unexpected operation parameters.")
        if len(set(self.columns)) != len(self.columns) or any(i < 1 for i in self.columns):
            raise ValueError("Use distinct positive column positions.")
        if op in {"undo", "restore", "snake_case"}:
            if self.columns:
                raise ValueError("This operation applies to the table.")
        elif op not in {"deduplicate", "drop_rows", "drop_columns"} and len(self.columns) != 1:
            raise ValueError("Select one column.")
        if (
            op == "constant"
            and p.value is None
            or op == "map_categories"
            and not p.mapping
            or op == "allowed"
            and not p.allowed
            or op in {"minimum", "maximum"}
            and p.limit is None
            or op == "regex"
            and not p.pattern
            or p.lower >= p.upper
        ):
            raise ValueError("Missing or incompatible parameters.")
        if p.date_format and not all(token in p.date_format for token in ("%Y", "%m", "%d")):
            raise ValueError("Use a full year, month and day format.")
        return self


def standard_names(headers: pd.Index) -> tuple[str, ...]:
    used: set[str] = set()
    names = []
    for i, raw in enumerate(headers, 1):
        separated = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", str(raw).strip())
        base = re.sub(r"[\W_]+", "_", separated.lower()).strip("_") or f"column_{i}"
        name = base
        suffix = 2
        while name in used:
            name = f"{base}_{suffix}"
            suffix += 1
        used.add(name)
        names.append(name)
    return tuple(names)
