"""
Unit tests for the Trading Executor module.

Tests the dual-mode trading system:
- TradingMode enum
- TradeResult dataclass
- MockTradingExecutor
- RealTradingExecutor
- TradingExecutorFactory
"""

import pytest
from decimal import Decimal
from unittest.mock import AsyncMock, MagicMock, patch

from omni_arb.execution.trading import (
    TradingMode,
    TradeResult,
    TradingExecutorBase,
    MockTradingExecutor,
    RealTradingExecutor,
    TradingExecutorFactory,
)
from omni_arb.models import Order, OrderSide, OrderStatus, Platform, Position
from omni_arb.connectors.polymarket.models import OrderBook, OrderBookLevel


# ============================================================
# Test Fixtures
# ============================================================

@pytest.fixture
def mock_connector():
    """Create a mock Polymarket connector."""
    connector = AsyncMock()
    connector._initialized = True
    
    # Mock orderbook response
    orderbook = OrderBook(
        token_id="test_token",
        bids=[
            OrderBookLevel(price=Decimal("0.50"), size=Decimal("100")),
            OrderBookLevel(price=Decimal("0.49"), size=Decimal("200")),
        ],
        asks=[
            OrderBookLevel(price=Decimal("0.52"), size=Decimal("100")),
            OrderBookLevel(price=Decimal("0.53"), size=Decimal("200")),
        ],
    )
    connector.get_order_book = AsyncMock(return_value=orderbook)
    
    return connector


@pytest.fixture
def sample_buy_order():
    """Create a sample buy order."""
    return Order(
        id="test_order_1",
        platform=Platform.POLYMARKET,
        market_id="test_market",
        outcome="test_token",
        side=OrderSide.BUY,
        price=Decimal("0.50"),
        size=Decimal("10"),
        status=OrderStatus.PENDING,
    )


@pytest.fixture
def sample_sell_order():
    """Create a sample sell order."""
    return Order(
        id="test_order_2",
        platform=Platform.POLYMARKET,
        market_id="test_market",
        outcome="test_token",
        side=OrderSide.SELL,
        price=Decimal("0.55"),
        size=Decimal("10"),
        status=OrderStatus.PENDING,
    )


# ============================================================
# TradingMode Tests
# ============================================================

class TestTradingMode:
    """Tests for TradingMode enum."""
    
    def test_trading_mode_values(self):
        """Test trading mode enum values."""
        assert TradingMode.MOCK.value == "mock"
        assert TradingMode.REAL.value == "real"
    
    def test_trading_mode_from_string(self):
        """Test creating TradingMode from string."""
        assert TradingMode("mock") == TradingMode.MOCK
        assert TradingMode("real") == TradingMode.REAL
    
    def test_trading_mode_string_conversion(self):
        """Test TradingMode string conversion."""
        assert str(TradingMode.MOCK) == "TradingMode.MOCK"
        assert TradingMode.MOCK == "mock"  # str enum comparison


# ============================================================
# TradeResult Tests
# ============================================================

class TestTradeResult:
    """Tests for TradeResult dataclass."""
    
    def test_trade_result_creation(self):
        """Test creating a TradeResult."""
        result = TradeResult(
            order_id="test_order",
            is_mock=True,
            market_id="test_market",
            outcome="test_outcome",
            side=OrderSide.BUY,
            requested_price=Decimal("0.50"),
            requested_size=Decimal("10"),
            filled_price=Decimal("0.51"),
            filled_size=Decimal("10"),
            commission=Decimal("0.05"),
        )
        
        assert result.order_id == "test_order"
        assert result.is_mock is True
        assert result.success is True
    
    def test_trade_result_total_cost(self):
        """Test total_cost property."""
        result = TradeResult(
            order_id="test",
            is_mock=True,
            market_id="market",
            outcome="outcome",
            side=OrderSide.BUY,
            requested_price=Decimal("0.50"),
            requested_size=Decimal("10"),
            filled_price=Decimal("0.50"),
            filled_size=Decimal("10"),
            commission=Decimal("0.10"),
        )
        
        # total_cost = filled_price * filled_size + commission
        # = 0.50 * 10 + 0.10 = 5.10
        assert result.total_cost == Decimal("5.10")
    
    def test_trade_result_net_value_buy(self):
        """Test net_value for buy orders (negative)."""
        result = TradeResult(
            order_id="test",
            is_mock=True,
            market_id="market",
            outcome="outcome",
            side=OrderSide.BUY,
            requested_price=Decimal("0.50"),
            requested_size=Decimal("10"),
            filled_price=Decimal("0.50"),
            filled_size=Decimal("10"),
            commission=Decimal("0.10"),
        )
        
        # net_value = -total_cost = -(0.50 * 10 + 0.10) = -5.10
        assert result.net_value == Decimal("-5.10")
    
    def test_trade_result_net_value_sell(self):
        """Test net_value for sell orders (positive)."""
        result = TradeResult(
            order_id="test",
            is_mock=True,
            market_id="market",
            outcome="outcome",
            side=OrderSide.SELL,
            requested_price=Decimal("0.60"),
            requested_size=Decimal("10"),
            filled_price=Decimal("0.60"),
            filled_size=Decimal("10"),
            commission=Decimal("0.10"),
        )
        
        # net_value = filled_price * filled_size - commission
        # = 0.60 * 10 - 0.10 = 5.90
        assert result.net_value == Decimal("5.90")


# ============================================================
# MockTradingExecutor Tests
# ============================================================

class TestMockTradingExecutor:
    """Tests for MockTradingExecutor."""
    
    @pytest.mark.asyncio
    async def test_mock_executor_mode(self, mock_connector):
        """Test that mock executor returns correct mode."""
        executor = MockTradingExecutor(mock_connector)
        assert executor.mode == TradingMode.MOCK
    
    @pytest.mark.asyncio
    async def test_mock_execute_buy_order(self, mock_connector, sample_buy_order):
        """Test executing a buy order in mock mode."""
        executor = MockTradingExecutor(
            connector=mock_connector,
            slippage_bps=10,
            commission_bps=5,
        )
        
        result = await executor.execute_trade(sample_buy_order)
        
        assert result.is_mock is True
        assert result.success is True
        assert result.filled_size == sample_buy_order.size
        
        # Buy uses best ask (0.52) + slippage (0.1%)
        expected_price = Decimal("0.52") * (Decimal("1") + Decimal("10") / Decimal("10000"))
        assert result.filled_price == expected_price
    
    @pytest.mark.asyncio
    async def test_mock_execute_sell_order(self, mock_connector, sample_sell_order):
        """Test executing a sell order in mock mode."""
        # First create a position by buying
        buy_order = Order(
            id="buy_first",
            platform=Platform.POLYMARKET,
            market_id="test_market",
            outcome="test_token",
            side=OrderSide.BUY,
            price=Decimal("0.50"),
            size=Decimal("10"),
            status=OrderStatus.PENDING,
        )
        
        executor = MockTradingExecutor(
            connector=mock_connector,
            slippage_bps=10,
            commission_bps=5,
        )
        
        # Execute buy first to create position
        await executor.execute_trade(buy_order)
        
        # Now sell
        result = await executor.execute_trade(sample_sell_order)
        
        assert result.is_mock is True
        assert result.success is True
        
        # Sell uses best bid (0.50) - slippage (0.1%)
        expected_price = Decimal("0.50") * (Decimal("1") - Decimal("10") / Decimal("10000"))
        assert result.filled_price == expected_price
    
    @pytest.mark.asyncio
    async def test_mock_position_tracking(self, mock_connector, sample_buy_order):
        """Test that mock executor tracks positions."""
        executor = MockTradingExecutor(mock_connector)
        
        # No position initially
        positions = await executor.get_positions()
        assert len(positions) == 0
        
        # Execute buy
        await executor.execute_trade(sample_buy_order)
        
        # Should have position now
        positions = await executor.get_positions()
        assert len(positions) == 1
        assert positions[0].size == sample_buy_order.size
    
    @pytest.mark.asyncio
    async def test_mock_pnl_calculation(self, mock_connector):
        """Test PnL calculation on position close."""
        executor = MockTradingExecutor(
            connector=mock_connector,
            slippage_bps=0,  # No slippage for easier calculation
            commission_bps=0,  # No commission for easier calculation
        )
        
        # Buy at 0.52 (best ask)
        buy_order = Order(
            id="buy",
            platform=Platform.POLYMARKET,
            market_id="test_market",
            outcome="test_token",
            side=OrderSide.BUY,
            price=Decimal("0.52"),
            size=Decimal("10"),
            status=OrderStatus.PENDING,
        )
        await executor.execute_trade(buy_order)
        
        # Sell at 0.50 (best bid) - loss of 0.02 per share
        sell_order = Order(
            id="sell",
            platform=Platform.POLYMARKET,
            market_id="test_market",
            outcome="test_token",
            side=OrderSide.SELL,
            price=Decimal("0.50"),
            size=Decimal("10"),
            status=OrderStatus.PENDING,
        )
        result = await executor.execute_trade(sell_order)
        
        # PnL = (sell_price - buy_price) * size
        # = (0.50 - 0.52) * 10 = -0.20
        assert result.realized_pnl == Decimal("-0.20")
    
    @pytest.mark.asyncio
    async def test_mock_handles_no_orderbook(self, mock_connector, sample_buy_order):
        """Test mock executor handles missing orderbook."""
        mock_connector.get_order_book = AsyncMock(return_value=None)
        
        executor = MockTradingExecutor(mock_connector)
        result = await executor.execute_trade(sample_buy_order)
        
        assert result.success is False
        assert "orderbook" in result.error_message.lower()


# ============================================================
# RealTradingExecutor Tests
# ============================================================

class TestRealTradingExecutor:
    """Tests for RealTradingExecutor."""
    
    def test_real_executor_mode(self, mock_connector):
        """Test that real executor returns correct mode."""
        executor = RealTradingExecutor(mock_connector)
        assert executor.mode == TradingMode.REAL
    
    @pytest.mark.asyncio
    async def test_real_execute_buy_order(self, mock_connector, sample_buy_order):
        """Test executing a buy order in real mode."""
        # Mock successful order placement
        result_order = Order(
            id="test_order_1",
            platform=Platform.POLYMARKET,
            market_id="test_market",
            outcome="test_token",
            side=OrderSide.BUY,
            price=Decimal("0.50"),
            size=Decimal("10"),
            filled_size=Decimal("10"),
            status=OrderStatus.FILLED,
            tx_hash="0x123abc",
        )
        mock_connector.place_order = AsyncMock(return_value=result_order)
        
        executor = RealTradingExecutor(mock_connector)
        result = await executor.execute_trade(sample_buy_order)
        
        assert result.is_mock is False
        assert result.success is True
        assert result.order_id == "0x123abc"
    
    @pytest.mark.asyncio
    async def test_real_handles_failed_order(self, mock_connector, sample_buy_order):
        """Test real executor handles failed order."""
        # Mock failed order
        failed_order = Order(
            id="test_order_1",
            platform=Platform.POLYMARKET,
            market_id="test_market",
            outcome="test_token",
            side=OrderSide.BUY,
            price=Decimal("0.50"),
            size=Decimal("10"),
            status=OrderStatus.FAILED,
            error_message="Insufficient funds",
        )
        mock_connector.place_order = AsyncMock(return_value=failed_order)
        
        executor = RealTradingExecutor(mock_connector)
        result = await executor.execute_trade(sample_buy_order)
        
        assert result.success is False
        assert "Insufficient funds" in result.error_message


# ============================================================
# TradingExecutorFactory Tests
# ============================================================

class TestTradingExecutorFactory:
    """Tests for TradingExecutorFactory."""
    
    def test_factory_creates_mock_executor(self, mock_connector):
        """Test factory creates MockTradingExecutor for MOCK mode."""
        executor = TradingExecutorFactory.create(
            mode=TradingMode.MOCK,
            connector=mock_connector,
        )
        
        assert isinstance(executor, MockTradingExecutor)
        assert executor.mode == TradingMode.MOCK
    
    def test_factory_creates_real_executor(self, mock_connector):
        """Test factory creates RealTradingExecutor for REAL mode."""
        executor = TradingExecutorFactory.create(
            mode=TradingMode.REAL,
            connector=mock_connector,
        )
        
        assert isinstance(executor, RealTradingExecutor)
        assert executor.mode == TradingMode.REAL
    
    def test_factory_passes_slippage_config(self, mock_connector):
        """Test factory passes slippage/commission config to mock executor."""
        executor = TradingExecutorFactory.create(
            mode=TradingMode.MOCK,
            connector=mock_connector,
            slippage_bps=20,
            commission_bps=10,
        )
        
        assert isinstance(executor, MockTradingExecutor)
        assert executor.slippage_bps == 20
        assert executor.commission_bps == 10
    
    def test_factory_mode_from_string(self, mock_connector):
        """Test factory works with TradingMode created from string."""
        mode = TradingMode("mock")
        
        executor = TradingExecutorFactory.create(
            mode=mode,
            connector=mock_connector,
        )
        
        assert isinstance(executor, MockTradingExecutor)


# ============================================================
# Integration-like Tests
# ============================================================

class TestTradingWorkflow:
    """Tests for typical trading workflows."""
    
    @pytest.mark.asyncio
    async def test_buy_and_sell_cycle_mock(self, mock_connector):
        """Test a complete buy -> sell cycle in mock mode."""
        executor = TradingExecutorFactory.create(
            mode=TradingMode.MOCK,
            connector=mock_connector,
            slippage_bps=0,
            commission_bps=0,
        )
        
        # Buy 10 shares
        buy_order = Order(
            id="buy_1",
            platform=Platform.POLYMARKET,
            market_id="test_market",
            outcome="test_token",
            side=OrderSide.BUY,
            price=Decimal("0.52"),
            size=Decimal("10"),
            status=OrderStatus.PENDING,
        )
        
        buy_result = await executor.execute_trade(buy_order)
        assert buy_result.success is True
        
        # Check position
        positions = await executor.get_positions()
        assert len(positions) == 1
        assert positions[0].size == Decimal("10")
        
        # Sell 10 shares
        sell_order = Order(
            id="sell_1",
            platform=Platform.POLYMARKET,
            market_id="test_market",
            outcome="test_token",
            side=OrderSide.SELL,
            price=Decimal("0.50"),
            size=Decimal("10"),
            status=OrderStatus.PENDING,
        )
        
        sell_result = await executor.execute_trade(sell_order)
        assert sell_result.success is True
        
        # Position should be closed
        positions = await executor.get_positions()
        assert len(positions) == 0
        
        # Should have realized loss (sold lower than bought)
        assert sell_result.realized_pnl < Decimal("0")
