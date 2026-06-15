from pathlib import Path

import pytest

from planning_engine.models import EngineConfig, SkuRecord

FIXTURE = Path(__file__).parent / "fixtures" / "sample_export.txt"


@pytest.fixture
def fixture_path() -> Path:
    return FIXTURE


@pytest.fixture
def config() -> EngineConfig:
    return EngineConfig()


def make_record(weeks: list[int], **kwargs) -> SkuRecord:
    """A 16-week SKU with sensible defaults for unit tests."""
    defaults = dict(item_no="TEST-1", description="test item",
                    cost_price=10.0, show_on_web=True, blocked=False,
                    lead_time_days=14,
                    week_labels=[f"W{i}" for i in range(1, 17)])
    defaults.update(kwargs)
    return SkuRecord(weekly_sales_raw=weeks, **defaults)
