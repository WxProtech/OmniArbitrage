"""Data models for markets, orders, and positions."""

from datetime import datetime
from decimal import Decimal
from enum import Enum
from typing import Dict, List, Optional
from dataclasses import dataclass, field


class Platform(str, Enum):
    """Supported prediction market platforms."""
    POLYMARKET = "polymarket"
    OPINION = "opinion"


class OrderSide(str, Enum):
    """Order side."""
    BUY = "buy"
    SELL = "sell"


class OrderStatus(str, Enum):
    """Order status."""
    PENDING = "pending"
    SUBMITTED = "submitted"
    FILLED = "filled"
    PARTIALLY_FILLED = "partially_filled"
    CANCELLED = "cancelled"
    FAILED = "failed"


@dataclass
class Outcome:
    """Represents a possible outcome in a prediction market."""
    id: str
    name: str
    price: Decimal
    liquidity: Decimal = Decimal("0")
    
    
@dataclass
class UnifiedMarket:
    """
    Unified market representation across platforms.
    
    This is the core data model that normalizes market data
    from different platforms into a consistent format.
    """
    platform: Platform
    market_id: str
    question: str
    description: str
    outcomes: List[Outcome]
    order_min_size: Optional[int] = None  # None = API did not return
    order_price_min_tick_size: Optional[Decimal] = None
    end_time: Optional[datetime] = None
    volume_24h: Decimal = Decimal("0")
    total_volume: Decimal = Decimal("0")
    created_at: Optional[datetime] = None
    
    # For cross-platform matching
    normalized_question: str = ""
    tags: List[str] = field(default_factory=list)
    
    @property
    def prices(self) -> Dict[str, Decimal]:
        """Get prices as a dictionary."""
        return {o.name: o.price for o in self.outcomes}
    
    @property
    def total_probability(self) -> Decimal:
        """Sum of all outcome probabilities (should be ~1.0)."""
        return sum(o.price for o in self.outcomes)
    
    def get_outcome_price(self, outcome_name: str) -> Optional[Decimal]:
        """Get price for a specific outcome."""
        for o in self.outcomes:
            if o.name.lower() == outcome_name.lower():
                return o.price
        return None


@dataclass
class MarketPair:
    """
    A pair of matching markets on different platforms.
    Used for cross-platform arbitrage detection.
    """
    market_a: UnifiedMarket
    market_b: UnifiedMarket
    match_confidence: float  # 0-1, how confident we are these are the same market
    matched_outcomes: Dict[str, str]  # mapping outcome names between platforms


@dataclass 
class ArbitrageOpportunity:
    """Represents a detected arbitrage opportunity."""
    id: str
    opportunity_type: str  # "cross_platform", "intra_market", etc.
    
    # Markets involved
    buy_platform: Platform
    buy_market_id: str
    buy_outcome: str
    buy_price: Decimal
    
    sell_platform: Platform
    sell_market_id: str
    sell_outcome: str
    sell_price: Decimal
    
    # Profitability
    spread_bps: Decimal  # basis points
    expected_profit_usd: Decimal
    max_size_usd: Decimal  # limited by liquidity
    
    # Timing
    detected_at: datetime = field(default_factory=datetime.utcnow)
    expires_at: Optional[datetime] = None
    
    # Risk metrics
    liquidity_score: float = 0.0
    execution_risk: float = 0.0


@dataclass
class Order:
    """Represents a trading order."""
    id: str
    platform: Platform
    market_id: str
    outcome: str
    side: OrderSide
    
    price: Decimal
    size: Decimal
    filled_size: Decimal = Decimal("0")
    
    status: OrderStatus = OrderStatus.PENDING
    
    created_at: datetime = field(default_factory=datetime.utcnow)
    updated_at: Optional[datetime] = None
    filled_at: Optional[datetime] = None
    
    tx_hash: Optional[str] = None
    error_message: Optional[str] = None


@dataclass
class Position:
    """Represents a position in a market outcome."""
    platform: Platform
    market_id: str
    outcome: str
    
    size: Decimal  # number of shares/contracts
    avg_entry_price: Decimal
    current_price: Decimal
    
    unrealized_pnl: Decimal = Decimal("0")
    realized_pnl: Decimal = Decimal("0")
    
    @property
    def market_value(self) -> Decimal:
        """Current market value of the position."""
        return self.size * self.current_price
    
    @property
    def cost_basis(self) -> Decimal:
        """Total cost basis of the position."""
        return self.size * self.avg_entry_price
