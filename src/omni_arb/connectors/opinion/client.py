"""Opinion exchange connector.

使用 Opinion OpenAPI 获取市场数据、订单簿和价格。
使用 Opinion CLOB SDK 进行交易操作（下单/撤单/持仓/余额）。

API 文档: https://docs.opinion.trade/developer-guide/opinion-open-api/overview
Base URL: https://proxy.opinion.trade:8443/openapi
Auth: apikey header
Rate limit: 15 req/s, max 20 items/page
"""

import asyncio
from datetime import datetime
from decimal import Decimal
from typing import List, Optional, Dict, Any

import aiohttp
import structlog

from omni_arb.connectors.base import BaseConnector
from omni_arb.connectors.opinion.models import (
    OpinionMarket,
    OpinionOrderBook,
    OpinionLatestPrice,
    OpinionOrder,
    OpinionPosition,
)
from omni_arb.models import UnifiedMarket, Outcome, Order, Platform, OrderStatus, OrderSide
from omni_arb.utils.config import PlatformConfig


logger = structlog.get_logger(__name__)


OPINION_BASE_URL = "https://proxy.opinion.trade:8443/openapi"
OPINION_HOST = "https://proxy.opinion.trade:8443"


class OpinionConnector(BaseConnector):
    """
    Connector for Opinion prediction market.
    
    - OpenAPI (aiohttp): 市场数据、订单簿、价格 (只读)
    - CLOB SDK (opinion_clob_sdk): 下单、撤单、持仓、余额 (交易)
    """
    
    platform = Platform.OPINION
    
    def __init__(self, config: PlatformConfig):
        super().__init__(config)
        self._api_session: Optional[aiohttp.ClientSession] = None
        self._sdk_client = None  # opinion_clob_sdk.Client
        self._trading_enabled: bool = False
        self._markets_cache: Dict[int, OpinionMarket] = {}
    
    async def initialize(self) -> None:
        """Initialize the connector (OpenAPI + optional SDK)."""
        if self._initialized:
            return
        
        api_key = self.config.api_key
        if not api_key:
            logger.warning(
                "No API key configured for Opinion. "
                "Set api_key_value in config or api_key_env."
            )
        
        # ---- OpenAPI session ----
        self._base_url = self.config.api_url or OPINION_BASE_URL
        self._base_url = self._base_url.rstrip("/")
        
        headers = {"Accept": "application/json"}
        if api_key:
            headers["apikey"] = api_key
        
        timeout = aiohttp.ClientTimeout(total=30)
        self._api_session = aiohttp.ClientSession(
            headers=headers,
            timeout=timeout,
        )
        
        # ---- SDK Client (for trading) ----
        private_key = self.config.private_key
        
        if private_key and api_key:
            try:
                # SDK requires Proxy Wallet Address (Safe Address).
                # Try to get from config (funder_address) or fetch from API.
                proxy_address = self.config.funder_address or ""
                
                if not proxy_address:
                    try:
                        logger.info("Fetching proxy wallet address from API...")
                        proxy_address = await self._fetch_proxy_address() or ""
                        if proxy_address:
                            logger.info("Fetched proxy address", address=proxy_address)
                    except Exception as e:
                        logger.warning("Failed to fetch proxy address", error=str(e))
                
                from opinion_clob_sdk import Client as OpinionSDKClient
                
                host = OPINION_HOST
                self._sdk_client = OpinionSDKClient(
                    host=host,
                    apikey=api_key,
                    private_key=private_key,
                    chain_id=56,  # BNB Chain
                    multi_sig_addr=proxy_address,
                )
                logger.info("Opinion SDK client initialized (trading available)")
            except ImportError:
                logger.warning(
                    "opinion_clob_sdk not installed. "
                    "Run: pip install opinion_clob_sdk"
                )
            except Exception as e:
                logger.error("Failed to init Opinion SDK client", error=str(e))
        else:
            if not private_key:
                logger.info("No private_key configured - trading disabled (read-only mode)")
        
        self._initialized = True
        logger.info(
            "Opinion connector initialized",
            base_url=self._base_url,
            has_api_key=bool(api_key),
            has_sdk=bool(self._sdk_client),
        )
    
    async def _authenticate(self) -> None:
        """Opinion uses header-based API key auth, handled in initialize."""
        pass
    
    async def close(self) -> None:
        """Close API session."""
        if self._api_session:
            await self._api_session.close()
            self._api_session = None
        self._sdk_client = None
        self._initialized = False
        logger.info("Opinion connector closed")
    
    @property
    def has_trading(self) -> bool:
        """Whether trading is available (SDK client initialized)."""
        return self._sdk_client is not None
    
    # ========== API Request Helper ==========
    
    async def _api_request(
        self,
        method: str,
        path: str,
        params: Optional[dict] = None,
    ) -> dict:
        """
        Make a request to Opinion OpenAPI.
        
        Returns the 'result' field from the response.
        Raises on non-zero error code.
        """
        if not self._api_session:
            raise RuntimeError("Opinion API session not initialized")
        
        async with self._api_session.request(
            method,
            f"{self._base_url}{path}",
            params=params,
        ) as resp:
            resp.raise_for_status()
            data = await resp.json()
        
        # Opinion API wraps in {"errno": 0, "errmsg": "", "result": {...}}
        # (文档说 code/msg, 实际返回 errno/errmsg, 兼容两种)
        code = data.get("errno", data.get("code", -1))
        if code != 0:
            msg = data.get("errmsg", data.get("msg", "Unknown error"))
            raise RuntimeError(f"Opinion API error (code={code}): {msg}")
        
        return data.get("result", {})
    
    async def _fetch_proxy_address(self) -> Optional[str]:
        """
        Fetch user's proxy wallet address (Safe address) from API.
        Required for SDK initialization.
        """
        try:
            # /openapi/user/auth returns {"result": {"walletAddress": "0x...", ...}}
            data = await self._api_request("GET", "/user/auth")
            return data.get("walletAddress")
        except Exception as e:
            logger.warning("Failed to fetch proxy address", error=str(e))
            return None
    
    def _require_sdk(self):
        """Raise if SDK client not available."""
        if not self._sdk_client:
            raise RuntimeError(
                "Trading requires private_key. "
                "Set private_key_value in config.yaml under opinion."
            )
    
    async def _run_sdk(self, func, *args, **kwargs) -> Any:
        """Run a synchronous SDK call in a thread pool."""
        self._require_sdk()
        return await asyncio.to_thread(func, *args, **kwargs)
    
    # ========== Market Data (OpenAPI) ==========
    
    async def get_markets(
        self,
        active_only: bool = True,
        limit: int = 20,
        page: int = 1,
        sort_by: int = 5,
        market_type: int = 2,
        **kwargs,
    ) -> List[UnifiedMarket]:
        """
        Fetch markets from Opinion API.
        
        Args:
            active_only: Only return active (status=activated) markets
            limit: Items per page (max 20)
            page: Page number (1-indexed)
            sort_by: Sort order:
                1=new, 2=ending soon,
                3=volume desc, 4=volume asc,
                5=volume24h desc, 6=volume24h asc,
                7=volume7d desc, 8=volume7d asc
            market_type: 0=Binary, 1=Categorical, 2=All
            
        Returns:
            List of markets in unified format.
        """
        try:
            params = {
                "page": page,
                "limit": min(limit, 20),  # API max is 20
                "sortBy": sort_by,
                "type": market_type,
            }
            if active_only:
                params["status"] = "activated"
            
            # Add any extra params (e.g. topicId)
            params.update(kwargs)
            
            result = await self._api_request("GET", "/market", params=params)
            
            markets = []
            for item in result.get("list", []):
                try:
                    om = OpinionMarket.from_api_response(item)
                    self._markets_cache[om.market_id] = om
                    
                    unified = self._to_unified_market(om)
                    markets.append(unified)
                except Exception as e:
                    logger.debug("Failed to parse Opinion market", error=str(e))
            
            total = result.get("total", 0)
            logger.info(
                "Fetched Opinion markets",
                page=page,
                count=len(markets),
                total=total,
            )
            return markets
            
        except Exception as e:
            logger.error("Failed to fetch Opinion markets", error=str(e))
            return []
    
    async def get_market(self, market_id: str) -> Optional[UnifiedMarket]:
        """Fetch a specific market by ID."""
        mid = int(market_id)
        
        # Check cache
        if mid in self._markets_cache:
            return self._to_unified_market(self._markets_cache[mid])
        
        try:
            result = await self._api_request("GET", f"/market/{market_id}")
            
            om = OpinionMarket.from_api_response(result)
            self._markets_cache[om.market_id] = om
            return self._to_unified_market(om)
            
        except Exception as e:
            logger.error("Failed to fetch Opinion market", market_id=market_id, error=str(e))
            return None

    async def get_categorical_market(self, market_id: str) -> Optional[UnifiedMarket]:
        """
        Fetch a specific categorical (multi-outcome) market by ID.
        Endpoint: /market/categorical/{id}
        """
        try:
            # Note: API usually returns the market object directly under 'result'
            result = await self._api_request("GET", f"/market/categorical/{market_id}")
            # Some endpoints wrap response in "data"
            if "data" in result and "marketId" not in result:
                result = result["data"]
            
            om = OpinionMarket.from_api_response(result)
            # Ensure it is treated as categorical. API often omits marketType for categorical markets.
            if om.child_markets: 
                om.market_type = 1
                
            self._markets_cache[om.market_id] = om
            return self._to_unified_market(om)
            
        except Exception as e:
            logger.error("Failed to fetch categorical market", market_id=market_id, error=str(e))
            return None
    
    async def get_raw_categorical_market(self, market_id: str) -> Optional[OpinionMarket]:
        """
        Fetch the raw OpinionMarket object (including No token IDs) for a categorical market.
        """
        try:
            result = await self._api_request("GET", f"/market/categorical/{market_id}")
            if "data" in result and "marketId" not in result:
                result = result["data"]
            
            om = OpinionMarket.from_api_response(result)
            if om.child_markets: 
                om.market_type = 1
            return om
        except Exception as e:
            logger.error("Failed to fetch raw categorical market", market_id=market_id, error=str(e))
            return None

    def _to_unified_market(self, om: OpinionMarket) -> UnifiedMarket:
        """Convert Opinion market to unified format."""
        outcomes = []
        
        if om.market_type == 0:
            # Binary market - has yes/no tokens directly
            if om.yes_token_id:
                outcomes.append(Outcome(
                    id=om.yes_token_id,
                    name=om.yes_label,
                    price=Decimal("0"),  # Price not included in market list
                ))
            if om.no_token_id:
                outcomes.append(Outcome(
                    id=om.no_token_id,
                    name=om.no_label,
                    price=Decimal("0"),
                ))
        elif om.market_type == 1 and om.child_markets:
            # Categorical market - each child is a binary sub-market
            for child in om.child_markets:
                if child.yes_token_id:
                    outcomes.append(Outcome(
                        id=child.yes_token_id,
                        name=child.market_title,
                        price=Decimal("0"),
                    ))
        
        created_at = None
        if om.created_at:
            try:
                created_at = datetime.fromtimestamp(om.created_at / 1000)
            except (ValueError, OSError):
                pass
        
        end_time = None
        if om.cutoff_at:
            try:
                end_time = datetime.fromtimestamp(om.cutoff_at / 1000)
            except (ValueError, OSError):
                pass
        
        return UnifiedMarket(
            platform=Platform.OPINION,
            market_id=str(om.market_id),
            question=om.market_title,
            description=om.rules or "",
            outcomes=outcomes,
            end_time=end_time,
            volume_24h=om.volume_24h,
            total_volume=om.volume,
            created_at=created_at,
            normalized_question=om.market_title.lower().strip(),
        )
    
    # ========== Order Book & Prices (OpenAPI) ==========
    
    async def get_order_book(self, token_id: str) -> Optional[OpinionOrderBook]:
        """Get order book for a token."""
        try:
            result = await self._api_request(
                "GET",
                "/token/orderbook",
                params={"token_id": token_id},
            )
            return OpinionOrderBook.from_api_response(result)
        except Exception as e:
            logger.error("Failed to fetch Opinion orderbook", token_id=token_id, error=str(e))
            return None
    
    async def get_price(self, token_id: str) -> Optional[OpinionLatestPrice]:
        """Get latest trade price for a token."""
        try:
            result = await self._api_request(
                "GET",
                "/token/latest-price",
                params={"token_id": token_id},
            )
            return OpinionLatestPrice.from_api_response(result)
        except Exception as e:
            logger.error("Failed to fetch Opinion price", token_id=token_id, error=str(e))
            return None
    
    async def get_price_history(
        self,
        token_id: str,
        interval: str = "1d",
        start_ts: Optional[int] = None,
        end_ts: Optional[int] = None,
    ) -> list:
        """Get historical price data for a token."""
        try:
            params = {
                "token_id": token_id,
                "interval": interval,
            }
            if start_ts is not None:
                params["startTs"] = start_ts
            if end_ts is not None:
                params["endTs"] = end_ts
            
            result = await self._api_request(
                "GET",
                "/token/price-history",
                params=params,
            )
            return result.get("history", [])
        except Exception as e:
            logger.error("Failed to fetch Opinion price history", token_id=token_id, error=str(e))
            return []
    
    # ========== Trading (CLOB SDK) ==========
    
    async def enable_trading(self) -> dict:
        """
        Enable trading by approving necessary tokens on-chain.
        Must be called once before placing orders.
        
        Returns:
            Dict with tx_hash, safe_tx_hash, return_value
        """
        result = await self._run_sdk(self._sdk_client.enable_trading)
        self._trading_enabled = True
        logger.info("Opinion trading enabled", result=str(result))
        return {"tx_hash": result[0], "safe_tx_hash": result[1], "return_value": result[2]}
    
    async def place_order(self, order: Order) -> Order:
        """
        Place an order via CLOB SDK.
        
        Uses order.token_id, order.price, order.size, order.side.
        """
        self._require_sdk()
        
        try:
            from opinion_clob_sdk.chain.py_order_utils.model.order import PlaceOrderDataInput
            from opinion_clob_sdk.chain.py_order_utils.model.sides import OrderSide as SDKOrderSide
            
            # Determine side
            sdk_side = SDKOrderSide.BUY if order.side == OrderSide.BUY else SDKOrderSide.SELL
            
            # Build order input
            order_input = PlaceOrderDataInput(
                marketId=int(order.market_id),
                tokenId=order.token_id,
                price=str(order.price),
                side=sdk_side,
                orderType=2,  # Limit order
            )
            
            # Set amount based on side
            if sdk_side == SDKOrderSide.BUY:
                order_input.makerAmountInQuoteToken = str(order.size)
            else:
                order_input.makerAmountInBaseToken = str(order.size)
            
            logger.info(
                "Placing Opinion order",
                market_id=order.market_id,
                side=order.side.value,
                price=str(order.price),
                size=str(order.size),
            )
            
            result = await self._run_sdk(self._sdk_client.place_order, order_input)
            
            # Parse result
            order.platform_order_id = str(getattr(result, "order_id", "") or "")
            order.status = OrderStatus.SUBMITTED
            logger.info("Opinion order placed", result=str(result))
            return order
            
        except Exception as e:
            order.status = OrderStatus.FAILED
            order.error_message = str(e)
            logger.error("Failed to place Opinion order", error=str(e))
            return order
    
    async def place_limit_order(
        self,
        market_id: int,
        token_id: str,
        price: str,
        amount: str,
        side: str = "buy",
    ) -> Any:
        """
        Place a limit order (simplified interface).
        
        Args:
            market_id: Market ID
            token_id: Token ID to buy/sell
            price: Price (e.g. "0.50")
            amount: Amount in USDC (buy) or shares (sell)
            side: "buy" or "sell"
            
        Returns:
            SDK response
        """
        from opinion_clob_sdk.chain.py_order_utils.model.order import PlaceOrderDataInput
        from opinion_clob_sdk.chain.py_order_utils.model.sides import OrderSide as SDKOrderSide
        
        sdk_side = SDKOrderSide.BUY if side.lower() == "buy" else SDKOrderSide.SELL
        
        order_input = PlaceOrderDataInput(
            marketId=market_id,
            tokenId=token_id,
            price=price,
            side=sdk_side,
            orderType=2,  # Limit
        )
        
        if sdk_side == SDKOrderSide.BUY:
            order_input.makerAmountInQuoteToken = amount
        else:
            order_input.makerAmountInBaseToken = amount
        
        logger.info(
            "Placing limit order",
            market_id=market_id,
            side=side,
            price=price,
            amount=amount,
        )
        
        result = await self._run_sdk(self._sdk_client.place_order, order_input)
        logger.info("Limit order placed", result=str(result))
        return result
    
    async def place_market_order(
        self,
        market_id: int,
        token_id: str,
        amount: str,
        side: str = "buy",
    ) -> Any:
        """
        Place a market order (simplified interface).
        
        Args:
            market_id: Market ID
            token_id: Token ID
            amount: Amount in USDC (buy) or shares (sell)
            side: "buy" or "sell"
        """
        from opinion_clob_sdk.chain.py_order_utils.model.order import PlaceOrderDataInput
        from opinion_clob_sdk.chain.py_order_utils.model.sides import OrderSide as SDKOrderSide
        
        sdk_side = SDKOrderSide.BUY if side.lower() == "buy" else SDKOrderSide.SELL
        
        order_input = PlaceOrderDataInput(
            marketId=market_id,
            tokenId=token_id,
            side=sdk_side,
            orderType=1,  # Market
        )
        
        if sdk_side == SDKOrderSide.BUY:
            order_input.makerAmountInQuoteToken = amount
        else:
            order_input.makerAmountInBaseToken = amount
        
        result = await self._run_sdk(self._sdk_client.place_order, order_input)
        logger.info("Market order placed", result=str(result))
        return result
    
    async def cancel_order(self, order_id: str) -> bool:
        """Cancel a single order by ID."""
        try:
            await self._run_sdk(self._sdk_client.cancel_order, order_id)
            logger.info("Opinion order cancelled", order_id=order_id)
            return True
        except Exception as e:
            logger.error("Failed to cancel Opinion order", order_id=order_id, error=str(e))
            return False
    
    async def cancel_all_orders(self, market_id: Optional[int] = None) -> Any:
        """Cancel all open orders, optionally filtered by market."""
        try:
            result = await self._run_sdk(
                self._sdk_client.cancel_all_orders,
                market_id=market_id,
            )
            logger.info("All orders cancelled", market_id=market_id, result=str(result))
            return result
        except Exception as e:
            logger.error("Failed to cancel all orders", error=str(e))
            raise
    
    async def get_order_status(self, order_id: str) -> Optional[Order]:
        """Get order detail by ID."""
        try:
            result = await self._run_sdk(self._sdk_client.get_order_by_id, order_id)
            logger.info("Got order detail", order_id=order_id)
            return result
        except Exception as e:
            logger.error("Failed to get order status", order_id=order_id, error=str(e))
            return None
    
    async def get_my_orders(
        self,
        market_id: int = 0,
        status: str = "",
        limit: int = 20,
        page: int = 1,
    ) -> List[OpinionOrder]:
        """
        Get user's orders.
        
        Args:
            market_id: Filter by market (0 = all)
            status: Filter by status (e.g. "1" for pending, "1,2" for pending+filled)
            limit: Items per page
            page: Page number
        """
        try:
            result = await self._run_sdk(
                self._sdk_client.get_my_orders,
                market_id=market_id,
                status=status,
                limit=limit,
                page=page,
            )
            
            # Parse SDK response
            orders = []
            items = self._extract_list(result)
            for item in items:
                try:
                    orders.append(OpinionOrder.from_sdk_response(item))
                except Exception as e:
                    logger.debug("Failed to parse order", error=str(e))
            
            return orders
            
        except Exception as e:
            logger.error("Failed to get orders", error=str(e))
            return []
    
    async def get_my_positions(
        self,
        market_id: int = 0,
        limit: int = 20,
        page: int = 1,
    ) -> List[OpinionPosition]:
        """Get user's positions."""
        try:
            result = await self._run_sdk(
                self._sdk_client.get_my_positions,
                market_id=market_id,
                page=page,
                limit=limit,
            )
            
            positions = []
            items = self._extract_list(result)
            for item in items:
                try:
                    positions.append(OpinionPosition.from_sdk_response(item))
                except Exception as e:
                    logger.debug("Failed to parse position", error=str(e))
            
            return positions
            
        except Exception as e:
            logger.error("Failed to get positions", error=str(e))
            return []
    
    async def get_balance(self) -> dict:
        """Get user's token balances."""
        try:
            result = await self._run_sdk(self._sdk_client.get_my_balances)
            logger.info("Got balances", result=str(result)[:200])
            
            # Try to extract balance info from SDK response
            if hasattr(result, "to_dict"):
                return result.to_dict()
            if isinstance(result, dict):
                return result
            return {"raw": str(result)}
            
        except Exception as e:
            logger.error("Failed to get balance", error=str(e))
            return {}
    
    async def get_fee_rates(self, token_id: str) -> Any:
        """Get fee rates for a token."""
        try:
            return await self._run_sdk(self._sdk_client.get_fee_rates, token_id)
        except Exception as e:
            logger.error("Failed to get fee rates", error=str(e))
            return None
    
    # ========== Helpers ==========
    
    def _extract_list(self, result) -> list:
        """Extract list items from SDK response (handles various formats)."""
        if isinstance(result, list):
            return result
        
        # SDK response objects may have .result.list or .list
        if hasattr(result, "result"):
            inner = result.result
            if hasattr(inner, "list"):
                return inner.list or []
            if isinstance(inner, dict):
                return inner.get("list", [])
        
        if hasattr(result, "list"):
            return result.list or []
        
        if isinstance(result, dict):
            r = result.get("result", result)
            if isinstance(r, dict):
                return r.get("list", [])
            return []
        
        return []

