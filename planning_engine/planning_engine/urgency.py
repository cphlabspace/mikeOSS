"""Stage 2b: inventory position, days of stock, urgency flags, PO quantity."""

from __future__ import annotations

import math

from .models import EngineConfig, Gate, SkuRecord, Urgency


def compute_urgency(record: SkuRecord, config: EngineConfig) -> None:
    physical = record.physical_inventory
    record.negative_inventory = physical < 0
    # NAV can report negative stock; for planning maths treat it as zero
    # and surface the data problem in the Exceptions tab.
    effective_physical = max(0, physical)

    record.inventory_position = (physical
                                 + record.qty_on_purchase_order
                                 - record.qty_on_sales_order)

    if record.daily_rate > 0:
        record.days_of_stock = effective_physical / record.daily_rate
    else:
        record.days_of_stock = math.inf

    if record.rop is not None and record.gate == Gate.STOCK:
        record.po_qty = max(0, record.rop - record.inventory_position)
        record.po_value = record.po_qty * record.cost_price

    record.urgency = _urgency_class(record, config)


def _urgency_class(record: SkuRecord, config: EngineConfig) -> Urgency:
    days = record.days_of_stock
    lead = record.lead_time_days
    target = config.target_stock_days

    if record.total_sales_16w == 0:
        # No demand at all: stock on the shelf is dead, an empty shelf is fine.
        return Urgency.DEAD if record.physical_inventory > 0 else Urgency.ADEQUATE
    if days < lead:
        return Urgency.CRITICAL
    if days < lead + config.order_frequency_days:
        return Urgency.SOON
    if days < target:
        return Urgency.NEXT_CYCLE
    if days > 2 * target:
        return Urgency.EXCESS
    return Urgency.ADEQUATE


def run_urgency(records: list[SkuRecord], config: EngineConfig) -> None:
    for rec in records:
        compute_urgency(rec, config)
