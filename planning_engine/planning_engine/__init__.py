"""Inventory planning engine for NAV/BC sales exports."""

from __future__ import annotations

from .classify import classify_records
from .models import EngineConfig, SkuRecord
from .reorder import run_reorder
from .urgency import run_urgency

__version__ = "1.0.0"


def run_pipeline(records: list[SkuRecord], config: EngineConfig) -> None:
    """Classify, compute reorder parameters and urgency, in place."""
    classify_records(records, config)
    run_reorder(records, config)
    run_urgency(records, config)
