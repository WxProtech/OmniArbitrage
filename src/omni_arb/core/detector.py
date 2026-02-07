"""Arbitrage opportunity detector."""

from datetime import datetime
from decimal import Decimal
from typing import Dict, List, Optional
import uuid

import structlog

from omni_arb.models import (
    UnifiedMarket,
    MarketPair,
    ArbitrageOpportunity,
    Platform,
)
from omni_arb.utils.config import Config


logger = structlog.get_logger(__name__)


class ArbitrageDetector:
    """
    Detects arbitrage opportunities across prediction markets.
    
    Types of arbitrage detected:
    1. Cross-platform: Same market, different prices on different platforms
    2. Intra-market: Outcome prices don't sum to 1 (market inefficiency)
    """
    
    def __init__(self, config: Config):
        """
        Initialize the detector.
        
        Args:
            config: Application configuration.
        """
        self.config = config
        self.min_spread_bps = Decimal(str(config.arbitrage.min_spread_bps))
        self.min_profit_usd = Decimal(str(config.arbitrage.min_profit_usd))
    
    def detect_opportunities(
        self,
        markets_by_platform: Dict[Platform, List[UnifiedMarket]]
    ) -> List[ArbitrageOpportunity]:
        """
        Detect all arbitrage opportunities.
        
        Args:
            markets_by_platform: Markets grouped by platform.
            
        Returns:
            List of detected arbitrage opportunities.
        """
        opportunities = []
        
        # Cross-platform arbitrage
        # (Requires matched market pairs from aggregator)
        
        # Intra-market arbitrage (probability sum != 1)
        for platform, markets in markets_by_platform.items():
            for market in markets:
                opp = self._detect_probability_arb(market)
                if opp:
                    opportunities.append(opp)
        
        logger.debug(
            "Detected opportunities",
            count=len(opportunities)
        )
        
        return opportunities
    
    def detect_cross_platform_arb(
        self,
        market_pairs: List[MarketPair]
    ) -> List[ArbitrageOpportunity]:
        """
        Detect cross-platform arbitrage from matched market pairs.
        
        Args:
            market_pairs: List of matched market pairs.
            
        Returns:
            List of cross-platform arbitrage opportunities.
        """
        opportunities = []
        
        for pair in market_pairs:
            opps = self._analyze_pair(pair)
            opportunities.extend(opps)
        
        return opportunities
    
    def _analyze_pair(self, pair: MarketPair) -> List[ArbitrageOpportunity]:
        """
        Analyze a market pair for arbitrage opportunities.
        
        Buy low on one platform, sell high on the other.
        """
        opportunities = []
        
        for outcome_a, outcome_b in pair.matched_outcomes.items():
            price_a = pair.market_a.get_outcome_price(outcome_a)
            price_b = pair.market_b.get_outcome_price(outcome_b)
            
            if price_a is None or price_b is None:
                continue
            
            # Check if there's a profitable spread
            if price_a < price_b:
                spread = price_b - price_a
                buy_platform = pair.market_a.platform
                buy_market = pair.market_a
                sell_platform = pair.market_b.platform
                sell_market = pair.market_b
                buy_price = price_a
                sell_price = price_b
            else:
                spread = price_a - price_b
                buy_platform = pair.market_b.platform
                buy_market = pair.market_b
                sell_platform = pair.market_a.platform
                sell_market = pair.market_a
                buy_price = price_b
                sell_price = price_a
            
            spread_bps = spread * Decimal("10000")  # Convert to basis points
            
            if spread_bps >= self.min_spread_bps:
                # Calculate expected profit
                # Assume trading $1000 (will be limited by liquidity)
                position_size = Decimal(str(self.config.arbitrage.max_position_usd))
                
                # Profit = spread * position / buy_price
                # (buy shares at buy_price, sell at sell_price)
                shares = position_size / buy_price
                expected_profit = shares * spread
                
                # TODO: Subtract estimated fees
                
                if expected_profit >= self.min_profit_usd:
                    opp = ArbitrageOpportunity(
                        id=str(uuid.uuid4()),
                        opportunity_type="cross_platform",
                        buy_platform=buy_platform,
                        buy_market_id=buy_market.market_id,
                        buy_outcome=outcome_a if buy_platform == pair.market_a.platform else outcome_b,
                        buy_price=buy_price,
                        sell_platform=sell_platform,
                        sell_market_id=sell_market.market_id,
                        sell_outcome=outcome_b if sell_platform == pair.market_b.platform else outcome_a,
                        sell_price=sell_price,
                        spread_bps=spread_bps,
                        expected_profit_usd=expected_profit,
                        max_size_usd=position_size,  # TODO: Calculate from liquidity
                        detected_at=datetime.utcnow(),
                    )
                    opportunities.append(opp)
                    
                    logger.info(
                        "Found cross-platform arbitrage",
                        spread_bps=float(spread_bps),
                        expected_profit=float(expected_profit),
                        buy_platform=buy_platform.value,
                        sell_platform=sell_platform.value,
                    )
        
        return opportunities
    
    def _detect_probability_arb(
        self,
        market: UnifiedMarket
    ) -> Optional[ArbitrageOpportunity]:
        """
        Detect intra-market arbitrage when probabilities don't sum to 1.
        
        If sum < 1: Can profit by buying all outcomes
        If sum > 1: Can profit by selling all outcomes (if platform supports)
        """
        total_prob = market.total_probability
        
        # Allow some tolerance for fees
        tolerance = Decimal("0.02")  # 2%
        
        if total_prob < (Decimal("1") - tolerance):
            # All outcomes are underpriced
            # Profit = 1 - total_prob (guaranteed $1 payout for < $1 cost)
            profit = Decimal("1") - total_prob
            profit_bps = profit * Decimal("10000")
            
            if profit_bps >= self.min_spread_bps:
                position_size = min(
                    Decimal(str(self.config.arbitrage.max_position_usd)),
                    self._calculate_max_size_from_liquidity(market)
                )
                expected_profit_usd = profit * position_size
                
                if expected_profit_usd >= self.min_profit_usd:
                    logger.info(
                        "Found probability arbitrage",
                        market_id=market.market_id,
                        total_prob=float(total_prob),
                        profit_bps=float(profit_bps),
                    )
                    
                    return ArbitrageOpportunity(
                        id=str(uuid.uuid4()),
                        opportunity_type="probability_sum",
                        buy_platform=market.platform,
                        buy_market_id=market.market_id,
                        buy_outcome="ALL",
                        buy_price=total_prob,
                        sell_platform=market.platform,
                        sell_market_id=market.market_id,
                        sell_outcome="SETTLEMENT",
                        sell_price=Decimal("1"),
                        spread_bps=profit_bps,
                        expected_profit_usd=expected_profit_usd,
                        max_size_usd=position_size,
                        detected_at=datetime.utcnow(),
                    )
        
        return None
    
    def _calculate_max_size_from_liquidity(
        self,
        market: UnifiedMarket
    ) -> Decimal:
        """
        Calculate maximum position size based on liquidity.
        
        Use the minimum liquidity across all outcomes.
        """
        if not market.outcomes:
            return Decimal("0")
        
        min_liquidity = min(o.liquidity for o in market.outcomes)
        return min_liquidity
