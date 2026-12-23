"""Load uploaded bytes in memory. The filename only selects a parser."""

import csv
import json
import warnings
from collections.abc import Iterable
from decimal import Decimal
from io import BytesIO, StringIO
from pathlib import Path
from zipfile import ZipFile

import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq
from openpyxl import DEFUSEDXML, load_workbook

from cleaner.validation import MAX_UPLOAD_MB, DatasetError, check_size, validate_table

MAX_EXPANDED = 100 * 1024**2


def _from_rows(rows: Iterable[list[object]]) -> pd.DataFrame:
    iterator = iter(rows)
    headers = next(iterator, [])
    check_size(1, len(headers))
    data = []
    characters = 0
    for row in iterator:
        if len(row) != len(headers):
            raise DatasetError("Check that every row has the same number of fields as the header.")
        check_size(len(data) + 1, len(headers))
        characters += sum(len(v) for v in row if isinstance(v, str))
        if characters > MAX_EXPANDED:
            raise DatasetError("Use a smaller table with less expanded text.")
        data.append(row)
    # Object dtype prevents nullable integer IDs from being rounded through float64.
    return pd.DataFrame(data, columns=headers, dtype=object)


def _csv(content: bytes) -> pd.DataFrame:
    decoded = content.decode("utf-8-sig")
    if "\x00" in decoded:
        raise DatasetError("Save the CSV as UTF-8 text without null bytes.")
    rows = csv.reader(StringIO(decoded, newline=""), strict=True)
    return _from_rows([value or None for value in row] for row in rows if row)


def _xlsx(content: bytes) -> pd.DataFrame:
    if not DEFUSEDXML:
        raise DatasetError("Enable defusedxml before opening workbooks.")
    with ZipFile(BytesIO(content)) as archive:
        entries = archive.infolist()
        if len(entries) > 4096 or len(set(archive.namelist())) != len(entries):
            raise DatasetError("Use a simpler workbook without duplicate ZIP members.")
        if sum(entry.file_size for entry in entries) > MAX_EXPANDED:
            raise DatasetError("Use a workbook under 100 MB when uncompressed.")
    workbook = load_workbook(BytesIO(content), read_only=True, keep_links=False)
    try:
        sheet = workbook.worksheets[0]
        check_size(sheet.max_row or 0, sheet.max_column or 0)

        def rows() -> Iterable[list[object]]:
            for cells in sheet.iter_rows():
                row = []
                for cell in cells:
                    if cell.data_type in {"f", "e"}:
                        raise DatasetError("Replace spreadsheet formulas and errors with values.")
                    value = cell.value
                    mask = cell.number_format or ""
                    if len(mask) > 1024:
                        raise DatasetError("Simplify spreadsheet number formats.")
                    if (
                        cell.data_type == "n"
                        and isinstance(value, (int, float))
                        and value >= 0
                        and int(value) == value
                        and mask
                        and not mask.strip("0")
                    ):
                        value = str(int(value)).zfill(len(mask))
                    row.append(value)
                yield row

        return _from_rows(rows())
    finally:
        workbook.close()


def _unique_keys(pairs: list[tuple[str, object]]) -> dict[str, object]:
    record = dict(pairs)
    if len(record) != len(pairs):
        raise DatasetError("Remove repeated keys from JSON objects.")
    return record


def _json(content: bytes) -> pd.DataFrame:
    records = json.loads(
        content.decode("utf-8-sig"), object_pairs_hook=_unique_keys, parse_float=Decimal
    )
    if not isinstance(records, list) or not all(isinstance(r, dict) for r in records):
        raise DatasetError("Use a JSON array of flat objects.")
    keys: set[str] = set()
    for record in records:
        keys.update(record)
        check_size(len(records), len(keys))
        if any(isinstance(v, (dict, list, float)) for v in record.values()):
            raise DatasetError("Use flat JSON records with standard scalar values.")
    # Explicit nulls and absent fields have the same missing-value semantics.
    frame = pd.DataFrame(records, dtype=object)
    return frame.where(frame.notna(), None)


def _parquet(content: bytes) -> pd.DataFrame:
    with pq.ParquetFile(
        BytesIO(content),
        arrow_extensions_enabled=False,
        thrift_string_size_limit=4_000_000,
        thrift_container_size_limit=100_000,
    ) as source:
        check_size(source.metadata.num_rows, source.metadata.num_columns)
        groups = source.metadata.num_row_groups
        if (
            groups > 10000
            or sum(source.metadata.row_group(i).total_byte_size for i in range(groups))
            > MAX_EXPANDED
        ):
            raise DatasetError("Use fewer row groups or a smaller expanded Parquet table.")
        if any(pa.types.is_nested(field.type) for field in source.schema_arrow):
            raise DatasetError("Use a flat Parquet table without nested fields.")
        # Treat physical index columns as data and preserve nullable integer types.
        batches = []
        size = 0
        for batch in source.iter_batches(batch_size=4096, use_threads=False):
            size += batch.nbytes
            if size > MAX_EXPANDED:
                raise DatasetError("Use a smaller decoded Parquet table.")
            batches.append(batch)
        table = pa.Table.from_batches(batches, schema=source.schema_arrow)
        return table.to_pandas(ignore_metadata=True, types_mapper=pd.ArrowDtype)


READERS = {"csv": _csv, "xlsx": _xlsx, "json": _json, "parquet": _parquet}


def load_dataset(filename: str, content: bytes) -> pd.DataFrame:
    reader = READERS.get(Path(filename).suffix.lower().lstrip("."))
    if reader is None:
        raise DatasetError("Choose a CSV, XLSX, JSON or Parquet file.")
    if not content or len(content) > MAX_UPLOAD_MB * 1024**2:
        raise DatasetError(f"Choose a nonempty file up to {MAX_UPLOAD_MB} MB.")
    try:
        # Third-party parser warnings and exceptions may quote private cells.
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", UserWarning)
            frame = reader(content)
        validate_table(frame)
        return frame
    except DatasetError:
        raise
    except Exception:
        raise DatasetError("Could not read this file. Check its format and encoding.") from None
