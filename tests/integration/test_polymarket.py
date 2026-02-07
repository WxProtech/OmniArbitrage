"""
Integration tests for Polymarket connector.

These tests verify that the Polymarket APIs are working correctly.
Supports loading config from existing config file - no need to manually set env vars!

Usage:
    # Run with default config search paths
    pytest tests/integration/test_polymarket.py -v
    
    # Specify config file path
    OMNI_ARB_CONFIG=/path/to/config.yaml pytest tests/integration/test_polymarket.py -v
    
    # Run only read-only tests (no auth needed)
    pytest tests/integration/test_polymarket.py -v -k "read"
    
    # Quick test via script
    python tests/integration/test_polymarket.py
    python tests/integration/test_polymarket.py --config /path/to/config.yaml
"""

import os
import asyncio
import argparse
import pytest
from decimal import Decimal
from typing import Optional

from omni_arb.connectors.polymarket import PolymarketConnector
from omni_arb.connectors.polymarket.models import OrderBook
from omni_arb.utils.config import load_config, PlatformConfig
from omni_arb.models import UnifiedMarket, Platform


# ============================================================
# Config Loading Helper
# ============================================================

def get_polymarket_config(config_path: Optional[str] = None) -> PlatformConfig:
    """
    Load Polymarket config from config file.
    
    Priority:
    1. Explicit config_path parameter
    2. OMNI_ARB_CONFIG environment variable
    3. Default search paths (~/.omni_arb/config.yaml, ./config/config.yaml, etc.)
    """
    config = load_config(config_path)
    return config.platforms.polymarket


# ============================================================
# Fixtures
# ============================================================

@pytest.fixture(scope="module")
def polymarket_config():
    """Load Polymarket config from config file."""
    config_path = os.getenv("OMNI_ARB_CONFIG")
    return get_polymarket_config(config_path)


@pytest.fixture
def read_only_config():
    """Config without authentication - for read-only tests."""
    return PlatformConfig(
        enabled=True,
        api_url="https://clob.polymarket.com",
        chain_id=137,
    )


@pytest.fixture
async def read_only_connector(read_only_config):
    """Connector without auth for read-only operations."""
    connector = PolymarketConnector(read_only_config)
    await connector.initialize()
    yield connector
    await connector.close()


@pytest.fixture
async def authenticated_connector(polymarket_config):
    """Connector with auth loaded from config file."""
    if not polymarket_config.private_key:
        pytest.skip(
            "No private_key in config - skipping authenticated tests. "
            "Set private_key_env and the corresponding env var in your config."
        )
    
    connector = PolymarketConnector(polymarket_config)
    await connector.initialize()
    yield connector
    await connector.close()


# ============================================================
# Read-Only Tests (No Authentication Required)
# ============================================================

class TestReadOnlyOperations:
    """Tests that don't require authentication."""
    
    @pytest.mark.asyncio
    async def test_initialize_connector(self, read_only_config):
        """Test connector initialization without auth."""
        connector = PolymarketConnector(read_only_config)
        
        await connector.initialize()
        
        assert connector._initialized is True
        assert connector._gamma_session is not None
        assert connector._clob_client is not None
        # No credentials in read-only mode
        assert connector._credentials is None
        
        await connector.close()
    
    @pytest.mark.asyncio
    async def test_get_markets(self, read_only_connector):
        """Test fetching markets from Gamma API."""
        markets = await read_only_connector.get_markets(limit=5)
        
        assert isinstance(markets, list)
        assert len(markets) > 0
        assert len(markets) <= 5
        
        # Check first market structure
        market = markets[0]
        assert isinstance(market, UnifiedMarket)
        assert market.platform == Platform.POLYMARKET
        assert market.market_id is not None
        assert market.question is not None
        assert len(market.outcomes) > 0
        
        print(f"\n✅ Fetched {len(markets)} markets")
        print(f"   First market: {market.question[:60]}...")
    
    @pytest.mark.asyncio
    async def test_get_markets_with_pagination(self, read_only_connector):
        """Test market pagination."""
        # First page
        page1 = await read_only_connector.get_markets(limit=3, offset=0)
        # Second page
        page2 = await read_only_connector.get_markets(limit=3, offset=3)
        
        assert len(page1) > 0
        assert len(page2) > 0
        
        # Pages should be different
        page1_ids = {m.market_id for m in page1}
        page2_ids = {m.market_id for m in page2}
        assert page1_ids != page2_ids
        
        print(f"\n✅ Pagination works - Page1: {len(page1)}, Page2: {len(page2)}")
    
    @pytest.mark.asyncio
    async def test_get_single_market(self, read_only_connector):
        """Test fetching a specific market by ID."""
        # First get a market to get its ID
        markets = await read_only_connector.get_markets(limit=1)
        assert len(markets) > 0
        
        market_id = markets[0].market_id
        
        # Fetch specific market
        market = await read_only_connector.get_market(market_id)
        
        assert market is not None
        assert market.market_id == market_id
        
        print(f"\n✅ Fetched market: {market.question[:60]}...")
    
    @pytest.mark.asyncio
    async def test_get_order_book(self, read_only_connector):
        """Test fetching order book for a token."""
        # Get a market with tokens
        markets = await read_only_connector.get_markets(limit=5)
        
        # Find a market with tokens
        token_id = None
        for market in markets:
            if market.outcomes:
                token_id = market.outcomes[0].id
                if token_id:  # Make sure it's not empty
                    break
        
        if not token_id:
            pytest.skip("No market with valid token IDs found")
        
        orderbook = await read_only_connector.get_order_book(token_id)
        
        assert orderbook is not None
        assert isinstance(orderbook, OrderBook)
        assert orderbook.token_id == token_id
        
        print(f"\n✅ Order book fetched:")
        print(f"   Token: {token_id[:20]}...")
        print(f"   Bids: {len(orderbook.bids)}, Asks: {len(orderbook.asks)}")
        if orderbook.best_bid and orderbook.best_ask:
            print(f"   Best Bid: {orderbook.best_bid}, Best Ask: {orderbook.best_ask}")
    
    @pytest.mark.asyncio
    async def test_get_price(self, read_only_connector):
        """Test fetching price for a token."""
        # Get a market with tokens
        markets = await read_only_connector.get_markets(limit=5)
        
        token_id = None
        for market in markets:
            if market.outcomes:
                token_id = market.outcomes[0].id
                if token_id:
                    break
        
        if not token_id:
            pytest.skip("No market with valid token IDs found")
        
        price = await read_only_connector.get_price(token_id)
        
        assert price is not None
        assert isinstance(price, Decimal)
        assert Decimal("0") <= price <= Decimal("1")
        
        print(f"\n✅ Price fetched: {price}")
    
    @pytest.mark.asyncio
    async def test_get_midpoint(self, read_only_connector):
        """Test fetching midpoint price for a token."""
        # Get a market with tokens
        markets = await read_only_connector.get_markets(limit=5)
        
        token_id = None
        for market in markets:
            if market.outcomes:
                token_id = market.outcomes[0].id
                if token_id:
                    break
        
        if not token_id:
            pytest.skip("No market with valid token IDs found")
        
        midpoint = await read_only_connector.get_midpoint(token_id)
        
        # Midpoint might be None if no orderbook
        if midpoint is not None:
            assert isinstance(midpoint, Decimal)
            print(f"\n✅ Midpoint fetched: {midpoint}")
        else:
            print(f"\n⚠️ No midpoint available (empty orderbook)")
    
    @pytest.mark.asyncio
    async def test_close_connector(self, read_only_config):
        """Test connector cleanup."""
        connector = PolymarketConnector(read_only_config)
        await connector.initialize()
        
        assert connector._initialized is True
        
        await connector.close()
        
        assert connector._initialized is False
        assert connector._gamma_session is None
        
        print("\n✅ Connector closed successfully")


# ============================================================
# Authenticated Tests (Require Private Key from Config)
# ============================================================

class TestAuthenticatedOperations:
    """Tests that require authentication - uses config file."""
    
    @pytest.mark.asyncio
    async def test_authenticated_initialization(self, authenticated_connector):
        """Test that authentication works correctly."""
        assert authenticated_connector._initialized is True
        assert authenticated_connector._credentials is not None
        assert authenticated_connector._wallet_address is not None
        
        print(f"\n✅ Authenticated as: {authenticated_connector._wallet_address}")
        print(f"   API Key: {authenticated_connector._credentials.api_key[:8]}...")
    
    @pytest.mark.asyncio
    async def test_get_balance(self, authenticated_connector):
        """Test fetching balance."""
        balance = await authenticated_connector.get_balance()
        
        assert "USDC" in balance
        assert isinstance(balance["USDC"], Decimal)
        
        print(f"\n✅ Balance: {balance}")
    
    @pytest.mark.asyncio
    async def test_get_open_orders(self, authenticated_connector):
        """Test fetching open orders."""
        orders = await authenticated_connector.get_open_orders()
        
        assert isinstance(orders, list)
        
        print(f"\n✅ Open orders: {len(orders)}")
        for order in orders[:3]:  # Show first 3
            print(f"   - {order.id}: {order.side} @ {order.price}")


# ============================================================
# Trading Tests (DRY RUN - Commented Out by Default)
# ============================================================

class TestTradingOperations:
    """
    Trading tests - COMMENTED OUT by default to prevent accidental trades.
    
    ⚠️ WARNING: These tests will place REAL orders!
    Only uncomment if you understand the risks and have test funds.
    """
    
    @pytest.mark.skip(reason="Trading tests disabled by default - uncomment to enable")
    @pytest.mark.asyncio
    async def test_place_and_cancel_order(self, authenticated_connector):
        """Test placing and immediately canceling an order."""
        from omni_arb.models import Order, OrderSide, OrderStatus
        
        # Get a market
        markets = await authenticated_connector.get_markets(limit=1)
        if not markets or not markets[0].outcomes:
            pytest.skip("No suitable market found")
        
        market = markets[0]
        token_id = market.outcomes[0].id
        
        # Create a low-ball order that won't fill
        order = Order(
            id="test_order_1",
            platform=Platform.POLYMARKET,
            market_id=market.market_id,
            outcome=token_id,
            side=OrderSide.BUY,
            price=Decimal("0.01"),  # Very low price - won't fill
            size=Decimal("1"),      # Minimum size
            status=OrderStatus.PENDING,
        )
        
        # Place order
        result = await authenticated_connector.place_order(order)
        assert result.status == OrderStatus.SUBMITTED
        assert result.tx_hash is not None
        
        print(f"\n✅ Order placed: {result.tx_hash}")
        
        # Cancel order
        cancelled = await authenticated_connector.cancel_order(result.tx_hash)
        assert cancelled is True
        
        print(f"✅ Order cancelled")


# ============================================================
# CLI Runner for Quick Testing
# ============================================================

async def run_quick_test(config_path: Optional[str] = None):
    """Quick test runner for manual verification."""
    print("=" * 60)
    print("Polymarket Connector Quick Test")
    print("=" * 60)
    
    # Load config from file
    pm_config = get_polymarket_config(config_path)
    print(f"\n📁 Config loaded:")
    print(f"   private_key: {'✅ Set' if pm_config.private_key else '❌ Not set'}")
    print(f"   api_key: {'✅ Set' if pm_config.api_key else '❌ Not set (will derive)'}")
    
    connector = PolymarketConnector(pm_config)
    
    try:
        # Initialize
        print("\n1. Initializing connector...")
        await connector.initialize()
        
        if connector._credentials:
            print(f"   ✅ Authenticated as: {connector._wallet_address}")
        else:
            print("   ⚠️ Read-only mode (no private_key)")
        
        # Get markets
        print("\n2. Fetching markets...")
        markets = await connector.get_markets(limit=3)
        print(f"   ✅ Fetched {len(markets)} markets")
        for m in markets:
            print(f"      - {m.question[:50]}...")
            if m.outcomes:
                for o in m.outcomes[:2]:
                    print(f"        • {o.name}: {o.price}")
        
        # Get orderbook (if we have tokens)
        if markets and markets[0].outcomes:
            token_id = markets[0].outcomes[0].id
            if token_id:
                print(f"\n3. Fetching orderbook for first token...")
                orderbook = await connector.get_order_book(token_id)
                if orderbook:
                    print(f"   ✅ Bids: {len(orderbook.bids)}, Asks: {len(orderbook.asks)}")
                else:
                    print("   ⚠️ No orderbook data")
        
        # If authenticated, show balance
        if connector._credentials:
            print("\n4. Fetching balance...")
            balance = await connector.get_balance()
            print(f"   ✅ USDC: {balance.get('USDC', 0)}")
        
        print("\n" + "=" * 60)
        print("All tests passed! ✅")
        print("=" * 60)
        
    finally:
        await connector.close()


async def test_order_operations(config_path: Optional[str] = None, market_slug: Optional[str] = None):
    """
    Interactive test for order operations: place, query, cancel.
    
    This is a SAFE test that places a low-ball limit order that won't fill,
    then immediately cancels it.
    
    Usage:
        # Auto-select a market:
        python tests/integration/test_polymarket.py --mode orders
        
        # Specify market by slug (recommended):
        python tests/integration/test_polymarket.py --mode orders --slug another-us-government-shutdown-by-february-14
    """
    print("=" * 60)
    print("Polymarket Order Operations Test")
    print("=" * 60)
    
    from omni_arb.models import Order, OrderSide, OrderStatus
    
    # Load config
    pm_config = get_polymarket_config(config_path)
    if not pm_config.private_key:
        print("❌ No private_key in config - cannot test orders!")
        return
    
    connector = PolymarketConnector(pm_config)
    
    try:
        # Initialize
        print("\n1. Initializing connector...")
        await connector.initialize()
        print(f"   ✅ Authenticated as: {connector._wallet_address}")
        
        # Check balance
        print("\n2. Checking balance...")
        balance = await connector.get_balance()
        usdc_balance = balance.get('USDC', Decimal('0'))
        print(f"   ✅ USDC: {usdc_balance}")
        
        if usdc_balance < Decimal('1'):
            print("   ⚠️ Balance too low for order test (need at least $1)")
            return
        
        # Get token - by slug or auto-select
        selected_token_id = None
        selected_market_id = None
        selected_outcome_name = None
        
        if market_slug:
            # Get specific market by slug
            print(f"\n3. Fetching market by slug: {market_slug}")
            market = await connector.get_market(market_slug)
            
            if not market:
                print(f"   ❌ Market not found for slug: {market_slug}")
                return
            
            print(f"   ✅ Found: {market.question}")
            print(f"   Order min size: {market.order_min_size}")
            print(f"   Outcomes:")
            for i, outcome in enumerate(market.outcomes, 1):
                print(f"      [{i}] {outcome.name}: price={outcome.price}")
                if outcome.id:
                    print(f"          token_id: {outcome.id[:40]}...")
            
            # Select first outcome with valid token_id
            order_min_size = market.order_min_size
            for outcome in market.outcomes:
                if outcome.id:
                    selected_token_id = outcome.id
                    selected_market_id = market.market_id
                    selected_outcome_name = outcome.name
                    break
            
            if not selected_token_id:
                print("   ❌ No valid token_id found in outcomes")
                return
            
            print(f"\n   📌 Using: {selected_outcome_name}")
        else:
            order_min_size = 5  # Default Polymarket min order size
            # Auto-select first available market
            print("\n3. Finding a market (use --slug to specify one)...")
            markets = await connector.get_markets(limit=10)
            
            for m in markets:
                if m.outcomes and len(m.outcomes) >= 2:
                    for outcome in m.outcomes:
                        if outcome.id:
                            orderbook = await connector.get_order_book(outcome.id)
                            if orderbook and orderbook.bids:
                                selected_token_id = outcome.id
                                selected_market_id = m.market_id
                                selected_outcome_name = outcome.name
                                print(f"   ✅ Selected: {m.question[:50]}...")
                                print(f"      Token: {outcome.name}")
                                print(f"      Current price: {outcome.price}")
                                break
                    if selected_token_id:
                        break
        
        if not selected_token_id:
            print("   ❌ No suitable token found")
            return
        
        # Get orderbook for reference
        print("\n4. Checking orderbook...")
        orderbook = await connector.get_order_book(selected_token_id)
        best_bid = orderbook.best_bid if orderbook else None
        best_ask = orderbook.best_ask if orderbook else None
        print(f"   ✅ Best Bid: {best_bid}, Best Ask: {best_ask}")
        print(f"      Token ID: {selected_token_id[:40]}...")
        
        # Place a low-ball limit order (won't fill)
        # Use a price that's much lower than best bid to ensure it won't fill
        safe_price = Decimal('0.01')  # Very low price
        
        # Use market's min order size, with explicit handling if not returned by API
        if order_min_size is None:
            print("   ⚠️ Warning: API did not return order_min_size, using default 5")
            order_min_size = 5
        order_size = Decimal(str(order_min_size))
        
        print(f"\n5. Placing LOW-BALL order (won't fill)...")
        print(f"   Side: BUY")
        print(f"   Price: {safe_price} (market: {best_bid})")
        print(f"   Size: {order_size} (min order size)")
        
        order = Order(
            id="test_order_" + str(int(asyncio.get_event_loop().time())),
            platform=Platform.POLYMARKET,
            market_id=selected_market_id,
            outcome=selected_token_id,
            side=OrderSide.BUY,
            price=safe_price,
            size=order_size,
            status=OrderStatus.PENDING,
        )
        
        result = await connector.place_order(order)
        
        if result.status == OrderStatus.FAILED:
            print(f"   ❌ Order failed: {result.error_message}")
            return
        
        print(f"   ✅ Order placed!")
        print(f"      Order ID: {result.tx_hash}")
        print(f"      Status: {result.status}")
        
        # Query order status
        print(f"\n6. Querying order status...")
        await asyncio.sleep(1)  # Wait a bit for order to be processed
        order_status = await connector.get_order_status(result.tx_hash)
        if order_status:
            print(f"   ✅ Order found:")
            print(f"      Status: {order_status.status}")
            print(f"      Price: {order_status.price}")
            print(f"      Size: {order_status.size}")
        else:
            print(f"   ⚠️ Could not fetch order status (might be in different endpoint)")
        
        # List open orders
        print(f"\n7. Listing open orders...")
        open_orders = await connector.get_open_orders()
        print(f"   ✅ Total open orders: {len(open_orders)}")
        for o in open_orders[:5]:
            print(f"      - {o.tx_hash[:20]}... | {o.side} @ {o.price}")
        
        # Cancel order
        print(f"\n8. Cancelling order...")
        cancelled = await connector.cancel_order(result.tx_hash)
        if cancelled:
            print(f"   ✅ Order cancelled successfully!")
        else:
            print(f"   ❌ Failed to cancel order")
        
        # Verify cancellation
        print(f"\n9. Verifying cancellation...")
        await asyncio.sleep(1)
        open_orders_after = await connector.get_open_orders()
        order_still_exists = any(o.tx_hash == result.tx_hash for o in open_orders_after)
        if not order_still_exists:
            print(f"   ✅ Order confirmed cancelled")
        else:
            print(f"   ⚠️ Order still appears in open orders")
        
        print("\n" + "=" * 60)
        print("Order Operations Test Complete! ✅")
        print("=" * 60)
        
    except Exception as e:
        print(f"\n❌ Error: {e}")
        import traceback
        traceback.print_exc()
    finally:
        await connector.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Polymarket Connector Test")
    parser.add_argument(
        "--config", "-c",
        type=str,
        default=None,
        help="Path to config file (default: uses standard search paths)"
    )
    parser.add_argument(
        "--mode", "-m",
        type=str,
        default="quick",
        choices=["quick", "orders"],
        help="Test mode: 'quick' for read-only tests, 'orders' for order operations"
    )
    parser.add_argument(
        "--slug", "-s",
        type=str,
        default=None,
        help="Market slug from Polymarket URL (e.g. 'another-us-government-shutdown-by-february-14')"
    )
    args = parser.parse_args()
    
    if args.mode == "orders":
        asyncio.run(test_order_operations(args.config, args.slug))
    else:
        asyncio.run(run_quick_test(args.config))
