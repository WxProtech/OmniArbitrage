"""Polymarket CLOB API models."""

from datetime import datetime
from decimal import Decimal
from typing import List, Optional
from dataclasses import dataclass, field
from enum import Enum


class OrderType(str, Enum):
    """Polymarket order types."""
    GTC = "GTC"  # Good Till Cancelled
    GTD = "GTD"  # Good Till Date
    FOK = "FOK"  # Fill or Kill


class Side(str, Enum):
    """Order side."""
    BUY = "BUY"
    SELL = "SELL"


@dataclass
class Token:
    """Represents a token (outcome) in a Polymarket market."""
    token_id: str
    outcome: str
    price: Decimal
    winner: Optional[bool] = None


@dataclass  
class PolymarketMarket:
    """Raw Polymarket market data from Gamma API."""
    condition_id: str
    question_id: str
    question: str
    description: str
    market_slug: str
    
    tokens: List[Token] = field(default_factory=list)
    
    active: bool = True
    closed: bool = False
    
    # Timestamps
    end_date_iso: Optional[str] = None
    created_at: Optional[str] = None
    
    # Volume and liquidity
    volume: Decimal = Decimal("0")
    volume_24hr: Decimal = Decimal("0")
    liquidity: Decimal = Decimal("0")
    
    # Order constraints (None = API did not return this value)
    order_min_size: Optional[Decimal] = None
    order_price_min_tick_size: Optional[Decimal] = None
    
    # Category/tags
    tags: List[str] = field(default_factory=list)
    
    @classmethod
    def from_api_response(cls, data: dict) -> "PolymarketMarket":
        """
        Create from Gamma API response.
        
        Gamma API uses camelCase and returns outcomes as JSON strings:
        - conditionId (not condition_id)
        - clobTokenIds: ["token1", "token2"]
        - outcomes: '["Yes", "No"]' (JSON string)
        - outcomePrices: '["0.65", "0.35"]' (JSON string)
        """
        import json
        
        tokens = []
        
        # Parse outcomes, prices, and token IDs (they all come as JSON strings!)
        outcomes_str = data.get("outcomes", "[]")
        prices_str = data.get("outcomePrices", "[]")
        token_ids_str = data.get("clobTokenIds", "[]")
        
        try:
            outcomes = json.loads(outcomes_str) if isinstance(outcomes_str, str) else (outcomes_str or [])
            prices = json.loads(prices_str) if isinstance(prices_str, str) else (prices_str or [])
            # clobTokenIds is ALSO a JSON string, not an array!
            clob_token_ids = json.loads(token_ids_str) if isinstance(token_ids_str, str) else (token_ids_str or [])
        except (json.JSONDecodeError, TypeError):
            outcomes = []
            prices = []
            clob_token_ids = []
        
        # Build tokens from outcomes, prices, and token IDs
        for i, outcome in enumerate(outcomes):
            price = Decimal(str(prices[i])) if i < len(prices) else Decimal("0")
            token_id = clob_token_ids[i] if i < len(clob_token_ids) else ""
            tokens.append(Token(
                token_id=token_id,
                outcome=outcome,
                price=price,
                winner=None,
            ))
        
        # Also try legacy tokens format
        if not tokens:
            for t in data.get("tokens", []):
                tokens.append(Token(
                    token_id=t.get("token_id", ""),
                    outcome=t.get("outcome", ""),
                    price=Decimal(str(t.get("price", 0))),
                    winner=t.get("winner"),
                ))
        
        # Handle both snake_case and camelCase field names
        return cls(
            condition_id=data.get("conditionId") or data.get("condition_id", ""),
            question_id=data.get("questionId") or data.get("question_id", ""),
            question=data.get("question", ""),
            description=data.get("description", ""),
            market_slug=data.get("slug") or data.get("market_slug", ""),
            tokens=tokens,
            active=data.get("active", True),
            closed=data.get("closed", False),
            end_date_iso=data.get("endDate") or data.get("end_date_iso"),
            created_at=data.get("createdAt") or data.get("created_at"),
            volume=Decimal(str(data.get("volume", 0) or 0)),
            volume_24hr=Decimal(str(data.get("volume24hr", 0) or data.get("volume_24hr", 0) or 0)),
            liquidity=Decimal(str(data.get("liquidity", 0) or 0)),
            order_min_size=Decimal(str(data["orderMinSize"])) if data.get("orderMinSize") is not None else None,
            order_price_min_tick_size=Decimal(str(data["orderPriceMinTickSize"])) if data.get("orderPriceMinTickSize") is not None else None,
            tags=data.get("tags", []),
        )


@dataclass
class OrderBookLevel:
    """A single price level in the order book."""
    price: Decimal
    size: Decimal


@dataclass
class OrderBook:
    """Order book for a token."""
    token_id: str
    bids: List[OrderBookLevel] = field(default_factory=list)
    asks: List[OrderBookLevel] = field(default_factory=list)
    
    @property
    def best_bid(self) -> Optional[Decimal]:
        """Best bid price."""
        return self.bids[0].price if self.bids else None
    
    @property
    def best_ask(self) -> Optional[Decimal]:
        """Best ask price."""
        return self.asks[0].price if self.asks else None
    
    @property
    def mid_price(self) -> Optional[Decimal]:
        """Mid-market price."""
        if self.best_bid and self.best_ask:
            return (self.best_bid + self.best_ask) / 2
        return self.best_bid or self.best_ask
    
    @property
    def spread(self) -> Optional[Decimal]:
        """Bid-ask spread."""
        if self.best_bid and self.best_ask:
            return self.best_ask - self.best_bid
        return None
    
    @classmethod
    def from_api_response(cls, token_id: str, data) -> "OrderBook":
        """
        Create from CLOB API response.
        
        The SDK returns an OrderBookSummary object with:
        - bids: list[OrderSummary] where OrderSummary has price/size attributes
        - asks: list[OrderSummary]
        
        Note: API returns bids in ascending order, but we need descending (best bid first).
              API returns asks in descending order, but we need ascending (best ask first).
        """
        bids = []
        asks = []
        
        # Handle both dict and OrderBookSummary object
        if hasattr(data, 'bids') and data.bids:
            for level in data.bids:
                # OrderSummary has price/size as attributes
                price = level.price if hasattr(level, 'price') else level.get("price", 0)
                size = level.size if hasattr(level, 'size') else level.get("size", 0)
                bids.append(OrderBookLevel(
                    price=Decimal(str(price)),
                    size=Decimal(str(size))
                ))
        
        if hasattr(data, 'asks') and data.asks:
            for level in data.asks:
                price = level.price if hasattr(level, 'price') else level.get("price", 0)
                size = level.size if hasattr(level, 'size') else level.get("size", 0)
                asks.append(OrderBookLevel(
                    price=Decimal(str(price)),
                    size=Decimal(str(size))
                ))
        
        # Sort bids descending (best/highest bid first)
        bids.sort(key=lambda x: x.price, reverse=True)
        # Sort asks ascending (best/lowest ask first)
        asks.sort(key=lambda x: x.price)
        
        return cls(token_id=token_id, bids=bids, asks=asks)


@dataclass
class PolymarketOrder:
    """Order for Polymarket CLOB."""
    token_id: str
    side: Side
    price: Decimal
    size: Decimal
    order_type: OrderType = OrderType.GTC
    
    # Filled after submission
    order_id: Optional[str] = None
    status: Optional[str] = None
    filled_size: Decimal = Decimal("0")
    created_at: Optional[datetime] = None
