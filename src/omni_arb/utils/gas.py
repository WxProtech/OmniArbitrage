"""
Polygon Gas Price Fetcher.

Fetches real-time gas prices from Polygon network for accurate mock trading simulation.

Usage:
    gas_fetcher = PolygonGasFetcher()
    gas_fee = await gas_fetcher.get_transaction_fee()  # Returns fee in USDC
"""

import aiohttp
import structlog
from decimal import Decimal
from typing import Optional

logger = structlog.get_logger(__name__)


# Polygon 交易预估 gas limit (CLOB order 大约这个值)
ESTIMATED_GAS_LIMIT = 150_000

# MATIC 价格缓存时间 (秒)
MATIC_PRICE_CACHE_SECONDS = 60


class PolygonGasFetcher:
    """
    获取 Polygon 链上的实时 gas 价格。
    
    计算公式: gas_fee_usdc = gas_price_gwei * gas_limit * matic_price_usdc / 1e9
    """
    
    def __init__(self):
        self._matic_price_cache: Optional[Decimal] = None
        self._matic_price_timestamp: float = 0
    
    async def get_gas_price_gwei(self) -> Decimal:
        """
        获取当前 gas 价格 (Gwei)。
        
        使用 Polygon Gas Station API。
        """
        try:
            async with aiohttp.ClientSession() as session:
                async with session.get(
                    "https://gasstation.polygon.technology/v2",
                    timeout=aiohttp.ClientTimeout(total=5),
                ) as resp:
                    if resp.status == 200:
                        data = await resp.json()
                        # 使用 "fast" 档位的 maxFee
                        gas_price = Decimal(str(data["fast"]["maxFee"]))
                        logger.debug("Fetched Polygon gas price", gas_price_gwei=float(gas_price))
                        return gas_price
                    else:
                        logger.warning("Failed to fetch gas price", status=resp.status)
                        return Decimal("50")  # 默认 50 Gwei
        except Exception as e:
            logger.warning("Error fetching gas price", error=str(e))
            return Decimal("50")  # 默认 50 Gwei
    
    async def get_matic_price_usdc(self) -> Decimal:
        """
        获取 MATIC/USDC 价格。
        
        优先使用 Binance API，失败则使用 CoinGecko。
        """
        import time
        
        # 检查缓存
        if (self._matic_price_cache is not None and 
            time.time() - self._matic_price_timestamp < MATIC_PRICE_CACHE_SECONDS):
            return self._matic_price_cache
        
        # 尝试 Binance API
        try:
            async with aiohttp.ClientSession() as session:
                async with session.get(
                    "https://api.binance.com/api/v3/ticker/price",
                    params={"symbol": "MATICUSDT"},
                    timeout=aiohttp.ClientTimeout(total=5),
                ) as resp:
                    if resp.status == 200:
                        data = await resp.json()
                        price = Decimal(str(data["price"]))
                        
                        # 更新缓存
                        self._matic_price_cache = price
                        self._matic_price_timestamp = time.time()
                        
                        logger.debug("Fetched MATIC price from Binance", matic_usdc=float(price))
                        return price
        except Exception as e:
            logger.debug("Binance API failed, trying CoinGecko", error=str(e))
        
        # 尝试 CoinGecko API
        try:
            async with aiohttp.ClientSession() as session:
                async with session.get(
                    "https://api.coingecko.com/api/v3/simple/price",
                    params={"ids": "matic-network", "vs_currencies": "usd"},
                    timeout=aiohttp.ClientTimeout(total=5),
                ) as resp:
                    if resp.status == 200:
                        data = await resp.json()
                        if "matic-network" in data and "usd" in data["matic-network"]:
                            price = Decimal(str(data["matic-network"]["usd"]))
                            
                            self._matic_price_cache = price
                            self._matic_price_timestamp = time.time()
                            
                            logger.debug("Fetched MATIC price from CoinGecko", matic_usdc=float(price))
                            return price
        except Exception as e:
            logger.warning("All MATIC price APIs failed", error=str(e))
        
        logger.warning("Using default MATIC price")
        return Decimal("0.40")  # 默认 $0.40
    
    async def get_transaction_fee(
        self,
        gas_limit: int = ESTIMATED_GAS_LIMIT,
    ) -> Decimal:
        """
        计算一笔交易的 gas 费用 (USDC)。
        
        Args:
            gas_limit: Gas 限制, 默认 150000
            
        Returns:
            交易费用 (USDC)
        """
        gas_price_gwei = await self.get_gas_price_gwei()
        matic_price = await self.get_matic_price_usdc()
        
        # gas_fee = gas_price (Gwei) * gas_limit / 1e9 (转 MATIC) * matic_price (USDC)
        gas_fee_matic = gas_price_gwei * Decimal(str(gas_limit)) / Decimal("1e9")
        gas_fee_usdc = gas_fee_matic * matic_price
        
        logger.info(
            "Calculated gas fee",
            gas_price_gwei=float(gas_price_gwei),
            gas_limit=gas_limit,
            matic_price=float(matic_price),
            gas_fee_usdc=float(gas_fee_usdc),
        )
        
        return gas_fee_usdc


# 全局实例
_gas_fetcher: Optional[PolygonGasFetcher] = None


def get_gas_fetcher() -> PolygonGasFetcher:
    """获取全局 gas fetcher 实例"""
    global _gas_fetcher
    if _gas_fetcher is None:
        _gas_fetcher = PolygonGasFetcher()
    return _gas_fetcher
