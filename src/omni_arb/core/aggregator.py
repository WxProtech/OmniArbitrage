"""Market data aggregator for collecting and unifying data across platforms.

Pure data-fetching service. Market matching is handled by
ManualMarketMapper / CrossExchangeAnalyzer.
"""

from typing import Dict, List, Optional

import structlog

from omni_arb.connectors.base import BaseConnector
from omni_arb.connectors.polymarket import PolymarketConnector
from omni_arb.connectors.opinion import OpinionConnector
from omni_arb.models import UnifiedMarket, Platform
from omni_arb.utils.config import Config


logger = structlog.get_logger(__name__)


class MarketDataAggregator:
    """
    Aggregates market data from multiple prediction market platforms.
    
    Responsibilities:
    - Initialize and manage platform connectors
    - Fetch and cache market data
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
        
        return results
    
    def get_connector(self, platform: Platform) -> Optional[BaseConnector]:
        """Get connector for a specific platform."""
        return self._connectors.get(platform)
