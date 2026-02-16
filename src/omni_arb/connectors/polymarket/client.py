"""Polymarket CLOB and Gamma API client.

This connector uses:
- Gamma API (gamma-api.polymarket.com) for market discovery (no auth required)
- CLOB API via py-clob-client SDK for trading operations (auth required)
"""

from datetime import datetime
from decimal import Decimal
from typing import List, Optional, Dict

import aiohttp
import structlog

from py_clob_client.client import ClobClient
from py_clob_client.clob_types import OrderArgs, OrderType as ClobOrderType

from omni_arb.connectors.base import BaseConnector
from omni_arb.connectors.polymarket.models import (
    PolymarketMarket,
    OrderBook,
    PolymarketOrder,
    Side,
    OrderType,
)
from omni_arb.connectors.polymarket.auth import (
    ApiCredentials,
    POLYGON_CHAIN_ID,
    SIGNATURE_TYPE_POLY,
)
from omni_arb.models import UnifiedMarket, Outcome, Order, Platform, OrderStatus, OrderSide
from omni_arb.utils.config import PlatformConfig


logger = structlog.get_logger(__name__)


# Polymarket API endpoints
CLOB_BASE_URL = "https://clob.polymarket.com"
GAMMA_BASE_URL = "https://gamma-api.polymarket.com"


class PolymarketConnector(BaseConnector):
    """
    Connector for Polymarket prediction market.
    
    Polymarket has two main APIs:
    - CLOB API (clob.polymarket.com): Trading, order book, prices
    - Gamma API (gamma-api.polymarket.com): Market discovery, metadata
    
    Market data fetching does NOT require authentication.
    Trading requires authentication via py-clob-client SDK.
    """
    
    platform = Platform.POLYMARKET
    
    def __init__(self, config: PlatformConfig):
        super().__init__(config)
        self._credentials: Optional[ApiCredentials] = None
        self._gamma_session: Optional[aiohttp.ClientSession] = None
        self._clob_client: Optional[ClobClient] = None
        self._wallet_address: Optional[str] = None
        
        # Cache
        self._markets_cache: Dict[str, PolymarketMarket] = {}
        self._orderbooks_cache: Dict[str, OrderBook] = {}
    
    async def initialize(self) -> None:
        """Initialize the connector with API sessions."""
        if self._initialized:
            return
        
        # Create session for Gamma API (market discovery - no auth needed)
        timeout = aiohttp.ClientTimeout(total=30)
        self._gamma_session = aiohttp.ClientSession(
            base_url=GAMMA_BASE_URL,
            timeout=timeout,
        )
        
        # Initialize CLOB client
        # Level 0: No auth - allows access to public endpoints (prices, orderbook)
        self._clob_client = ClobClient(host=CLOB_BASE_URL)
        
        # Authenticate if private key is available (upgrades to Level 2)
        await self._authenticate()
        
        self._initialized = True
        logger.info("Polymarket connector initialized")
    
    async def _authenticate(self) -> None:
        """
        Initialize authenticated client for trading.
        
        Polymarket architecture:
        - Private key: REQUIRED for order signing (every order needs signature)
        - API credentials: For HTTP authentication (optional, will derive from private_key if not provided)
        
        Both are needed for trading, but private_key is the foundation.
        """
        private_key = self.config.private_key
        
        if not private_key:
            logger.warning(
                "No private_key configured for Polymarket. "
                "Read-only mode (no trading). "
                "Trading requires private_key for order signing."
            )
            return
        
        # Ensure proper format
        if not private_key.startswith("0x"):
            private_key = "0x" + private_key
        
        try:
            # Step 1: Initialize client with private key (Level 1)
            self._clob_client = ClobClient(
                host=CLOB_BASE_URL,
                chain_id=POLYGON_CHAIN_ID,
                key=private_key,
            )
            eoa_address = self._clob_client.get_address()
            
            # Use configured funder_address (proxy wallet) or fallback to EOA address
            # For Magic/Email login users, funder_address is different from EOA
            self._wallet_address = self.config.funder_address or eoa_address
            
            if self.config.funder_address:
                logger.info(
                    "Using proxy wallet (funder) address",
                    eoa_address=eoa_address,
                    funder_address=self._wallet_address,
                )
            
            # Step 2: Get API credentials (use provided or derive from private_key)
            clob_creds = await self._get_or_derive_api_creds(private_key)
            
            # Step 3: Reinitialize as Level 2 client with full authentication
            self._clob_client = ClobClient(
                host=CLOB_BASE_URL,
                chain_id=POLYGON_CHAIN_ID,
                key=private_key,
                creds=clob_creds,
                signature_type=SIGNATURE_TYPE_POLY,
                funder=self._wallet_address,
            )
            
            logger.info(
                "Polymarket fully authenticated",
                address=self._wallet_address,
                api_key_prefix=self._credentials.api_key[:8] + "..." if self._credentials else "N/A"
            )
            
        except Exception as e:
            logger.error("Failed to authenticate with Polymarket", error=str(e))
            # Keep Level 0 client for read-only access
            self._clob_client = ClobClient(host=CLOB_BASE_URL)
    
    async def _get_or_derive_api_creds(self, private_key: str):
        """
        Get API credentials: use provided credentials or derive from private_key.
        
        Args:
            private_key: The private key (already formatted with 0x prefix)
            
        Returns:
            ApiCreds object for the SDK
        """
        from py_clob_client.clob_types import ApiCreds
        
        # Option 1: Use directly provided API credentials
        if self.config.has_api_credentials():
            logger.info("Using provided API credentials")
            clob_creds = ApiCreds(
                api_key=self.config.api_key,
                api_secret=self.config.api_secret,
                api_passphrase=self.config.api_passphrase,
            )
            self._credentials = ApiCredentials(
                api_key=self.config.api_key,
                api_secret=self.config.api_secret,
                api_passphrase=self.config.api_passphrase,
            )
            return clob_creds
        
        # Option 2: Derive from private key
        logger.info("Deriving API credentials from private key")
        level1_client = ClobClient(
            host=CLOB_BASE_URL,
            chain_id=POLYGON_CHAIN_ID,
            key=private_key,
        )
        clob_creds = level1_client.create_or_derive_api_creds()
        self._credentials = ApiCredentials.from_clob_creds(clob_creds)
        
        return clob_creds
    
    async def close(self) -> None:
        """Close all sessions."""
        if self._gamma_session:
            await self._gamma_session.close()
            self._gamma_session = None
        self._clob_client = None
        self._initialized = False
        logger.info("Polymarket connector closed")
    
    # ========== Market Data (Gamma API - No Auth) ==========
    
    async def get_markets(
        self,
        active_only: bool = True,
        limit: int = 100,
        offset: int = 0
    ) -> List[UnifiedMarket]:
        """
        Fetch markets from Gamma API.
        
        Args:
            active_only: Only return active markets
            limit: Maximum number of markets to return
            offset: Pagination offset
            
        Returns:
            List of markets in unified format.
        """
        try:
            params = {
                "limit": limit,
                "offset": offset,
            }
            if active_only:
                params["active"] = "true"
                params["closed"] = "false"
            
            data = await self._gamma_request("GET", "/markets", params=params)
            
            markets = []
            for item in data if isinstance(data, list) else data.get("markets", []):
                try:
                    pm_market = PolymarketMarket.from_api_response(item)
                    self._markets_cache[pm_market.condition_id] = pm_market
                    
                    unified = self._to_unified_market(pm_market)
                    markets.append(unified)
                except Exception as e:
                    logger.debug("Failed to parse market", error=str(e))
            
            logger.info("Fetched Polymarket markets", count=len(markets))
            return markets
            
        except Exception as e:
            logger.error("Failed to fetch Polymarket markets", error=str(e))
            return []
    
    async def get_market(self, market_id: str) -> Optional[UnifiedMarket]:
        """Fetch a specific market by condition ID or slug."""
        # Check cache first
        if market_id in self._markets_cache:
            return self._to_unified_market(self._markets_cache[market_id])
        
        try:
            # Determine if it's a slug (contains hyphens, no 0x prefix) or condition_id
            is_slug = '-' in market_id and not market_id.startswith('0x')
            
            if is_slug:
                # Query by slug
                data = await self._gamma_request(
                    "GET", "/markets", 
                    params={"slug": market_id}
                )
            else:
                # Query by condition_id
                data = await self._gamma_request(
                    "GET", "/markets", 
                    params={"condition_ids": market_id}
                )
            
            # API returns a list
            markets = data if isinstance(data, list) else []
            if markets:
                pm_market = PolymarketMarket.from_api_response(markets[0])
                self._markets_cache[pm_market.condition_id] = pm_market
                return self._to_unified_market(pm_market)
            
            return None
            
        except Exception as e:
            logger.error("Failed to fetch market", market_id=market_id, error=str(e))
            return None
    
    def _to_unified_market(self, pm_market: PolymarketMarket) -> UnifiedMarket:
        """Convert Polymarket market to unified format."""
        outcomes = []
        for token in pm_market.tokens:
            outcomes.append(Outcome(
                id=token.token_id,
                name=token.outcome,
                price=token.price,
                liquidity=pm_market.liquidity / len(pm_market.tokens) if pm_market.tokens else Decimal("0"),
            ))
        
        end_time = None
        if pm_market.end_date_iso:
            try:
                end_time = datetime.fromisoformat(
                    pm_market.end_date_iso.replace("Z", "+00:00")
                )
            except ValueError:
                pass
        
        return UnifiedMarket(
            platform=Platform.POLYMARKET,
            market_id=pm_market.condition_id,
            question=pm_market.question,
            description=pm_market.description,
            outcomes=outcomes,
            order_min_size=int(pm_market.order_min_size) if pm_market.order_min_size is not None else None,
            order_price_min_tick_size=pm_market.order_price_min_tick_size,
            end_time=end_time,
            volume_24h=pm_market.volume_24hr,
            total_volume=pm_market.volume,
            normalized_question=pm_market.question.lower().strip(),
            tags=pm_market.tags,
        )
    
    # ========== Order Book & Prices (CLOB API - No Auth) ==========
    
    async def get_order_book(self, token_id: str) -> Optional[OrderBook]:
        """
        Get order book for a token.
        
        Args:
            token_id: The token ID (outcome ID)
            
        Returns:
            OrderBook with bids and asks.
        """
        try:
            if not self._clob_client:
                raise RuntimeError("CLOB client not initialized")
            
            # Use SDK method - no auth needed for orderbook
            data = self._clob_client.get_order_book(token_id)
            
            # Debug: print raw response
            print(f"   [DEBUG] OrderBook raw data type: {type(data)}")
            if hasattr(data, 'bids'):
                print(f"   [DEBUG] bids count: {len(data.bids) if data.bids else 0}")
                if data.bids:
                    print(f"   [DEBUG] first bid: {data.bids[0]}")
            
            orderbook = OrderBook.from_api_response(token_id, data)
            self._orderbooks_cache[token_id] = orderbook
            
            return orderbook
            
        except Exception as e:
            error_str = str(e)
            if "status_code=404" in error_str and "No orderbook" in error_str:
                logger.debug("Orderbook not found (inactive market)", token_id=token_id)
            else:
                logger.error("Failed to fetch order book", token_id=token_id, error=error_str)
            return None
    
    async def get_price(self, token_id: str, side: str = "buy") -> Optional[Decimal]:
        """Get current price for a token."""
        try:
            if not self._clob_client:
                raise RuntimeError("CLOB client not initialized")
            
            price = self._clob_client.get_price(token_id, side)
            return Decimal(str(price)) if price else None
            
        except Exception as e:
            logger.error("Failed to fetch price", token_id=token_id, error=str(e))
            return None
    
    async def get_midpoint(self, token_id: str) -> Optional[Decimal]:
        """Get midpoint price for a token."""
        try:
            if not self._clob_client:
                raise RuntimeError("CLOB client not initialized")
            
            mid = self._clob_client.get_midpoint(token_id)
            return Decimal(str(mid)) if mid else None
            
        except Exception as e:
            logger.error("Failed to fetch midpoint", token_id=token_id, error=str(e))
            return None
    
    # ========== Trading (CLOB API - Authenticated via SDK) ==========
    
    async def place_order(self, order: Order) -> Order:
        """
        Place an order on Polymarket.
        
        Converts our Order model to Polymarket format and submits via SDK.
        """
        if not self._credentials or not self._clob_client:
            order.status = OrderStatus.FAILED
            order.error_message = "Not authenticated - no API credentials"
            return order
        
        try:
            # Convert side
            side = "BUY" if order.side == OrderSide.BUY else "SELL"
            
            # Create order args
            # Note: token_id is the outcome/asset we're trading
            order_args = OrderArgs(
                token_id=order.outcome,  # outcome is token_id for Polymarket
                price=float(order.price),
                size=float(order.size),
                side=side,
            )
            
            # Debug: log order details
            logger.debug(
                "Creating order",
                token_id=order.outcome[:40] + "...",
                side=side,
                price=float(order.price),
                size=float(order.size),
            )
            
            # Create and post order via SDK
            response = self._clob_client.create_and_post_order(order_args)
            
            # Update order with response
            order.tx_hash = response.get("orderID") or response.get("order_id")
            order.status = OrderStatus.SUBMITTED
            
            logger.info(
                "Order placed on Polymarket",
                order_id=order.id,
                pm_order_id=order.tx_hash,
            )
            
            return order
            
        except Exception as e:
            order.status = OrderStatus.FAILED
            order.error_message = str(e)
            logger.error("Failed to place order", order_id=order.id, error=str(e))
            return order
    
    async def cancel_order(self, order_id: str) -> bool:
        """Cancel an order on Polymarket."""
        if not self._credentials or not self._clob_client:
            logger.error("Cannot cancel order - not authenticated")
            return False
        
        try:
            self._clob_client.cancel(order_id)
            logger.info("Order cancelled", order_id=order_id)
            return True
            
        except Exception as e:
            logger.error("Failed to cancel order", order_id=order_id, error=str(e))
            return False
    
    async def get_order_status(self, order_id: str) -> Optional[Order]:
        """Get order status from Polymarket."""
        if not self._credentials or not self._clob_client:
            logger.error("Cannot get order status - not authenticated")
            return None
        
        try:
            order_data = self._clob_client.get_order(order_id)
            if order_data:
                # Convert to our Order model
                return Order(
                    id=order_id,
                    platform=Platform.POLYMARKET,
                    market_id=order_data.get("asset_id", ""),
                    outcome=order_data.get("token_id", ""),
                    side=OrderSide.BUY if order_data.get("side") == "BUY" else OrderSide.SELL,
                    price=Decimal(str(order_data.get("price", 0))),
                    size=Decimal(str(order_data.get("original_size", 0))),
                    status=self._map_order_status(order_data.get("status", "")),
                    tx_hash=order_id,
                )
            return None
            
        except Exception as e:
            logger.error("Failed to get order status", order_id=order_id, error=str(e))
            return None
    
    def _map_order_status(self, pm_status: str) -> OrderStatus:
        """Map Polymarket order status to our OrderStatus."""
        status_map = {
            "live": OrderStatus.SUBMITTED,
            "matched": OrderStatus.FILLED,
            "cancelled": OrderStatus.CANCELLED,
        }
        return status_map.get(pm_status.lower(), OrderStatus.PENDING)
    
    async def get_open_orders(self) -> List[Order]:
        """Get all open orders."""
        if not self._credentials or not self._clob_client:
            logger.error("Cannot get open orders - not authenticated")
            return []
        
        try:
            orders_data = self._clob_client.get_orders()
            orders = []
            for od in orders_data:
                orders.append(Order(
                    id=od.get("id", ""),
                    platform=Platform.POLYMARKET,
                    market_id=od.get("asset_id", ""),
                    outcome=od.get("token_id", ""),
                    side=OrderSide.BUY if od.get("side") == "BUY" else OrderSide.SELL,
                    price=Decimal(str(od.get("price", 0))),
                    size=Decimal(str(od.get("original_size", 0))),
                    status=self._map_order_status(od.get("status", "")),
                    tx_hash=od.get("id", ""),
                ))
            return orders
            
        except Exception as e:
            logger.error("Failed to get open orders", error=str(e))
            return []
    
    async def get_balance(self) -> dict:
        """Get USDC balance and allowance."""
        if not self._credentials or not self._clob_client:
            return {"USDC": Decimal("0")}
        
        try:
            from py_clob_client.clob_types import BalanceAllowanceParams
            
            # Use string 'COLLATERAL' directly - SDK's AssetType uses `enumerate` wrongly
            params = BalanceAllowanceParams(asset_type="COLLATERAL")
            
            # First, update/sync balance from chain to CLOB system
            try:
                self._clob_client.update_balance_allowance(params)
                logger.debug("Balance synced from chain")
            except Exception as e:
                logger.warning("Failed to sync balance (non-fatal)", error=str(e))
            
            # Then fetch the balance
            balance_data = self._clob_client.get_balance_allowance(params)
            
            # Debug: print raw response
            print(f"   [DEBUG] Balance API raw response: {balance_data}")
            
            if hasattr(balance_data, 'get'):
                balance_raw = balance_data.get("balance", 0)
            else:
                balance_raw = getattr(balance_data, 'balance', 0) or 0
            
            # USDC has 6 decimals, convert from raw to human-readable
            usdc_decimals = Decimal("1000000")  # 10^6
            balance = Decimal(str(balance_raw)) / usdc_decimals
            
            return {
                "USDC": balance,
                "USDC_raw": Decimal(str(balance_raw)),  # Keep raw value for reference
            }
        except Exception as e:
            logger.error("Failed to get balance", error=str(e))
            return {"USDC": Decimal("0")}
    
    # ========== API Helpers ==========
    
    async def _gamma_request(
        self,
        method: str,
        path: str,
        params: Optional[dict] = None
    ) -> dict:
        """Make a request to the Gamma API (unauthenticated)."""
        if not self._gamma_session:
            raise RuntimeError("Gamma session not initialized")
        
        async with self._gamma_session.request(
            method,
            path,
            params=params
        ) as resp:
            resp.raise_for_status()
            return await resp.json()
