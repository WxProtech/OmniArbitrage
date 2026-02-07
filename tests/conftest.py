"""Pytest configuration and shared fixtures."""

import pytest
from decimal import Decimal

from omni_arb.utils.config import Config, load_config
from omni_arb.models import (
    Platform,
    UnifiedMarket,
    Outcome,
    ArbitrageOpportunity,
)


@pytest.fixture
def config() -> Config:
    """Create a test configuration."""
    return Config()


@pytest.fixture
def sample_market_polymarket() -> UnifiedMarket:
    """Create a sample Polymarket market."""
    return UnifiedMarket(
        platform=Platform.POLYMARKET,
        market_id="poly_test_123",
        question="Will BTC reach $100k by end of 2025?",
        description="Test market for BTC price prediction",
        outcomes=[
            Outcome(id="1", name="Yes", price=Decimal("0.55"), liquidity=Decimal("10000")),
            Outcome(id="2", name="No", price=Decimal("0.45"), liquidity=Decimal("8000")),
        ],
        normalized_question="will btc reach $100k by end of 2025?",
    )


@pytest.fixture
def sample_market_opinion() -> UnifiedMarket:
    """Create a sample Opinion market with price difference."""
    return UnifiedMarket(
        platform=Platform.OPINION,
        market_id="opinion_test_123",
        question="Will BTC reach $100k by end of 2025?",
        description="Test market for BTC price prediction",
        outcomes=[
            Outcome(id="1", name="Yes", price=Decimal("0.50"), liquidity=Decimal("5000")),
            Outcome(id="2", name="No", price=Decimal("0.48"), liquidity=Decimal("6000")),
        ],
        normalized_question="will btc reach $100k by end of 2025?",
    )


@pytest.fixture
def sample_arbitrage_opportunity() -> ArbitrageOpportunity:
    """Create a sample arbitrage opportunity."""
    return ArbitrageOpportunity(
        id="arb_test_001",
        opportunity_type="cross_platform",
        buy_platform=Platform.OPINION,
        buy_market_id="opinion_test_123",
        buy_outcome="Yes",
        buy_price=Decimal("0.50"),
        sell_platform=Platform.POLYMARKET,
        sell_market_id="poly_test_123",
        sell_outcome="Yes",
        sell_price=Decimal("0.55"),
        spread_bps=Decimal("500"),  # 5%
        expected_profit_usd=Decimal("50"),
        max_size_usd=Decimal("1000"),
    )
