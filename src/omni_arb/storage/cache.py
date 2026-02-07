"""Redis cache operations for OmniArbitrage.

Provides real-time caching of market data and state.
"""

from datetime import timedelta
from decimal import Decimal
from typing import Optional, Dict, List, Any
import json

import redis.asyncio as redis
import structlog

from omni_arb.models import UnifiedMarket, Platform


logger = structlog.get_logger(__name__)


class DecimalEncoder(json.JSONEncoder):
    """JSON encoder that handles Decimal types."""
    def default(self, obj):
        if isinstance(obj, Decimal):
            return str(obj)
        return super().default(obj)


class Cache:
    """Redis cache handler for real-time data."""
    
    # Cache key prefixes
    MARKET_KEY = "market:{platform}:{market_id}"
    PRICE_KEY = "price:{platform}:{market_id}:{outcome}"
    ORDERBOOK_KEY = "orderbook:{platform}:{token_id}"
    OPPORTUNITY_KEY = "opportunity:{id}"
    
    # TTLs
    MARKET_TTL = timedelta(minutes=5)
    PRICE_TTL = timedelta(seconds=30)
    ORDERBOOK_TTL = timedelta(seconds=10)
    OPPORTUNITY_TTL = timedelta(minutes=1)
    
    def __init__(self, url: str = "redis://localhost:6379/0"):
        """
        Initialize Redis connection.
        
        Args:
            url: Redis connection URL
        """
        self.url = url
        self._redis: Optional[redis.Redis] = None
    
    async def connect(self) -> None:
        """Establish Redis connection."""
        self._redis = redis.from_url(
            self.url,
            encoding="utf-8",
            decode_responses=True,
        )
        # Test connection
        await self._redis.ping()
        logger.info("Redis cache connected")
    
    async def close(self) -> None:
        """Close Redis connection."""
        if self._redis:
            await self._redis.close()
            self._redis = None
        logger.info("Redis cache closed")
    
    # ========== Market Data ==========
    
    async def set_market(self, market: UnifiedMarket) -> None:
        """Cache a market."""
        key = self.MARKET_KEY.format(
            platform=market.platform.value,
            market_id=market.market_id,
        )
        
        data = {
            "platform": market.platform.value,
            "market_id": market.market_id,
            "question": market.question,
            "outcomes": [
                {"name": o.name, "price": str(o.price), "liquidity": str(o.liquidity)}
                for o in market.outcomes
            ],
            "volume_24h": str(market.volume_24h),
        }
        
        await self._redis.set(
            key,
            json.dumps(data, cls=DecimalEncoder),
            ex=int(self.MARKET_TTL.total_seconds()),
        )
    
    async def get_market(
        self,
        platform: Platform,
        market_id: str
    ) -> Optional[dict]:
        """Get cached market data."""
        key = self.MARKET_KEY.format(
            platform=platform.value,
            market_id=market_id,
        )
        data = await self._redis.get(key)
        return json.loads(data) if data else None
    
    # ========== Prices ==========
    
    async def set_price(
        self,
        platform: Platform,
        market_id: str,
        outcome: str,
        price: Decimal,
    ) -> None:
        """Cache a price."""
        key = self.PRICE_KEY.format(
            platform=platform.value,
            market_id=market_id,
            outcome=outcome,
        )
        await self._redis.set(
            key,
            str(price),
            ex=int(self.PRICE_TTL.total_seconds()),
        )
    
    async def get_price(
        self,
        platform: Platform,
        market_id: str,
        outcome: str,
    ) -> Optional[Decimal]:
        """Get cached price."""
        key = self.PRICE_KEY.format(
            platform=platform.value,
            market_id=market_id,
            outcome=outcome,
        )
        data = await self._redis.get(key)
        return Decimal(data) if data else None
    
    async def get_all_prices(
        self,
        platform: Platform,
        market_id: str,
    ) -> Dict[str, Decimal]:
        """Get all cached prices for a market."""
        pattern = f"price:{platform.value}:{market_id}:*"
        prices = {}
        
        async for key in self._redis.scan_iter(match=pattern):
            outcome = key.split(":")[-1]
            price = await self._redis.get(key)
            if price:
                prices[outcome] = Decimal(price)
        
        return prices
    
    # ========== Order Book ==========
    
    async def set_orderbook(
        self,
        platform: Platform,
        token_id: str,
        orderbook: dict,
    ) -> None:
        """Cache an order book."""
        key = self.ORDERBOOK_KEY.format(
            platform=platform.value,
            token_id=token_id,
        )
        await self._redis.set(
            key,
            json.dumps(orderbook, cls=DecimalEncoder),
            ex=int(self.ORDERBOOK_TTL.total_seconds()),
        )
    
    async def get_orderbook(
        self,
        platform: Platform,
        token_id: str,
    ) -> Optional[dict]:
        """Get cached order book."""
        key = self.ORDERBOOK_KEY.format(
            platform=platform.value,
            token_id=token_id,
        )
        data = await self._redis.get(key)
        return json.loads(data) if data else None
    
    # ========== Opportunities ==========
    
    async def set_opportunity(
        self,
        opportunity_id: str,
        data: dict,
    ) -> None:
        """Cache an opportunity."""
        key = self.OPPORTUNITY_KEY.format(id=opportunity_id)
        await self._redis.set(
            key,
            json.dumps(data, cls=DecimalEncoder),
            ex=int(self.OPPORTUNITY_TTL.total_seconds()),
        )
    
    async def get_active_opportunities(self) -> List[dict]:
        """Get all cached (active) opportunities."""
        pattern = "opportunity:*"
        opportunities = []
        
        async for key in self._redis.scan_iter(match=pattern):
            data = await self._redis.get(key)
            if data:
                opportunities.append(json.loads(data))
        
        return opportunities
    
    # ========== Pub/Sub for Real-time Updates ==========
    
    async def publish_opportunity(self, opportunity: dict) -> None:
        """Publish a new opportunity to subscribers."""
        await self._redis.publish(
            "opportunities",
            json.dumps(opportunity, cls=DecimalEncoder),
        )
    
    async def publish_price_update(
        self,
        platform: Platform,
        market_id: str,
        prices: Dict[str, Decimal],
    ) -> None:
        """Publish a price update."""
        await self._redis.publish(
            "price_updates",
            json.dumps({
                "platform": platform.value,
                "market_id": market_id,
                "prices": {k: str(v) for k, v in prices.items()},
            }),
        )
    
    # ========== State Management ==========
    
    async def set_circuit_breaker(self, active: bool, expires_at: Optional[str] = None) -> None:
        """Set circuit breaker state."""
        data = {"active": active, "expires_at": expires_at}
        await self._redis.set("circuit_breaker", json.dumps(data))
    
    async def get_circuit_breaker(self) -> dict:
        """Get circuit breaker state."""
        data = await self._redis.get("circuit_breaker")
        return json.loads(data) if data else {"active": False, "expires_at": None}
    
    async def increment_trade_count(self) -> int:
        """Increment daily trade counter."""
        key = "trades:today"
        count = await self._redis.incr(key)
        # Set expiry if this is first trade of day
        if count == 1:
            await self._redis.expire(key, 86400)  # 24 hours
        return count
