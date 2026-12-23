import json
from io import BytesIO

import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq
import pytest
from openpyxl import Workbook

from cleaner.loading import load_dataset
from cleaner.profiling import profile
from cleaner.validation import DatasetError, check_size


def test_csv_is_text_and_retains_quoted_fields_and_leading_zeros() -> None:
    content = '\ufeffcode,note\n00051,"NA"\n00052,"one,\ntwo"\n00100,\n'.encode()
    frame = load_dataset("EXAMPLE.CSV", content)
    assert frame["code"].tolist() == ["00051", "00052", "00100"]
    assert frame["note"].tolist() == ["NA", "one,\ntwo", None]
    assert profile(frame).missing == 1


def workbook_bytes(value: str) -> bytes:
    book = Workbook()
    sheet = book.active
    assert sheet is not None
    sheet.append(["text", "formatted", "optional"])
    sheet.append([value, 21, None])
    sheet["B2"].number_format = "00000"
    book.create_sheet().append(["ignored"])
    buffer = BytesIO()
    book.save(buffer)
    return buffer.getvalue()


def test_first_sheet_preserves_text_and_simple_padding() -> None:
    frame = load_dataset("ids.xlsx", workbook_bytes("0007"))
    assert frame.iloc[0].tolist() == ["0007", "00021", None]


def test_excel_formulas_are_rejected() -> None:
    with pytest.raises(DatasetError, match="formulas"):
        load_dataset("ids.xlsx", workbook_bytes("=1+1"))


def test_json_preserves_nullable_large_ids_and_strings() -> None:
    content = json.dumps([{"id": 2**60 + 1, "zip": "001"}, {"zip": "003"}]).encode()
    frame = load_dataset("records.json", content)
    assert frame.at[0, "id"] == 2**60 + 1
    assert pd.isna(frame.at[1, "id"])
    assert frame.at[0, "zip"] == "001"


def test_json_absent_and_null_match_but_bool_and_int_do_not() -> None:
    frame = load_dataset("records.json", b'[{"x":true},{"x":1},{"x":null},{}]')
    assert profile(frame).duplicates == 1
    assert profile(frame.iloc[:2]).duplicates == 0


def test_parquet_preserves_nullable_ids() -> None:
    buffer = BytesIO()
    table = pa.table({"code": ["001", "003"], "id": [2**60 + 1, None]})
    pq.write_table(table, buffer)
    frame = load_dataset("data.parquet", buffer.getvalue())
    assert frame.at[0, "id"] == 2**60 + 1
    assert frame.at[0, "code"] == "001"
    assert profile(frame).missing == 1


@pytest.mark.parametrize(
    ("filename", "content"),
    [
        ("private.exe", b"private"),
        ("private.csv", b""),
        ("private.csv", b"id\n"),
        ("private.csv", b"id,id\n1,private"),
        ("private.csv", b"id,\n1,private"),
        ("private.csv", b"id\n1,private"),
        ("private.csv", b'id\n"private'),
        ("private.csv", b"id\n\x00private"),
        ("private.csv", b"id\n\xffprivate"),
        ("private.xlsx", b"private"),
        ("private.parquet", b"private"),
        ("private.json", b'{"private": 3}'),
        ("private.json", b'[{"private":3,"private":4}]'),
        ("private.json", b'[{"private":[1]}]'),
        ("private.json", b'[{"private":NaN}]'),
        ("private.json", b"[]"),
        ("private.json", b"private"),
    ],
)
def test_invalid_uploads_are_rejected_without_echoing_data(filename: str, content: bytes) -> None:
    with pytest.raises(DatasetError) as exc:
        load_dataset(filename, content)
    assert "private" not in str(exc.value)


@pytest.mark.parametrize(("rows", "columns"), [(10, 2001), (1_000_001, 2)])
def test_size_limits(rows: int, columns: int) -> None:
    with pytest.raises(DatasetError):
        check_size(rows, columns)
