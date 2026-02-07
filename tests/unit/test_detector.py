"""Unit tests for the arbitrage detector."""

import pytest
from decimal import Decimal

from omni_arb.core.detector import ArbitrageDetector
from omni_arb.models import Platform, UnifiedMarket, Outcome, MarketPair


class TestArbitrageDetector:
    """Tests for ArbitrageDetector."""
    
    def test_detect_cross_platform_arb(self, config, sample_market_polymarket, sample_market_opinion):
        """Test detection of cross-platform arbitrage."""
        detector = ArbitrageDetector(config)
        
        pair = MarketPair(
            market_a=sample_market_polymarket,
            market_b=sample_market_opinion,
            match_confidence=0.95,
            matched_outcomes={"Yes": "Yes", "No": "No"},
        )
        
        opportunities = detector.detect_cross_platform_arb([pair])
        
        # Should find opportunity: buy Yes on Opinion at 0.50, sell on Polymarket at 0.55
        assert len(opportunities) >= 1
        
        opp = opportunities[0]
        assert opp.opportunity_type == "cross_platform"
        assert opp.buy_platform == Platform.OPINION
        assert opp.sell_platform == Platform.POLYMARKET
        assert opp.spread_bps == Decimal("500")  # 5%
    
    def test_detect_probability_arb(self, config):
        """Test detection of probability sum arbitrage."""
        detector = ArbitrageDetector(config)
        
        # Create market where probabilities sum to less than 1
        market = UnifiedMarket(
            platform=Platform.POLYMARKET,
            market_id="test_prob_arb",
            question="Test question",
            description="Test",
            outcomes=[
                Outcome(id="1", name="A", price=Decimal("0.30"), liquidity=Decimal("5000")),
                Outcome(id="2", name="B", price=Decimal("0.30"), liquidity=Decimal("5000")),
                Outcome(id="3", name="C", price=Decimal("0.30"), liquidity=Decimal("5000")),
            ],
        )
        
        # Total = 0.90, should detect 10% guaranteed profit opportunity
        opportunities = detector.detect_opportunities({Platform.POLYMARKET: [market]})
        
        # Should find probability arbitrage
        prob_arbs = [o for o in opportunities if o.opportunity_type == "probability_sum"]
        assert len(prob_arbs) == 1
        assert prob_arbs[0].spread_bps == Decimal("1000")  # 10%
    
    def test_no_arb_when_spread_too_small(self, config):
        """Test that small spreads don't trigger opportunities."""
        detector = ArbitrageDetector(config)
        
        # Markets with tiny spread
        market_a = UnifiedMarket(
            platform=Platform.POLYMARKET,
            market_id="test_a",
            question="Test",
            description="Test",
            outcomes=[
                Outcome(id="1", name="Yes", price=Decimal("0.50"), liquidity=Decimal("5000")),
                Outcome(id="2", name="No", price=Decimal("0.50"), liquidity=Decimal("5000")),
            ],
        )
        
        market_b = UnifiedMarket(
            platform=Platform.OPINION,
            market_id="test_b",
            question="Test",
            description="Test",
            outcomes=[
                Outcome(id="1", name="Yes", price=Decimal("0.502"), liquidity=Decimal("5000")),
                Outcome(id="2", name="No", price=Decimal("0.498"), liquidity=Decimal("5000")),
            ],
        )
        
        pair = MarketPair(
            market_a=market_a,
            market_b=market_b,
            match_confidence=0.95,
            matched_outcomes={"Yes": "Yes", "No": "No"},
        )
        
        opportunities = detector.detect_cross_platform_arb([pair])
        
        # Spread of 0.2% is below 0.5% threshold
        assert len(opportunities) == 0
