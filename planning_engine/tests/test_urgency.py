"""Urgency tests: inventory position, days of stock, PO qty, ladder."""

import math

from planning_engine.models import EngineConfig, Gate, Urgency
from planning_engine.urgency import compute_urgency

from conftest import make_record


def _stock_record(weeks, **kwargs):
    rec = make_record(weeks, **kwargs)
    rec.weekly_sales_capped = list(weeks)
    rec.total_sales_16w = sum(weeks)
    rec.active_weeks = sum(1 for v in weeks if v > 0)
    rec.daily_rate = (sum(weeks) / 16) / 7 if weeks else 0.0
    rec.gate = Gate.STOCK
    return rec


def test_inventory_position():
    rec = _stock_record([10] * 16, physical_inventory=100,
                        qty_on_purchase_order=50, qty_on_sales_order=30)
    compute_urgency(rec, EngineConfig())
    assert rec.inventory_position == 120  # 100 + 50 - 30


def test_days_of_stock_infinite_without_demand():
    rec = _stock_record([0] * 16, physical_inventory=100)
    compute_urgency(rec, EngineConfig())
    assert math.isinf(rec.days_of_stock)


def test_days_of_stock_value():
    # daily_rate = (16*7/16)/7 = 1.0/day, 100 on hand -> 100 days.
    rec = _stock_record([7] * 16, physical_inventory=100)
    compute_urgency(rec, EngineConfig())
    assert rec.days_of_stock == 100.0


def test_negative_inventory_treated_as_zero():
    rec = _stock_record([7] * 16, physical_inventory=-5)
    compute_urgency(rec, EngineConfig())
    assert rec.negative_inventory is True
    assert rec.days_of_stock == 0.0  # max(0, -5) / rate


def test_po_qty_fills_to_rop():
    rec = _stock_record([7] * 16, physical_inventory=10,
                        qty_on_purchase_order=0, qty_on_sales_order=0)
    rec.rop = 50
    compute_urgency(rec, EngineConfig())
    assert rec.po_qty == 40  # max(0, 50 - 10)


def test_po_qty_never_negative():
    rec = _stock_record([7] * 16, physical_inventory=200)
    rec.rop = 50
    compute_urgency(rec, EngineConfig())
    assert rec.po_qty == 0


# ---------------------------------------------------------------------------
# Urgency ladder.
# ---------------------------------------------------------------------------

def test_urgency_critical_below_lead_time():
    # daily_rate 1/day, 5 on hand -> 5 days < 14-day lead time.
    rec = _stock_record([7] * 16, physical_inventory=5, lead_time_days=14)
    compute_urgency(rec, EngineConfig())
    assert rec.urgency == Urgency.CRITICAL


def test_urgency_soon():
    # 20 days: above lead time (14) but below lead+order_freq (28).
    rec = _stock_record([7] * 16, physical_inventory=20, lead_time_days=14)
    compute_urgency(rec, EngineConfig())
    assert rec.urgency == Urgency.SOON


def test_urgency_next_cycle():
    # 35 days: above SOON (28) but below target (40).
    rec = _stock_record([7] * 16, physical_inventory=35, lead_time_days=14)
    compute_urgency(rec, EngineConfig())
    assert rec.urgency == Urgency.NEXT_CYCLE


def test_urgency_adequate():
    # 50 days: at/above target (40), not over 2x (80).
    rec = _stock_record([7] * 16, physical_inventory=50, lead_time_days=14)
    compute_urgency(rec, EngineConfig())
    assert rec.urgency == Urgency.ADEQUATE


def test_urgency_excess():
    # 200 days: more than 2x the 40-day target.
    rec = _stock_record([7] * 16, physical_inventory=200, lead_time_days=14)
    compute_urgency(rec, EngineConfig())
    assert rec.urgency == Urgency.EXCESS


def test_urgency_dead():
    rec = _stock_record([0] * 16, physical_inventory=100)
    compute_urgency(rec, EngineConfig())
    assert rec.urgency == Urgency.DEAD


def test_no_sales_empty_shelf_is_adequate():
    rec = _stock_record([0] * 16, physical_inventory=0)
    compute_urgency(rec, EngineConfig())
    assert rec.urgency == Urgency.ADEQUATE
