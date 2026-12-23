"""In-memory downloads with fixed filenames, size limits and literal spreadsheet text."""

import csv
import json
import math
import re
from datetime import date, datetime, time
from decimal import Decimal
from io import BytesIO, TextIOWrapper

import numpy as np
import pandas as pd
import xlsxwriter

from cleaner.validation import MAX_UPLOAD_MB, DatasetError, validate_table

FORMATS = {
    "csv": "text/csv",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "json": "application/json",
    "parquet": "application/vnd.apache.parquet",
}
MAX_BYTES = MAX_UPLOAD_MB * 1024**2
MAX_FRAME_BYTES = 128 * 1024**2
MAX_EXCEL_CELLS = 200_000
DANGEROUS = re.compile(r"^[\s\x00-\x1f\ufeff\u200b]*[=+\-@＝＋－＠]|^[\r\n\t]")


class _Buffer(BytesIO):
    def write(self, data) -> int:
        if self.tell() + len(data) > MAX_BYTES:
            raise DatasetError("The download exceeds 20 MB. Try Parquet or a smaller dataset.")
        return super().write(data)


def _scalar(value: object) -> object:
    if pd.isna(value):
        return None
    if isinstance(value, np.generic):
        value = value.item()
    if isinstance(value, float) and not math.isfinite(value):
        raise DatasetError("Resolve infinite numbers or use Parquet.")
    if isinstance(value, (datetime, date, time)):
        return value.isoformat()
    if not isinstance(value, (str, int, float, bool, Decimal)):
        raise DatasetError("Unsupported value type. Try Parquet.")
    return value


def _safe_csv(value: object) -> object:
    value = _scalar(value)
    if isinstance(value, str) and DANGEROUS.search(value):
        return "'" + value
    return value


def _csv(frame: pd.DataFrame, headers: list[str], buffer: _Buffer) -> None:
    wrapper = TextIOWrapper(buffer, encoding="utf-8-sig", newline="")
    try:
        writer = csv.writer(wrapper, quoting=csv.QUOTE_ALL)
        writer.writerow(map(_safe_csv, headers))
        for row in frame.itertuples(index=False, name=None):
            writer.writerow(map(_safe_csv, row))
    finally:
        wrapper.detach()


def _json_value(value: object) -> str:
    value = _scalar(value)
    if isinstance(value, Decimal):
        if not value.is_finite():
            raise DatasetError("Resolve non-finite decimals before JSON export.")
        return str(value)
    return json.dumps(value, allow_nan=False, ensure_ascii=False)


def _json(frame: pd.DataFrame, headers: list[str], buffer: _Buffer) -> None:
    keys = [json.dumps(name, ensure_ascii=False) + ":" for name in headers]
    buffer.write(b"[")
    for i, row in enumerate(frame.itertuples(index=False, name=None)):
        if i:
            buffer.write(b",")
        pairs = (key + _json_value(v) for key, v in zip(keys, row, strict=True))
        buffer.write(("{" + ",".join(pairs) + "}").encode())
    buffer.write(b"]")


def _xlsx(frame: pd.DataFrame, headers: list[str], buffer: _Buffer) -> None:
    if frame.size > MAX_EXCEL_CELLS:
        raise DatasetError("Excel export is limited to 200,000 cells. Try Parquet.")
    options = {"in_memory": True, "strings_to_formulas": False, "strings_to_urls": False}
    with xlsxwriter.Workbook(buffer, options) as book:
        sheet = book.add_worksheet("Cleaned")
        blank = book.add_format()
        date_style = book.add_format({"num_format": "yyyy-mm-dd hh:mm:ss.000"})

        def write(r: int, c: int, v: object) -> None:
            if pd.isna(v):
                sheet.write_blank(r, c, None, blank)
                return
            if (
                isinstance(v, (date, datetime))
                and v.year >= 1900
                and (
                    not isinstance(v, datetime)
                    or (
                        v.tzinfo is None
                        and v.microsecond % 1000 == 0
                        and not getattr(v, "nanosecond", 0)
                    )
                )
            ):
                sheet.write_datetime(r, c, v, date_style)
                return
            value = _scalar(v)
            if isinstance(value, Decimal) or isinstance(value, int) and abs(value) >= 10**15:
                value = str(value)
            if isinstance(value, str):
                if len(value) > 32767:
                    raise DatasetError("A cell exceeds Excel's text limit. Choose another format.")
                sheet.write_string(r, c, value)
            else:
                sheet.write(r, c, value)

        for c, name in enumerate(headers):
            write(0, c, name)
        for r, row in enumerate(frame.itertuples(index=False, name=None), 1):
            for c, value in enumerate(row):
                write(r, c, value)


def export_dataset(frame: pd.DataFrame, fmt: str) -> tuple[str, bytes]:
    if fmt not in FORMATS:
        raise DatasetError("Choose CSV, XLSX, JSON or Parquet.")
    validate_table(frame)
    if frame.memory_usage(deep=True).sum() > MAX_FRAME_BYTES:
        raise DatasetError("The working copy exceeds the 128 MiB export memory budget.")
    headers = [str(h) for h in frame.columns]
    if len(set(headers)) != len(headers):
        raise DatasetError("Standardize overlapping column names first.")
    buffer = _Buffer()
    try:
        if fmt == "parquet":
            table = frame.copy(deep=False)
            table.columns = pd.Index(headers)
            table.to_parquet(buffer, index=False, engine="pyarrow")
        elif fmt == "csv":
            if len({_safe_csv(h) for h in headers}) != len(headers):
                raise DatasetError("Standardize overlapping spreadsheet headers first.")
            _csv(frame, headers, buffer)
        elif fmt == "json":
            _json(frame, headers, buffer)
        else:
            _xlsx(frame, headers, buffer)
        if buffer.getbuffer().nbytes > MAX_BYTES:
            raise DatasetError("The export exceeds 20 MB.")
        return "cleaned_dataset." + fmt, buffer.getvalue()
    except DatasetError:
        raise
    except Exception:
        raise DatasetError(
            "Export failed. Check for mixed types or choose another format."
        ) from None
