"""Order management module."""

from datetime import datetime
from decimal import Decimal
from typing import Dict, List, Optional
import uuid

import structlog

from omni_arb.models import (
    Order,
    OrderSide,
    OrderStatus,
    ArbitrageOpportunity,
    Platform,
)
from omni_arb.utils.config import Config


logger = structlog.get_logger(__name__)


class OrderManager:
    """
    Manages order creation, tracking, and lifecycle.
    
    Responsibilities:
    - Create orders from arbitrage opportunities
    - Track order states
    - Handle order matching and fills
    """
    
    def __init__(self, config: Config):
        """
        Initialize the order manager.
        
        Args:
            config: Application configuration.
        """
        self.config = config
        self._orders: Dict[str, Order] = {}
        self._pending_orders: List[str] = []
    
    def create_arb_orders(
        self,
        opportunity: ArbitrageOpportunity,
        size_usd: Decimal
    ) -> List[Order]:
        """
        Create orders to execute an arbitrage opportunity.
        
        Creates a pair of orders: buy on one platform, sell on the other.
        
        Args:
            opportunity: The arbitrage opportunity.
            size_usd: Position size in USD.
            
        Returns:
            List of created orders.
        """
        orders = []
        
        # Calculate share quantities
        buy_shares = size_usd / opportunity.buy_price
        sell_shares = size_usd / opportunity.sell_price
        
        # Use minimum to ensure we can hedge
        shares = min(buy_shares, sell_shares)
        
        # Buy order
        buy_order = Order(
            id=str(uuid.uuid4()),
            platform=opportunity.buy_platform,
            market_id=opportunity.buy_market_id,
            outcome=opportunity.buy_outcome,
            side=OrderSide.BUY,
            price=opportunity.buy_price,
            size=shares,
            status=OrderStatus.PENDING,
            created_at=datetime.utcnow(),
        )
        orders.append(buy_order)
        self._orders[buy_order.id] = buy_order
        
        # Sell order
        sell_order = Order(
            id=str(uuid.uuid4()),
            platform=opportunity.sell_platform,
            market_id=opportunity.sell_market_id,
            outcome=opportunity.sell_outcome,
            side=OrderSide.SELL,
            price=opportunity.sell_price,
            size=shares,
            status=OrderStatus.PENDING,
            created_at=datetime.utcnow(),
        )
        orders.append(sell_order)
        self._orders[sell_order.id] = sell_order
        
        logger.info(
            "Created arbitrage orders",
            buy_order_id=buy_order.id,
            sell_order_id=sell_order.id,
            shares=float(shares),
        )
        
        return orders
    
    def update_order(self, order_id: str, **updates) -> Optional[Order]:
        """
        Update an order's state.
        
        Args:
            order_id: The order ID.
            **updates: Fields to update.
            
        Returns:
            Updated order or None if not found.
        """
        order = self._orders.get(order_id)
        if not order:
            return None
        
        for key, value in updates.items():
            if hasattr(order, key):
                setattr(order, key, value)
        
        order.updated_at = datetime.utcnow()
        
        # Log status changes
        if "status" in updates:
            logger.info(
                "Order status updated",
                order_id=order_id,
                new_status=updates["status"],
            )
        
        return order
    
    def get_order(self, order_id: str) -> Optional[Order]:
        """Get an order by ID."""
        return self._orders.get(order_id)
    
    def get_orders_by_platform(self, platform: Platform) -> List[Order]:
        """Get all orders for a specific platform."""
        return [o for o in self._orders.values() if o.platform == platform]
    
    def get_pending_orders(self) -> List[Order]:
        """Get all pending orders."""
        return [
            o for o in self._orders.values()
            if o.status in (OrderStatus.PENDING, OrderStatus.SUBMITTED)
        ]
    
    def cancel_all_pending(self) -> List[str]:
        """Mark all pending orders as cancelled."""
        cancelled = []
        for order in self.get_pending_orders():
            order.status = OrderStatus.CANCELLED
            order.updated_at = datetime.utcnow()
            cancelled.append(order.id)
        
        if cancelled:
            logger.info("Cancelled pending orders", count=len(cancelled))
        
        return cancelled
