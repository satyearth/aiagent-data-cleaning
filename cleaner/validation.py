"""Input limits and errors safe to show in chat."""

import pandas as pd

MAX_UPLOAD_MB = 20
MAX_CELLS = 2_000_000
MAX_COLUMNS = 2_000


class DatasetError(ValueError):
    """A user-facing message that never includes source values."""


def check_size(rows: int, columns: int) -> None:
    if columns > MAX_COLUMNS or rows * columns > MAX_CELLS:
        raise DatasetError("Use a smaller table with at most 2,000 columns and 2 million cells.")


def validate_table(frame: pd.DataFrame) -> None:
    check_size(*frame.shape)
    if frame.empty:
        raise DatasetError("Include column headers and at least one data row.")
    if not frame.columns.is_unique or any(
        pd.isna(name) or not str(name).strip() for name in frame.columns
    ):
        raise DatasetError("Give each column a unique, nonblank header.")
