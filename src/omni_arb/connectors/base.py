"""Base connector interface for prediction market platforms."""

from abc import ABC, abstractmethod
from typing import List, Optional

import aiohttp
import structlog

from omni_arb.models import UnifiedMarket, Order, Platform
from omni_arb.utils.config import PlatformConfig


logger = structlog.get_logger(__name__)


class BaseConnector(ABC):
    """
    Abstract base class for prediction market platform connectors.
    
    Each platform connector must implement these methods to provide
    a unified interface for market data and trading operations.
    """
    
    platform: Platform
    
    def __init__(self, config: PlatformConfig):
        """
        Initialize the connector.
        
        Args:
            config: Platform-specific configuration.
        """
        self.config = config
        self._session: Optional[aiohttp.ClientSession] = None
        self._initialized = False
    
    async def initialize(self) -> None:
        """Initialize the connector, establish connections."""
        if self._initialized:
            return
            
        self._session = aiohttp.ClientSession(
            base_url=self.config.api_url,
            timeout=aiohttp.ClientTimeout(total=30),
        )
        
        await self._authenticate()
        self._initialized = True
        logger.info("Connector initialized", platform=self.platform.value)
    
    async def close(self) -> None:
        """Clean up resources."""
        if self._session:
            await self._session.close()
            self._session = None
        self._initialized = False
        logger.info("Connector closed", platform=self.platform.value)
    
    @abstractmethod
    async def _authenticate(self) -> None:
        """Perform platform-specific authentication."""
        pass
    
    @abstractmethod
    async def get_markets(self) -> List[UnifiedMarket]:
        """
        Fetch all available markets from the platform.
        
        Returns:
            List of markets in unified format.
        """
        pass
    
    @abstractmethod
    async def get_market(self, market_id: str) -> Optional[UnifiedMarket]:
        """
        Fetch a specific market by ID.
        
        Args:
            market_id: Platform-specific market identifier.
            
        Returns:
            Market in unified format, or None if not found.
        """
        pass
    
    @abstractmethod
    async def place_order(self, order: Order) -> Order:
        """
        Place an order on the platform.
        
        Args:
            order: Order to place.
            
        Returns:
            Updated order with platform order ID and status.
        """
        pass
    
    @abstractmethod
    async def cancel_order(self, order_id: str) -> bool:
        """
        Cancel an existing order.
        
        Args:
            order_id: Platform order ID.
            
        Returns:
            True if cancellation was successful.
        """
        pass
    
    @abstractmethod
    async def get_order_status(self, order_id: str) -> Optional[Order]:
        """
        Get the current status of an order.
        
        Args:
            order_id: Platform order ID.
            
        Returns:
            Updated order object, or None if not found.
        """
        pass
    
    @abstractmethod
    async def get_balance(self) -> dict:
        """
        Get account balances.
        
        Returns:
            Dictionary of asset balances.
        """
        pass
    
    async def _request(
        self,
        method: str,
        endpoint: str,
        **kwargs
    ) -> dict:
        """
        Make an authenticated HTTP request.
        
        Args:
            method: HTTP method (GET, POST, etc.)
            endpoint: API endpoint.
            **kwargs: Additional arguments for aiohttp request.
            
        Returns:
            JSON response as dictionary.
        """
        if not self._session:
            raise RuntimeError("Connector not initialized")
        
        async with self._session.request(method, endpoint, **kwargs) as resp:
            resp.raise_for_status()
            return await resp.json()
