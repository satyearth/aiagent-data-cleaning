import csv
import json
from decimal import Decimal
from io import BytesIO, StringIO
from unittest.mock import patch

import pandas as pd
import pytest
from openpyxl import load_workbook

from cleaner.exporting import FORMATS, export_dataset
from cleaner.loading import load_dataset
from cleaner.validation import DatasetError


@pytest.mark.parametrize("fmt", FORMATS)
def test_round_trip_ids_nulls_and_unicode(fmt: str) -> None:
    frame = pd.DataFrame(
        {
            "id": ["001", "002", "003"],
            "city": ["Pune", None, "東京"],
            "value": pd.array([1, 2, None], dtype="Int64"),
        }
    )
    before = frame.copy()
    name, content = export_dataset(frame, fmt)
    assert name == "cleaned_dataset." + fmt
    recovered = load_dataset(name, content)
    assert recovered.id.tolist() == ["001", "002", "003"]
    assert recovered.city.iloc[-1] == "東京" and recovered.isna().sum().sum() == 2
    if fmt != "csv":
        assert recovered.value.iloc[0] == 1
    pd.testing.assert_frame_equal(frame, before)


def test_csv_dangerous_headers_whitespace_and_embedded_delimiters() -> None:
    risky = [
        "=SUM(1,2)",
        "+1",
        "-1",
        "@name",
        "  =1",
        "\tfoo",
        "\rbar",
        "\n=3",
        "\ufeff+3",
        "＝1",
        '"quoted",=1',
    ]
    frame = pd.DataFrame({"=evil": risky})
    _, content = export_dataset(frame, "csv")
    rows = list(csv.reader(StringIO(content.decode("utf-8-sig"), newline="")))
    assert rows[0] == ["'=evil"]
    assert all(row[0].startswith("'") for row in rows[1:-1])
    assert rows[-1] == [risky[-1]]
    assert len(rows) == len(frame) + 1


def test_xlsx_formulas_and_hyperlinks_remain_literal_strings() -> None:
    values = ["=SUM(1,2)", "@name", "-cmd", "+3", "https://example.invalid", "0012"]
    frame = pd.DataFrame({"=header": values})
    _, content = export_dataset(frame, "xlsx")
    book = load_workbook(BytesIO(content), data_only=False)
    sheet = book.worksheets[0]
    assert [cell.value for cell in sheet["A"]] == ["=header", *values]
    assert all(cell.data_type == "s" and not cell.hyperlink for cell in sheet["A"])
    book.close()


def test_json_preserves_exact_decimals_and_large_integer_ids() -> None:
    frame = pd.DataFrame({"id": [2**60 + 1], "price": [Decimal("0.1234567890123456789")]})
    _, data = export_dataset(frame, "json")
    assert json.loads(data, parse_float=Decimal) == [
        {"id": 2**60 + 1, "price": frame.price.iloc[0]}
    ]


def test_limits_and_safe_filenames() -> None:
    frame = pd.DataFrame({"x": ["secret"]})
    with pytest.raises(DatasetError):
        export_dataset(frame, "../../file.csv")
    with patch("cleaner.exporting.MAX_FRAME_BYTES", 1), pytest.raises(DatasetError):
        export_dataset(frame, "json")
    with patch("cleaner.exporting.MAX_EXCEL_CELLS", 0), pytest.raises(DatasetError):
        export_dataset(frame, "xlsx")
    with patch("cleaner.exporting.MAX_BYTES", 2):
        for fmt in ("csv", "json"):
            with pytest.raises(DatasetError):
                export_dataset(frame, fmt)
