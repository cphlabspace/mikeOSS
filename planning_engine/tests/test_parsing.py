"""Parsing tests: the two European number rules, lead times, encoding,
header validation, duplicates and year-boundary column order."""

from pathlib import Path

import pytest

from planning_engine.ingest import (IngestError, parse_euro_decimal,
                                     parse_euro_int, parse_export,
                                     parse_leadtime, read_text)
from planning_engine.models import EngineConfig


# ---------------------------------------------------------------------------
# Integer columns: dot is a thousands separator ONLY for d.ddd groups.
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("raw, expected", [
    ("2.424", 2424),
    ("80", 80),
    ("12.345.678", 12345678),
    ("1.000", 1000),
    ("999", 999),
    ("", 0),
    ("   ", 0),
    ("0", 0),
    ("garbage", 0),
    ("-5", -5),
    ("1.234.567.890", 1234567890),
])
def test_parse_euro_int(raw, expected):
    assert parse_euro_int(raw) == expected


def test_parse_euro_int_non_grouped_dot_is_truncated():
    # "2.5" is not a thousands group, so int(float("2.5")) == 2.
    assert parse_euro_int("2.5") == 2


# ---------------------------------------------------------------------------
# Decimal columns: dot = thousands, comma = decimal.
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("raw, expected", [
    ("1.086,15", 1086.15),
    ("0,00", 0.0),
    ("55,00", 55.0),
    ("1.234.567,89", 1234567.89),
    ("", 0.0),
    ("12", 12.0),
])
def test_parse_euro_decimal(raw, expected):
    assert parse_euro_decimal(raw) == pytest.approx(expected)


# ---------------------------------------------------------------------------
# Lead times.
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("raw, expected", [
    ("10D", 10),
    ("2M", 60),
    ("U", None),
    ("900D", 900),
    ("91D", 91),
    ("14", 14),
    ("", None),
    ("xyz", None),
    ("xD", None),    # malformed day code
    ("yM", None),    # malformed month code
])
def test_parse_leadtime(raw, expected):
    assert parse_leadtime(raw) == expected


# ---------------------------------------------------------------------------
# Encoding fallback.
# ---------------------------------------------------------------------------

def test_read_text_utf8(tmp_path: Path):
    p = tmp_path / "u.txt"
    p.write_text("Item;Sale 1 2025\nA;5", encoding="utf-8")
    text, enc = read_text(p)
    assert enc == "utf-8" and "Item" in text


def test_read_text_latin1_fallback(tmp_path: Path):
    p = tmp_path / "l.txt"
    # 0xE6/0xF8/0xE5 = æøå in Latin-1, invalid as UTF-8.
    p.write_bytes("Kabelrulle blå æøå".encode("latin-1"))
    text, enc = read_text(p)
    assert enc == "latin-1" and "blå" in text


def test_fixture_is_latin1():
    fixture = Path(__file__).parent / "fixtures" / "sample_export.txt"
    _, enc = read_text(fixture)
    assert enc == "latin-1"


# ---------------------------------------------------------------------------
# Header validation and structural errors.
# ---------------------------------------------------------------------------

def test_missing_column_names_the_column(tmp_path: Path):
    header = "Item No.;Description;Sale 45 2025"
    p = tmp_path / "bad.txt"
    p.write_text(f"{header}\nA;x;5", encoding="utf-8")
    with pytest.raises(IngestError) as exc:
        parse_export(p, EngineConfig())
    assert "Vendor" in str(exc.value)  # one of the missing columns is named


def test_not_semicolon_separated(tmp_path: Path):
    p = tmp_path / "comma.txt"
    p.write_text("Item No.,Description,Vendor\nA,b,c", encoding="utf-8")
    with pytest.raises(IngestError) as exc:
        parse_export(p, EngineConfig())
    assert "semicolon" in str(exc.value).lower()


def test_missing_file():
    with pytest.raises(IngestError) as exc:
        parse_export(Path("/no/such/file.txt"), EngineConfig())
    assert "find the file" in str(exc.value).lower()


def test_empty_file(tmp_path: Path):
    p = tmp_path / "empty.txt"
    p.write_text("", encoding="utf-8")
    with pytest.raises(IngestError) as exc:
        parse_export(p, EngineConfig())
    assert "empty" in str(exc.value).lower()


# ---------------------------------------------------------------------------
# Full fixture parse: counts, duplicates, year-boundary order, bad cells.
# ---------------------------------------------------------------------------

@pytest.fixture
def parsed(fixture_path):
    # The fixture relies on the Ubiquiti / China sea overrides that ship in
    # config/leadtime_overrides.yaml.
    config = EngineConfig(leadtime_overrides={"Ubiquiti": 14, "China sea": 60})
    return parse_export(fixture_path, config)


def test_fixture_row_and_item_counts(parsed):
    assert parsed.row_count == 51       # 50 unique + 1 duplicate row
    assert len(parsed.records) == 50    # duplicate dropped


def test_duplicate_item_kept_first(parsed):
    assert len(parsed.duplicates) == 1
    hdmi = next(r for r in parsed.records if r.item_no == "EET-1001")
    assert "DUPLICATE" not in hdmi.description  # first occurrence kept


def test_year_boundary_column_order(parsed):
    # Columns must stay in file order: 2025 weeks before 2026 weeks,
    # NOT sorted by week number (which would put W8 2026 before W45 2025).
    assert parsed.week_labels[0] == "W45 2025"
    assert parsed.week_labels[7] == "W52 2025"
    assert parsed.week_labels[8] == "W1 2026"
    assert parsed.week_labels[-1] == "W8 2026"


def test_thousands_grouped_quantities(parsed):
    bulk = next(r for r in parsed.records if r.item_no == "EET-1028")
    assert bulk.physical_inventory == 2424        # "2.424"
    assert bulk.qty_on_purchase_order == 5000     # "5.000"


def test_decimal_cost_price(parsed):
    hdmi = next(r for r in parsed.records if r.item_no == "EET-1001")
    assert hdmi.cost_price == pytest.approx(55.0)


def test_lead_time_resolution(parsed):
    by = {r.item_no: r for r in parsed.records}
    assert by["EET-1023"].lead_time_flagged          # 900D too large
    assert by["EET-1023"].lead_time_source == "default"
    assert by["EET-1025"].lead_time_days == 60       # 2M
    assert by["EET-1026"].lead_time_days == 14        # Ubiquiti brand override
    assert by["EET-1026"].lead_time_source == "override"
    assert by["EET-1027"].lead_time_days == 60        # China sea vendor override


def test_bad_quantity_cell_skips_row(tmp_path):
    config = EngineConfig()
    # Build a one-row file from the fixture header with a decimal quantity.
    fixture = Path(__file__).parent / "fixtures" / "sample_export.txt"
    text, _ = read_text(fixture)
    lines = text.splitlines()
    header = lines[0]
    cols = header.split(";")
    so_idx = cols.index("Qty. on Salesorder")
    row = ["0"] * len(cols)
    row[0] = "BAD-1"
    row[so_idx] = "12,5"  # decimals not allowed in quantity columns
    p = tmp_path / "badcell.txt"
    p.write_text(header + "\n" + ";".join(row), encoding="utf-8")
    result = parse_export(p, config)
    assert len(result.records) == 0
    assert any("Qty. on Salesorder" in s and "12,5" in s
               for s in result.skipped_rows)
