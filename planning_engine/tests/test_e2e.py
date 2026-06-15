"""End-to-end: full pipeline on the fixture, workbook + stinkers + CLI."""

from pathlib import Path

from click.testing import CliRunner
from openpyxl import load_workbook

from planning_engine import run_pipeline
from planning_engine.cli import cli
from planning_engine.ingest import parse_export
from planning_engine.models import EngineConfig, Gate
from planning_engine.report import write_run_log, write_workbook
from planning_engine.stinkers import find_stinkers, write_stinker_workbook


def test_full_pipeline_workbook(fixture_path, tmp_path):
    cfg = EngineConfig()
    result = parse_export(fixture_path, cfg)
    run_pipeline(result.records, cfg)
    wb_path = write_workbook(result, cfg, tmp_path, fixture_path.name)
    log_path = write_run_log(result, cfg, tmp_path, fixture_path.name)

    assert wb_path.exists()
    assert log_path.exists()

    wb = load_workbook(wb_path)
    assert wb.sheetnames == [
        "Executive Summary", "PO Recommendations", "Exceptions",
        "vs Current ROP", "ERP Upload", "Full Data"]

    # ERP Upload must contain ONLY stock items with a model ROP.
    stock_items = {r.item_no for r in result.records
                   if r.gate == Gate.STOCK and r.rop is not None}
    upload = wb["ERP Upload"]
    upload_items = {row[0].value for row in upload.iter_rows(min_row=2)
                    if row[0].value is not None}
    assert upload_items == stock_items
    assert len(upload_items) > 0


def test_full_data_tab_has_every_item(fixture_path, tmp_path):
    cfg = EngineConfig()
    result = parse_export(fixture_path, cfg)
    run_pipeline(result.records, cfg)
    wb = load_workbook(write_workbook(result, cfg, tmp_path, fixture_path.name))
    full = wb["Full Data"]
    assert full.max_row - 1 == len(result.records)


def test_stinker_workbook(fixture_path, tmp_path):
    cfg = EngineConfig()
    result = parse_export(fixture_path, cfg)
    run_pipeline(result.records, cfg)
    findings = find_stinkers(result.records, cfg)
    path = write_stinker_workbook(findings, cfg, tmp_path, fixture_path.name)

    wb = load_workbook(path)
    assert wb.sheetnames == ["Summary", "Problem Items", "Action List"]
    # Fixture deliberately includes a dead-stock and a stockout item.
    categories = {f["category"] for f in findings}
    assert "DEAD STOCK" in categories
    assert "STOCKOUT" in categories


# ---------------------------------------------------------------------------
# CLI smoke tests via Click's runner.
# ---------------------------------------------------------------------------

def test_cli_validate(fixture_path):
    result = CliRunner().invoke(cli, ["validate", str(fixture_path)])
    assert result.exit_code == 0
    assert "File looks good" in result.output
    assert "latin-1" in result.output


def test_cli_run(fixture_path, tmp_path):
    result = CliRunner().invoke(
        cli, ["run", str(fixture_path), "--out", str(tmp_path)])
    assert result.exit_code == 0
    assert "Workbook:" in result.output
    assert list(tmp_path.glob("planning_*.xlsx"))


def test_cli_item(fixture_path):
    result = CliRunner().invoke(cli, ["item", str(fixture_path), "EET-1002"])
    assert result.exit_code == 0
    assert "Recommendation" in result.output
    assert "EET-1002" in result.output


def test_cli_item_not_found(fixture_path):
    result = CliRunner().invoke(cli, ["item", str(fixture_path), "NOPE-999"])
    assert result.exit_code == 1
    assert "not found" in result.output.lower()


def test_cli_stinkers(fixture_path, tmp_path):
    result = CliRunner().invoke(
        cli, ["stinkers", str(fixture_path), "--out", str(tmp_path)])
    assert result.exit_code == 0
    assert list(tmp_path.glob("stinkers_*.xlsx"))


def test_cli_run_with_overrides(fixture_path, tmp_path):
    result = CliRunner().invoke(cli, [
        "run", str(fixture_path), "--out", str(tmp_path),
        "--target-days", "30", "--order-freq", "7",
        "--lead-time-override", "LinkMaster=21"])
    assert result.exit_code == 0


def test_cli_bad_override_is_friendly(fixture_path, tmp_path):
    result = CliRunner().invoke(cli, [
        "run", str(fixture_path), "--out", str(tmp_path),
        "--lead-time-override", "LinkMaster"])
    assert result.exit_code == 1
    assert "BRAND=DAYS" in result.output
