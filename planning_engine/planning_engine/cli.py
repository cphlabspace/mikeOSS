"""Click-based CLI: plan run / stinkers / item / validate.

Every error a buyer can trigger must come out as a plain sentence,
never a stack trace.
"""

from __future__ import annotations

import functools
import math
import sys
from pathlib import Path

import click

from . import run_pipeline
from .ingest import IngestError, euro, parse_export
from .models import EngineConfig, Gate, SkuRecord, Urgency, load_config
from .report import write_run_log, write_workbook
from .stinkers import find_stinkers, write_stinker_workbook

SPARK_BLOCKS = "▁▂▃▄▅▆▇█"


def friendly_errors(func):
    """Convert exceptions into human sentences with non-zero exit codes."""
    @functools.wraps(func)
    def wrapper(*args, **kwargs):
        try:
            return func(*args, **kwargs)
        except IngestError as exc:
            click.secho(str(exc), fg="red", err=True)
            sys.exit(1)
        except Exception as exc:  # noqa: BLE001 — last-resort safety net
            click.secho(
                f"Something unexpected went wrong: {exc}. "
                f"No output was written. If this keeps happening, send the "
                f"input file and this message to IT.", fg="red", err=True)
            sys.exit(2)
    return wrapper


def _load_config_with_flags(target_days, order_freq, lead_time_overrides
                            ) -> EngineConfig:
    config = load_config()
    if target_days:
        config.target_stock_days = target_days
    if order_freq:
        config.order_frequency_days = order_freq
    for item in lead_time_overrides or ():
        if "=" not in item:
            raise IngestError(
                f"Lead time override '{item}' is not valid — write it as "
                f"BRAND=DAYS, for example: --lead-time-override Ubiquiti=14")
        name, _, days = item.partition("=")
        try:
            config.leadtime_overrides[name.strip()] = int(days)
        except ValueError:
            raise IngestError(
                f"Lead time override '{item}' is not valid — '{days}' "
                f"should be a whole number of days.") from None
    return config


def _filter(records: list[SkuRecord], brand: str | None,
            group: str | None) -> list[SkuRecord]:
    out = records
    if brand:
        out = [r for r in out if r.brand.strip().lower() == brand.strip().lower()]
    if group:
        out = [r for r in out
               if r.item_group.strip().lower() == group.strip().lower()]
    return out


@click.group()
def cli():
    """Inventory planning engine for NAV/BC 16-week sales exports."""


# ---------------------------------------------------------------------------
# plan run
# ---------------------------------------------------------------------------

@cli.command("run")
@click.argument("file", type=click.Path(path_type=Path))
@click.option("--lead-time-override", "lead_time_overrides", multiple=True,
              metavar="BRAND=DAYS",
              help="Override lead time for a brand or vendor, e.g. Ubiquiti=14. "
                   "Can be used several times.")
@click.option("--target-days", type=int, default=None,
              help="Target days of stock (default 40).")
@click.option("--order-freq", type=int, default=None,
              help="Days between purchase orders (default 14).")
@click.option("--out", "out_dir", type=click.Path(path_type=Path),
              default=Path("."), help="Folder for the workbook and run log.")
@click.option("--brand", default=None, help="Only plan this brand.")
@click.option("--group", default=None, help="Only plan this item group.")
@friendly_errors
def run_cmd(file, lead_time_overrides, target_days, order_freq, out_dir,
            brand, group):
    """Run the full planning pipeline and write the Excel workbook."""
    config = _load_config_with_flags(target_days, order_freq,
                                     lead_time_overrides)
    result = parse_export(file, config)
    result.records = _filter(result.records, brand, group)
    if not result.records:
        raise IngestError(
            "No items left to plan after filtering — check the --brand / "
            "--group spelling against the file.")

    run_pipeline(result.records, config)

    workbook = write_workbook(result, config, out_dir, Path(file).name)
    log = write_run_log(result, config, out_dir, Path(file).name)

    stock = sum(1 for r in result.records if r.gate == Gate.STOCK)
    to_order = sum(1 for r in result.records if r.po_qty > 0)
    critical = sum(1 for r in result.records
                   if r.urgency == Urgency.CRITICAL and r.po_qty > 0)
    click.echo(f"Planned {len(result.records)} items "
               f"({stock} qualify for stock).")
    click.echo(f"{to_order} items need a purchase order"
               + (f" — {critical} of them are CRITICAL." if critical else "."))
    if result.skipped_rows or result.duplicates:
        click.echo(f"{len(result.skipped_rows)} row(s) skipped, "
                   f"{len(result.duplicates)} duplicate(s) ignored — "
                   f"details in the run log.")
    click.echo(f"Workbook: {workbook}")
    click.echo(f"Run log:  {log}")


# ---------------------------------------------------------------------------
# plan stinkers
# ---------------------------------------------------------------------------

@cli.command("stinkers")
@click.argument("file", type=click.Path(path_type=Path))
@click.option("--brand", default=None, help="Only check this brand.")
@click.option("--group", default=None, help="Only check this item group.")
@click.option("--out", "out_dir", type=click.Path(path_type=Path),
              default=Path("."), help="Folder for the workbook.")
@friendly_errors
def stinkers_cmd(file, brand, group, out_dir):
    """Find problem items: dead stock, ghost ROPs, excess, stockouts."""
    config = load_config()
    result = parse_export(file, config)
    run_pipeline(result.records, config)

    findings = find_stinkers(result.records, config, brand=brand, group=group)
    workbook = write_stinker_workbook(findings, config, out_dir,
                                      Path(file).name)
    write_run_log(result, config, out_dir, Path(file).name)

    if not findings:
        click.echo("No problem items found — nice and clean.")
    else:
        by_cat: dict[str, int] = {}
        for f in findings:
            by_cat[f["category"]] = by_cat.get(f["category"], 0) + 1
        summary = ", ".join(f"{n} {cat}" for cat, n in sorted(by_cat.items()))
        click.echo(f"Found {len(findings)} problem item entries: {summary}.")
    click.echo(f"Workbook: {workbook}")


# ---------------------------------------------------------------------------
# plan item
# ---------------------------------------------------------------------------

def sparkline(series: list[int]) -> str:
    top = max(series) if series else 0
    if top == 0:
        return "·" * len(series)
    out = []
    for v in series:
        if v == 0:
            out.append("·")
        else:
            idx = min(len(SPARK_BLOCKS) - 1,
                      int(v / top * (len(SPARK_BLOCKS) - 1) + 0.5))
            out.append(SPARK_BLOCKS[idx])
    return "".join(out)


def _recommendation(r: SkuRecord) -> str:
    if r.gate == Gate.REVIEW:
        return f"Needs a human decision: {r.gate_reason}"
    if r.gate == Gate.NO_STOCK:
        return f"Do not stock this item. {r.gate_reason}"
    if r.urgency == Urgency.DEAD:
        return ("No sales in 16 weeks but stock on the shelf — set ROP to 0 "
                "and add to the clearance list.")
    if r.urgency == Urgency.EXCESS:
        return (f"Roughly {euro(r.days_of_stock)} days of stock — pause "
                f"reordering until it normalises.")
    if r.po_qty > 0 and r.urgency == Urgency.CRITICAL:
        return (f"Order {r.po_qty} pcs NOW — current stock runs out before "
                f"a new delivery can arrive ({r.lead_time_days}-day lead time).")
    if r.po_qty > 0 and r.urgency == Urgency.SOON:
        return f"Order {r.po_qty} pcs with the next purchase run."
    if r.po_qty > 0:
        return f"Plan {r.po_qty} pcs for an upcoming purchase cycle."
    return "Stock position is healthy — no action needed."


@cli.command("item")
@click.argument("file", type=click.Path(path_type=Path))
@click.argument("item_no")
@friendly_errors
def item_cmd(file, item_no):
    """Print one SKU's full story to the terminal."""
    config = load_config()
    result = parse_export(file, config)
    run_pipeline(result.records, config)

    record = next((r for r in result.records
                   if r.item_no.lower() == item_no.lower()), None)
    if record is None:
        raise IngestError(
            f"Item '{item_no}' was not found in '{Path(file).name}'. "
            f"Check the item number — the file holds "
            f"{len(result.records)} items.")
    r = record

    dos = ("unlimited (no demand)" if math.isinf(r.days_of_stock)
           else f"{euro(r.days_of_stock)} days")
    cv = f"{r.cv:.2f}" if r.cv is not None else "n/a"
    click.echo()
    click.secho(f"{r.item_no} — {r.description}", bold=True)
    click.echo(f"Brand {r.brand or '—'} | Vendor {r.vendor or '—'} | "
               f"Group {r.item_group or '—'}")
    click.echo()
    click.echo(f"Classification : {r.segment} ({r.abc} value, {r.xyz} "
               f"variability), {r.pattern.value} demand, "
               f"trend {r.trend.value}")
    click.echo(f"Sales 16 weeks : {sparkline(r.weekly_sales_capped)}  "
               f"total {r.total_sales_16w} pcs, {r.active_weeks} active "
               f"weeks, CV {cv}")
    if r.outlier_capped:
        click.echo(f"                 (outlier weeks capped: "
                   f"{', '.join(r.capped_weeks)})")
    click.echo(f"Lead time      : {r.lead_time_days} days "
               f"(source: {r.lead_time_source})")
    click.echo(f"Stock          : {r.physical_inventory} on hand, "
               f"{r.qty_on_purchase_order} on PO, "
               f"{r.qty_on_sales_order} on SO "
               f"→ position {r.inventory_position}, {dos} of cover")
    click.echo(f"Reorder point  : model {r.rop if r.rop is not None else '—'} "
               f"vs ERP {r.current_rop}   |   Reorder qty: model "
               f"{r.roq if r.roq is not None else '—'} vs ERP {r.current_roq}"
               f"   (method: {r.method.value}"
               + (f", model: {r.forecast_model}" if r.forecast_model else "")
               + f", confidence: {r.confidence.value})")
    click.echo(f"Urgency        : {r.urgency.value if r.urgency else '—'}"
               + (f", order {r.po_qty} pcs" if r.po_qty > 0 else ""))
    click.echo()
    click.secho(f"Recommendation : {_recommendation(r)}", bold=True)
    click.echo()


# ---------------------------------------------------------------------------
# plan validate
# ---------------------------------------------------------------------------

@cli.command("validate")
@click.argument("file", type=click.Path(path_type=Path))
@friendly_errors
def validate_cmd(file):
    """Check a file parses cleanly without writing any output."""
    config = load_config()
    result = parse_export(file, config)

    click.echo(f"File          : {Path(file).name}")
    click.echo(f"Encoding      : {result.encoding}")
    click.echo(f"Rows          : {result.row_count} "
               f"({len(result.records)} items parsed)")
    click.echo(f"Weekly columns: {len(result.week_labels)} "
               f"({result.week_labels[0]} → {result.week_labels[-1]})")
    if result.duplicates:
        click.echo(f"Duplicates    : {len(result.duplicates)} "
                   f"(first kept, rest ignored)")
    for warning in result.warnings:
        click.secho(f"Warning: {warning}", fg="yellow")
    for skipped in result.skipped_rows:
        click.secho(f"Warning: {skipped}", fg="yellow")

    if not result.records:
        click.secho("No items could be read from this file — it is probably "
                    "not a NAV/BC sales export.", fg="red")
        sys.exit(1)
    total_sales = sum(sum(r.weekly_sales_raw) for r in result.records)
    if total_sales == 0:
        click.secho(
            "Every item has zero sales in all 16 weeks. That usually means "
            "the wrong report or the wrong date range was exported — check "
            "before planning with this file.", fg="yellow")
    else:
        click.secho("File looks good.", fg="green")


# ---------------------------------------------------------------------------
# plan serve
# ---------------------------------------------------------------------------

LOOPBACK = {"127.0.0.1", "localhost", "::1"}


def parse_users(raw: str) -> dict[str, str]:
    """'anna:secret,bo:other' -> {'anna': 'secret', 'bo': 'other'}."""
    users: dict[str, str] = {}
    for pair in filter(None, (p.strip() for p in raw.split(","))):
        name, sep, password = pair.partition(":")
        if not sep or not name.strip() or not password:
            raise IngestError(
                "PLAN_WEB_USERS is not valid — write it as "
                "name:password,name2:password2 (no spaces).")
        users[name.strip()] = password
    return users


@cli.command("serve")
@click.option("--host", default="127.0.0.1", show_default=True,
              help="Address to listen on. Use 0.0.0.0 to share on the "
                   "network (requires sign-in, see PLAN_WEB_USERS).")
@click.option("--port", default=8000, show_default=True, type=int)
@click.option("--data-dir", type=click.Path(path_type=Path),
              default=Path("planning_data"), show_default=True,
              help="Where uploads, overrides and the activity log are kept.")
@click.option("--allow-anonymous", is_flag=True,
              help="Share on the network WITHOUT sign-in. Only for a "
                   "trusted, isolated network.")
@friendly_errors
def serve_cmd(host, port, data_dir, allow_anonymous):
    """Start the web application (the planner in your browser)."""
    import os

    try:
        import uvicorn

        from .web import create_app
    except ImportError:
        raise IngestError(
            "The web application's packages are missing. Run "
            "'pip install -e .' in the planning_engine folder again."
        ) from None

    users = parse_users(os.environ.get("PLAN_WEB_USERS", ""))
    if host not in LOOPBACK and not users and not allow_anonymous:
        raise IngestError(
            f"Refusing to share the planner on '{host}' without sign-in: "
            f"anyone on the network could read and change the plan. Set "
            f"PLAN_WEB_USERS=name:password first, or add --allow-anonymous "
            f"if the network is trusted.")

    shown = "localhost" if host in ("0.0.0.0", "::") else host
    click.echo(f"Reorder Planner is running at http://{shown}:{port}")
    click.echo(f"Data folder: {Path(data_dir).resolve()}")
    click.echo("Sign-in: " + (f"required ({len(users)} user(s))" if users
                             else "off (local use)"))
    click.echo("Press Ctrl+C to stop.")
    uvicorn.run(create_app(Path(data_dir), users), host=host, port=port,
                log_level="warning")


if __name__ == "__main__":
    cli()
