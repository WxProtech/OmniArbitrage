"""Transaction executor for arbitrage trades."""

import asyncio
from datetime import datetime
from decimal import Decimal
from typing import List, Optional, Tuple

import structlog

from omni_arb.connectors.base import BaseConnector
from omni_arb.models import Order, OrderStatus, ArbitrageOpportunity
from omni_arb.core.aggregator import MarketDataAggregator
from omni_arb.core.order import OrderManager
from omni_arb.utils.config import Config


logger = structlog.get_logger(__name__)


class TransactionExecutor:
    """
    Executes arbitrage trades across platforms.
    
    Handles:
    - Parallel order submission
    - Transaction monitoring
    - Failure recovery
    """
    
    def __init__(
        self,
        config: Config,
        aggregator: MarketDataAggregator,
        order_manager: OrderManager
    ):
        """
        Initialize the executor.
        
        Args:
            config: Application configuration.
            aggregator: Market data aggregator (provides connectors).
            order_manager: Order manager for tracking orders.
        """
        self.config = config
        self.aggregator = aggregator
        self.order_manager = order_manager
        self.slippage_tolerance = Decimal(str(config.arbitrage.slippage_tolerance))
    
    async def execute_opportunity(
        self,
        opportunity: ArbitrageOpportunity,
        size_usd: Decimal
    ) -> Tuple[bool, Decimal]:
        """
        Execute an arbitrage opportunity.
        
        Submits orders to both platforms in parallel.
        
        Args:
            opportunity: The opportunity to execute.
            size_usd: Position size in USD.
            
        Returns:
            Tuple of (success, realized_pnl).
        """
        logger.info(
            "Executing arbitrage opportunity",
            opportunity_id=opportunity.id,
            size_usd=float(size_usd),
        )
        
        # Create orders
        orders = self.order_manager.create_arb_orders(opportunity, size_usd)
        
        if len(orders) != 2:
            logger.error("Failed to create order pair")
            return False, Decimal("0")
        
        buy_order = next(o for o in orders if o.side.value == "buy")
        sell_order = next(o for o in orders if o.side.value == "sell")
        
        try:
            # Pre-flight checks
            if not await self._verify_prices(opportunity):
                logger.warning("Price moved, aborting execution")
                self._cancel_orders(orders)
                return False, Decimal("0")
            
            # Submit orders in parallel
            results = await asyncio.gather(
                self._submit_order(buy_order),
                self._submit_order(sell_order),
                return_exceptions=True
            )
            
            success = all(isinstance(r, Order) and r.status == OrderStatus.FILLED for r in results)
            
            if success:
                pnl = self._calculate_pnl(buy_order, sell_order)
                logger.info(
                    "Arbitrage execution successful",
                    opportunity_id=opportunity.id,
                    pnl=float(pnl),
                )
                return True, pnl
            else:
                # Handle partial fills
                await self._handle_partial_execution(results, orders)
                return False, Decimal("0")
                
        except Exception as e:
            logger.error(
                "Arbitrage execution failed",
                opportunity_id=opportunity.id,
                error=str(e),
            )
            await self._emergency_unwind(orders)
            return False, Decimal("0")
    
    async def _verify_prices(self, opportunity: ArbitrageOpportunity) -> bool:
        """
        Verify that prices haven't moved beyond slippage tolerance.
        
        Returns:
            True if prices are still favorable.
        """
        # Re-fetch current prices
        buy_connector = self.aggregator.get_connector(opportunity.buy_platform)
        sell_connector = self.aggregator.get_connector(opportunity.sell_platform)
        
        if not buy_connector or not sell_connector:
            return False
        
        # TODO: Implement actual price verification
        # For now, assume prices are still valid if we get here fast enough
        return True
    
    async def _submit_order(self, order: Order) -> Order:
        """
        Submit an order to the appropriate platform.
        
        Args:
            order: The order to submit.
            
        Returns:
            Updated order with status.
        """
        connector = self.aggregator.get_connector(order.platform)
        if not connector:
            order.status = OrderStatus.FAILED
            order.error_message = "No connector available"
            return order
        
        # Update status to submitted
        order.status = OrderStatus.SUBMITTED
        
        # Place order
        result = await connector.place_order(order)
        
        # TODO: Wait for confirmation
        # This should poll for fill status or use websocket updates
        
        return result
    
    async def _handle_partial_execution(
        self,
        results: List,
        orders: List[Order]
    ) -> None:
        """
        Handle the case where only one side of the trade executed.
        
        This is a critical situation that requires hedging.
        """
        filled_orders = [
            r for r in results
            if isinstance(r, Order) and r.status == OrderStatus.FILLED
        ]
        failed_orders = [
            r for r in results
            if isinstance(r, Order) and r.status in (OrderStatus.FAILED, OrderStatus.CANCELLED)
        ]
        
        if len(filled_orders) == 1:
            logger.error(
                "Partial execution! One side filled, need to hedge",
                filled_order_id=filled_orders[0].id,
            )
            # TODO: Implement hedging logic
            # - Try to close the filled position
            # - Or hedge on the same platform
    
    async def _emergency_unwind(self, orders: List[Order]) -> None:
        """
        Emergency unwind of all positions from failed execution.
        """
        logger.warning("Emergency unwind triggered")
        
        for order in orders:
            if order.status == OrderStatus.FILLED:
                # TODO: Create opposite order to close position
                pass
            elif order.status in (OrderStatus.PENDING, OrderStatus.SUBMITTED):
                # Try to cancel
                connector = self.aggregator.get_connector(order.platform)
                if connector:
                    await connector.cancel_order(order.id)
    
    def _cancel_orders(self, orders: List[Order]) -> None:
        """Mark orders as cancelled."""
        for order in orders:
            order.status = OrderStatus.CANCELLED
    
    def _calculate_pnl(self, buy_order: Order, sell_order: Order) -> Decimal:
        """
        Calculate realized PnL from a completed trade.
        
        Args:
            buy_order: The filled buy order.
            sell_order: The filled sell order.
            
        Returns:
            Realized profit/loss in USD.
        """
        # PnL = (sell_price - buy_price) * shares - fees
        shares = min(buy_order.filled_size, sell_order.filled_size)
        gross_pnl = (sell_order.price - buy_order.price) * shares
        
        # TODO: Subtract actual transaction fees
        estimated_fees = Decimal("2")  # Placeholder
        
        return gross_pnl - estimated_fees
