"""Market data aggregator for collecting and unifying data across platforms."""

from typing import Dict, List, Optional

import structlog

from omni_arb.connectors.base import BaseConnector
from omni_arb.connectors.polymarket import PolymarketConnector
from omni_arb.connectors.opinion import OpinionConnector
from omni_arb.models import UnifiedMarket, MarketPair, Platform
from omni_arb.utils.config import Config


logger = structlog.get_logger(__name__)


class MarketDataAggregator:
    """
    Aggregates market data from multiple prediction market platforms.
    
    Responsibilities:
    - Initialize and manage platform connectors
    - Fetch and cache market data
    - Match equivalent markets across platforms
    """
    
    def __init__(self, config: Config):
        """
        Initialize the aggregator.
        
        Args:
            config: Application configuration.
        """
        self.config = config
        self._connectors: Dict[Platform, BaseConnector] = {}
        self._markets_cache: Dict[Platform, List[UnifiedMarket]] = {}
        self._market_pairs: List[MarketPair] = []
    
    async def initialize(self) -> None:
        """Initialize all enabled platform connectors."""
        # Initialize Polymarket
        if self.config.platforms.polymarket.enabled:
            connector = PolymarketConnector(self.config.platforms.polymarket)
            await connector.initialize()
            self._connectors[Platform.POLYMARKET] = connector
        
        # Initialize Opinion
        if self.config.platforms.opinion.enabled:
            connector = OpinionConnector(self.config.platforms.opinion)
            await connector.initialize()
            self._connectors[Platform.OPINION] = connector
        
        logger.info(
            "Initialized connectors",
            platforms=[p.value for p in self._connectors.keys()]
        )
    
    async def close(self) -> None:
        """Close all connectors."""
        for connector in self._connectors.values():
            await connector.close()
        self._connectors.clear()
    
    async def fetch_all_markets(self) -> Dict[Platform, List[UnifiedMarket]]:
        """
        Fetch markets from all connected platforms.
        
        Returns:
            Dictionary mapping platform to list of markets.
        """
        results: Dict[Platform, List[UnifiedMarket]] = {}
        
        for platform, connector in self._connectors.items():
            try:
                markets = await connector.get_markets()
                results[platform] = markets
                self._markets_cache[platform] = markets
                logger.debug(
                    "Fetched markets",
                    platform=platform.value,
                    count=len(markets)
                )
            except Exception as e:
                logger.error(
                    "Failed to fetch markets",
                    platform=platform.value,
                    error=str(e)
                )
                results[platform] = self._markets_cache.get(platform, [])
        
        # Update market pairs after fetching
        self._update_market_pairs(results)
        
        return results
    
    def _update_market_pairs(
        self,
        markets_by_platform: Dict[Platform, List[UnifiedMarket]]
    ) -> None:
        """
        Find matching markets across platforms.
        
        Uses normalized question text and other heuristics to
        identify the same prediction market on different platforms.
        """
        self._market_pairs.clear()
        
        platforms = list(markets_by_platform.keys())
        if len(platforms) < 2:
            return
        
        # Simple matching by normalized question
        # TODO: Use embedding similarity for better matching
        for i, platform_a in enumerate(platforms):
            for platform_b in platforms[i + 1:]:
                for market_a in markets_by_platform[platform_a]:
                    for market_b in markets_by_platform[platform_b]:
                        confidence = self._calculate_match_confidence(
                            market_a, market_b
                        )
                        if confidence > 0.8:  # Threshold
                            pair = MarketPair(
                                market_a=market_a,
                                market_b=market_b,
                                match_confidence=confidence,
                                matched_outcomes=self._match_outcomes(
                                    market_a, market_b
                                )
                            )
                            self._market_pairs.append(pair)
        
        logger.info("Found market pairs", count=len(self._market_pairs))
    
    def _calculate_match_confidence(
        self,
        market_a: UnifiedMarket,
        market_b: UnifiedMarket
    ) -> float:
        """
        Calculate confidence score for market matching.
        
        Returns:
            Confidence score between 0 and 1.
        """
        # Simple text similarity for now
        q_a = market_a.normalized_question
        q_b = market_b.normalized_question
        
        if q_a == q_b:
            return 1.0
        
        # Check if one contains the other
        if q_a in q_b or q_b in q_a:
            return 0.9
        
        # Basic word overlap
        words_a = set(q_a.split())
        words_b = set(q_b.split())
        if not words_a or not words_b:
            return 0.0
        
        intersection = words_a & words_b
        union = words_a | words_b
        jaccard = len(intersection) / len(union)
        
        return jaccard
    
    def _match_outcomes(
        self,
        market_a: UnifiedMarket,
        market_b: UnifiedMarket
    ) -> Dict[str, str]:
        """
        Match outcome names between two markets.
        
        Returns:
            Dictionary mapping outcome names from market_a to market_b.
        """
        matched = {}
        
        for outcome_a in market_a.outcomes:
            best_match = None
            best_score = 0.0
            
            for outcome_b in market_b.outcomes:
                # Simple exact match or common variations
                name_a = outcome_a.name.lower()
                name_b = outcome_b.name.lower()
                
                if name_a == name_b:
                    best_match = outcome_b.name
                    best_score = 1.0
                    break
                
                # Check for Yes/No variations
                if name_a in ("yes", "true", "1") and name_b in ("yes", "true", "1"):
                    best_match = outcome_b.name
                    best_score = 0.95
                elif name_a in ("no", "false", "0") and name_b in ("no", "false", "0"):
                    best_match = outcome_b.name
                    best_score = 0.95
            
            if best_match and best_score > 0.8:
                matched[outcome_a.name] = best_match
        
        return matched
    
    def get_market_pairs(self) -> List[MarketPair]:
        """Get all matched market pairs."""
        return self._market_pairs
    
    def get_connector(self, platform: Platform) -> Optional[BaseConnector]:
        """Get connector for a specific platform."""
        return self._connectors.get(platform)
