"""Unit tests for the risk manager."""

import pytest
from decimal import Decimal

from omni_arb.core.risk import RiskManager
from omni_arb.models import ArbitrageOpportunity, Platform


class TestRiskManager:
    """Tests for RiskManager."""
    
    def test_check_opportunity_passes(self, config, sample_arbitrage_opportunity):
        """Test that valid opportunities pass risk checks."""
        risk_manager = RiskManager(config)
        
        result = risk_manager.check_opportunity(sample_arbitrage_opportunity)
        
        assert result is True
    
    def test_check_opportunity_fails_total_exposure(self, config, sample_arbitrage_opportunity):
        """Test that opportunities fail when total exposure limit reached."""
        risk_manager = RiskManager(config)
        
        # Simulate existing exposure at limit
        risk_manager._exposure_by_platform[Platform.POLYMARKET] = Decimal("10000")
        
        result = risk_manager.check_opportunity(sample_arbitrage_opportunity)
        
        assert result is False
    
    def test_circuit_breaker_triggers(self, config, sample_arbitrage_opportunity):
        """Test that circuit breaker activates on losses."""
        risk_manager = RiskManager(config)
        
        # Record a big loss
        risk_manager.record_trade(
            sample_arbitrage_opportunity,
            size_usd=Decimal("1000"),
            pnl=Decimal("-600")  # Exceeds $500 limit
        )
        
        # Should be blocked now
        result = risk_manager.check_opportunity(sample_arbitrage_opportunity)
        
        assert result is False
        assert risk_manager._circuit_breaker_triggered is True
    
    def test_calculate_position_size(self, config, sample_arbitrage_opportunity):
        """Test position size calculation respects limits."""
        risk_manager = RiskManager(config)
        
        size = risk_manager.calculate_position_size(sample_arbitrage_opportunity)
        
        assert size > Decimal("0")
        assert size <= Decimal(str(config.arbitrage.max_position_usd))
    
    def test_risk_summary(self, config):
        """Test risk summary generation."""
        risk_manager = RiskManager(config)
        
        summary = risk_manager.get_risk_summary()
        
        assert "total_exposure_usd" in summary
        assert "session_pnl_usd" in summary
        assert "circuit_breaker_active" in summary
        assert "limits" in summary
