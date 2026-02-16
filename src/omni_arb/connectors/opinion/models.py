"""Opinion exchange data models."""

from dataclasses import dataclass, field
from decimal import Decimal
from typing import List, Optional


@dataclass
class OpinionMarket:
    """Opinion market from API response."""
    market_id: int
    market_title: str
    status: int                # 1=Created, 2=Activated, 3=Resolved, etc.
    status_enum: str           # "Created", "Activated", "Resolved"
    market_type: int           # 0=Binary, 1=Categorical
    
    yes_token_id: str = ""
    no_token_id: str = ""
    yes_label: str = "Yes"
    no_label: str = "No"
    
    condition_id: str = ""
    question_id: str = ""
    result_token_id: str = ""
    rules: str = ""
    
    volume: Decimal = Decimal("0")
    volume_24h: Decimal = Decimal("0")
    volume_7d: Decimal = Decimal("0")
    
    quote_token: str = ""
    chain_id: str = ""
    
    created_at: Optional[int] = None   # Unix timestamp
    cutoff_at: Optional[int] = None
    resolved_at: Optional[int] = None
    
    # Categorical market child markets
    child_markets: List["OpinionMarket"] = field(default_factory=list)
    
    @classmethod
    def from_api_response(cls, data: dict) -> "OpinionMarket":
        """Parse from API response JSON."""
        child_markets = []
        for child in (data.get("childMarkets") or []):
            child_markets.append(cls(
                market_id=child.get("marketId", 0),
                market_title=child.get("marketTitle", ""),
                status=child.get("status", 0),
                status_enum=child.get("statusEnum", ""),
                market_type=0,  # child markets are binary
                yes_token_id=child.get("yesTokenId", ""),
                no_token_id=child.get("noTokenId", ""),
                yes_label=child.get("yesLabel", "Yes"),
                no_label=child.get("noLabel", "No"),
                condition_id=child.get("conditionId", ""),
                question_id=child.get("questionId", ""),
                result_token_id=child.get("resultTokenId", ""),
                rules=child.get("rules", ""),
                volume=Decimal(str(child.get("volume", 0) or 0)),
                quote_token=child.get("quoteToken", ""),
                chain_id=child.get("chainId", ""),
                created_at=child.get("createdAt"),
                cutoff_at=child.get("cutoffAt"),
                resolved_at=child.get("resolvedAt"),
            ))
        
        return cls(
            market_id=data.get("marketId", 0),
            market_title=data.get("marketTitle", ""),
            status=data.get("status", 0),
            status_enum=data.get("statusEnum", ""),
            market_type=data.get("marketType", 0),
            yes_token_id=data.get("yesTokenId", ""),
            no_token_id=data.get("noTokenId", ""),
            yes_label=data.get("yesLabel", "Yes"),
            no_label=data.get("noLabel", "No"),
            condition_id=data.get("conditionId", ""),
            question_id=data.get("questionId", ""),
            result_token_id=data.get("resultTokenId", ""),
            rules=data.get("rules", ""),
            volume=Decimal(str(data.get("volume", 0) or 0)),
            volume_24h=Decimal(str(data.get("volume24h", 0) or 0)),
            volume_7d=Decimal(str(data.get("volume7d", 0) or 0)),
            quote_token=data.get("quoteToken", ""),
            chain_id=data.get("chainId", ""),
            created_at=data.get("createdAt"),
            cutoff_at=data.get("cutoffAt"),
            resolved_at=data.get("resolvedAt"),
            child_markets=child_markets,
        )


@dataclass
class OrderBookLevel:
    """Single level in the order book."""
    price: Decimal
    size: Decimal


@dataclass
class OpinionOrderBook:
    """Opinion order book for a token."""
    market: str          # condition/market ID
    token_id: str
    timestamp: int
    bids: List[OrderBookLevel] = field(default_factory=list)
    asks: List[OrderBookLevel] = field(default_factory=list)
    
    @classmethod
    def from_api_response(cls, data: dict) -> "OpinionOrderBook":
        """Parse from API response JSON."""
        bids = [
            OrderBookLevel(
                price=Decimal(str(b["price"])),
                size=Decimal(str(b["size"])),
            )
            for b in data.get("bids", [])
        ]
        asks = [
            OrderBookLevel(
                price=Decimal(str(a["price"])),
                size=Decimal(str(a["size"])),
            )
            for a in data.get("asks", [])
        ]
        
        # Sort: bids descending, asks ascending
        bids.sort(key=lambda l: l.price, reverse=True)
        asks.sort(key=lambda l: l.price)
        
        return cls(
            market=data.get("market", ""),
            token_id=data.get("tokenId", ""),
            timestamp=data.get("timestamp", 0),
            bids=bids,
            asks=asks,
        )
    
    @property
    def best_bid(self) -> Optional[Decimal]:
        return self.bids[0].price if self.bids else None
    
    @property
    def best_ask(self) -> Optional[Decimal]:
        return self.asks[0].price if self.asks else None


@dataclass
class OpinionLatestPrice:
    """Latest trade price for a token."""
    token_id: str
    price: Decimal
    side: str           # "BUY" or "SELL"
    size: Decimal
    timestamp: int      # Unix timestamp in ms
    
    @classmethod
    def from_api_response(cls, data: dict) -> "OpinionLatestPrice":
        return cls(
            token_id=data.get("tokenId", ""),
            price=Decimal(str(data.get("price", 0))),
            side=data.get("side", ""),
            size=Decimal(str(data.get("size", 0))),
            timestamp=data.get("timestamp", 0),
        )


# ========== Trading Models ==========

# Order status mapping: 1=Pending, 2=Filled, 3=Canceled, 4=Expired, 5=Failed
ORDER_STATUS_MAP = {
    1: "Pending",
    2: "Filled",
    3: "Canceled",
    4: "Expired",
    5: "Failed",
}


@dataclass
class OpinionOrder:
    """Order from Opinion API/SDK response."""
    order_id: str
    trans_no: str = ""
    status: int = 1
    status_enum: str = "Pending"
    market_id: int = 0
    market_title: str = ""
    side: int = 1             # 1=Buy, 2=Sell
    side_enum: str = "Buy"
    trading_method: int = 1   # 1=Market, 2=Limit
    trading_method_enum: str = "Market"
    outcome: str = ""
    outcome_side: int = 1     # 1=Yes, 2=No
    outcome_side_enum: str = "Yes"
    price: Decimal = Decimal("0")
    order_shares: Decimal = Decimal("0")
    order_amount: Decimal = Decimal("0")
    filled_shares: Decimal = Decimal("0")
    filled_amount: Decimal = Decimal("0")
    profit: Decimal = Decimal("0")
    created_at: Optional[int] = None
    expires_at: Optional[int] = None

    @classmethod
    def from_sdk_response(cls, data) -> "OpinionOrder":
        """Parse from SDK response (may be dict or object)."""
        if hasattr(data, "to_dict"):
            data = data.to_dict()
        if not isinstance(data, dict):
            data = vars(data) if hasattr(data, "__dict__") else {}
        return cls(
            order_id=str(data.get("orderId") or data.get("order_id", "")),
            trans_no=str(data.get("transNo") or data.get("trans_no", "")),
            status=data.get("status", 1),
            status_enum=str(data.get("statusEnum") or data.get("status_enum", "Pending")),
            market_id=data.get("marketId") or data.get("market_id", 0),
            market_title=str(data.get("marketTitle") or data.get("market_title", "")),
            side=data.get("side", 1),
            side_enum=str(data.get("sideEnum") or data.get("side_enum", "")),
            trading_method=data.get("tradingMethod") or data.get("trading_method", 1),
            trading_method_enum=str(data.get("tradingMethodEnum") or data.get("trading_method_enum", "")),
            outcome=str(data.get("outcome", "")),
            outcome_side=data.get("outcomeSide") or data.get("outcome_side", 1),
            outcome_side_enum=str(data.get("outcomeSideEnum") or data.get("outcome_side_enum", "")),
            price=Decimal(str(data.get("price", 0) or 0)),
            order_shares=Decimal(str(data.get("orderShares") or data.get("order_shares", 0) or 0)),
            order_amount=Decimal(str(data.get("orderAmount") or data.get("order_amount", 0) or 0)),
            filled_shares=Decimal(str(data.get("filledShares") or data.get("filled_shares", 0) or 0)),
            filled_amount=Decimal(str(data.get("filledAmount") or data.get("filled_amount", 0) or 0)),
            profit=Decimal(str(data.get("profit", 0) or 0)),
            created_at=data.get("createdAt") or data.get("created_at"),
            expires_at=data.get("expiresAt") or data.get("expires_at"),
        )


@dataclass
class OpinionPosition:
    """Position from Opinion API/SDK response."""
    market_id: int = 0
    market_title: str = ""
    outcome: str = ""
    outcome_side: int = 1
    outcome_side_enum: str = "Yes"
    shares_owned: Decimal = Decimal("0")
    shares_frozen: Decimal = Decimal("0")
    avg_entry_price: Decimal = Decimal("0")
    current_value: Decimal = Decimal("0")
    unrealized_pnl: Decimal = Decimal("0")
    unrealized_pnl_pct: str = ""
    token_id: str = ""

    @classmethod
    def from_sdk_response(cls, data) -> "OpinionPosition":
        if hasattr(data, "to_dict"):
            data = data.to_dict()
        if not isinstance(data, dict):
            data = vars(data) if hasattr(data, "__dict__") else {}
        return cls(
            market_id=data.get("marketId") or data.get("market_id", 0),
            market_title=str(data.get("marketTitle") or data.get("market_title", "")),
            outcome=str(data.get("outcome", "")),
            outcome_side=data.get("outcomeSide") or data.get("outcome_side", 1),
            outcome_side_enum=str(data.get("outcomeSideEnum") or data.get("outcome_side_enum", "")),
            shares_owned=Decimal(str(data.get("sharesOwned") or data.get("shares_owned", 0) or 0)),
            shares_frozen=Decimal(str(data.get("sharesFrozen") or data.get("shares_frozen", 0) or 0)),
            avg_entry_price=Decimal(str(data.get("avgEntryPrice") or data.get("avg_entry_price", 0) or 0)),
            current_value=Decimal(str(data.get("currentValueInQuoteToken") or data.get("current_value_in_quote_token", 0) or 0)),
            unrealized_pnl=Decimal(str(data.get("unrealizedPnl") or data.get("unrealized_pnl", 0) or 0)),
            unrealized_pnl_pct=str(data.get("unrealizedPnlPercent") or data.get("unrealized_pnl_percent", "")),
            token_id=str(data.get("tokenId") or data.get("token_id", "")),
        )

