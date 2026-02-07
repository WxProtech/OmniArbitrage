"""Position tracker for monitoring open positions."""

from decimal import Decimal
from typing import Dict, List, Optional

import structlog

from omni_arb.models import Position, Platform, Order, OrderSide


logger = structlog.get_logger(__name__)


class PositionTracker:
    """
    Tracks open positions across all platforms.
    
    Responsibilities:
    - Aggregate positions by platform/market
    - Calculate unrealized PnL
    - Identify unhedged exposure
    """
    
    def __init__(self):
        """Initialize the position tracker."""
        # Key format: "platform:market_id:outcome"
        self._positions: Dict[str, Position] = {}
    
    def update_from_order(self, order: Order) -> None:
        """
        Update positions based on a filled order.
        
        Args:
            order: The filled order.
        """
        key = self._make_key(order.platform, order.market_id, order.outcome)
        
        if key in self._positions:
            position = self._positions[key]
            self._update_existing_position(position, order)
        else:
            # Create new position
            if order.side == OrderSide.BUY:
                self._positions[key] = Position(
                    platform=order.platform,
                    market_id=order.market_id,
                    outcome=order.outcome,
                    size=order.filled_size,
                    avg_entry_price=order.price,
                    current_price=order.price,
                )
            # SELL without existing position creates short (if supported)
    
    def _update_existing_position(self, position: Position, order: Order) -> None:
        """Update an existing position with a new order."""
        if order.side == OrderSide.BUY:
            # Add to position
            new_size = position.size + order.filled_size
            new_cost = (position.cost_basis + order.price * order.filled_size)
            position.avg_entry_price = new_cost / new_size
            position.size = new_size
        else:
            # Reduce position
            if order.filled_size >= position.size:
                # Close position
                pnl = (order.price - position.avg_entry_price) * position.size
                position.realized_pnl += pnl
                position.size = Decimal("0")
            else:
                # Partial close
                pnl = (order.price - position.avg_entry_price) * order.filled_size
                position.realized_pnl += pnl
                position.size -= order.filled_size
    
    def update_prices(self, platform: Platform, market_id: str, prices: Dict[str, Decimal]) -> None:
        """
        Update current prices for positions.
        
        Args:
            platform: The platform.
            market_id: The market ID.
            prices: Outcome -> price mapping.
        """
        for outcome, price in prices.items():
            key = self._make_key(platform, market_id, outcome)
            if key in self._positions:
                position = self._positions[key]
                position.current_price = price
                position.unrealized_pnl = (price - position.avg_entry_price) * position.size
    
    def get_position(
        self,
        platform: Platform,
        market_id: str,
        outcome: str
    ) -> Optional[Position]:
        """Get a specific position."""
        key = self._make_key(platform, market_id, outcome)
        return self._positions.get(key)
    
    def get_all_positions(self) -> List[Position]:
        """Get all open positions."""
        return [p for p in self._positions.values() if p.size > 0]
    
    def get_positions_by_platform(self, platform: Platform) -> List[Position]:
        """Get positions for a specific platform."""
        return [
            p for p in self._positions.values()
            if p.platform == platform and p.size > 0
        ]
    
    def get_total_exposure(self) -> Decimal:
        """Get total position exposure in USD."""
        return sum(p.market_value for p in self.get_all_positions())
    
    def get_total_unrealized_pnl(self) -> Decimal:
        """Get total unrealized PnL."""
        return sum(p.unrealized_pnl for p in self.get_all_positions())
    
    def get_total_realized_pnl(self) -> Decimal:
        """Get total realized PnL."""
        return sum(p.realized_pnl for p in self._positions.values())
    
    def _make_key(self, platform: Platform, market_id: str, outcome: str) -> str:
        """Create a unique key for a position."""
        return f"{platform.value}:{market_id}:{outcome}"
    
    def get_summary(self) -> dict:
        """Get a summary of all positions."""
        positions = self.get_all_positions()
        return {
            "total_positions": len(positions),
            "total_exposure_usd": float(self.get_total_exposure()),
            "unrealized_pnl_usd": float(self.get_total_unrealized_pnl()),
            "realized_pnl_usd": float(self.get_total_realized_pnl()),
            "by_platform": {
                p.value: {
                    "count": len(self.get_positions_by_platform(p)),
                    "exposure": float(sum(
                        pos.market_value for pos in self.get_positions_by_platform(p)
                    ))
                }
                for p in Platform
            }
        }
