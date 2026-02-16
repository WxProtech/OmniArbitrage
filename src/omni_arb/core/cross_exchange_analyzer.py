"""Cross-Exchange Analyzer — spread comparison engine.

Given event mappings, fetches order books from both Polymarket and Opinion
and calculates real-time spreads, arbitrage directions, and size limits.
"""

import asyncio
from dataclasses import dataclass, field
from datetime import datetime, timezone
from decimal import Decimal
from typing import Dict, List, Optional, Tuple

import structlog

from omni_arb.connectors.polymarket import PolymarketConnector
from omni_arb.connectors.opinion import OpinionConnector
from omni_arb.models.event_mapping import EventMapping

logger = structlog.get_logger(__name__)


@dataclass
class OutcomeSpread:
    """Spread analysis for a single outcome (e.g. Yes or No)."""
    outcome_name: str
    
    # Polymarket side
    poly_token_id: str = ""
    poly_best_bid: Optional[Decimal] = None     # 卖出价 (我们能卖的最好价格)
    poly_best_ask: Optional[Decimal] = None     # 买入价 (我们需要付的最低价格)
    poly_bid_size: Decimal = Decimal("0")       # bid 深度
    poly_ask_size: Decimal = Decimal("0")       # ask 深度
    poly_mid: Optional[Decimal] = None
    
    # Opinion side
    op_token_id: str = ""
    op_best_bid: Optional[Decimal] = None
    op_best_ask: Optional[Decimal] = None
    op_bid_size: Decimal = Decimal("0")
    op_ask_size: Decimal = Decimal("0")
    op_mid: Optional[Decimal] = None
    
    # Spread metrics
    # 买 Poly 卖 Op: cost = poly_ask, revenue = op_bid
    buy_poly_sell_op_spread: Optional[Decimal] = None
    # 买 Op 卖 Poly: cost = op_ask, revenue = poly_bid
    buy_op_sell_poly_spread: Optional[Decimal] = None
    
    @property
    def best_direction(self) -> str:
        """Best arbitrage direction for this outcome."""
        bp = self.buy_poly_sell_op_spread or Decimal("-999")
        bo = self.buy_op_sell_poly_spread or Decimal("-999")
        
        if bp > 0 and bp >= bo:
            return "buy_poly_sell_op"
        elif bo > 0 and bo > bp:
            return "buy_op_sell_poly"
        return "none"
    
    @property
    def best_spread_bps(self) -> Decimal:
        """Best spread in basis points."""
        bp = self.buy_poly_sell_op_spread or Decimal("0")
        bo = self.buy_op_sell_poly_spread or Decimal("0")
        return max(bp, bo) * Decimal("10000")
    
    @property
    def has_opportunity(self) -> bool:
        """Whether there's a positive spread in any direction."""
        bp = self.buy_poly_sell_op_spread or Decimal("0")
        bo = self.buy_op_sell_poly_spread or Decimal("0")
        return bp > 0 or bo > 0


@dataclass
class SpreadSnapshot:
    """Complete spread snapshot for one event mapping at a point in time."""
    mapping: EventMapping
    timestamp: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    
    # Per-outcome spread analysis
    outcome_spreads: List[OutcomeSpread] = field(default_factory=list)
    
    # Market info (fetched for display)
    poly_question: str = ""
    op_question: str = ""
    
    # Errors (if any side failed)
    errors: List[str] = field(default_factory=list)
    
    @property
    def has_opportunity(self) -> bool:
        """Whether any outcome has arbitrage opportunity."""
        return any(s.has_opportunity for s in self.outcome_spreads)
    
    @property
    def best_spread_bps(self) -> Decimal:
        """Best spread across all outcomes (bps)."""
        if not self.outcome_spreads:
            return Decimal("0")
        return max(s.best_spread_bps for s in self.outcome_spreads)
    
    @property
    def best_outcome(self) -> Optional[OutcomeSpread]:
        """The outcome with the best spread."""
        if not self.outcome_spreads:
            return None
        return max(self.outcome_spreads, key=lambda s: s.best_spread_bps)


class CrossExchangeAnalyzer:
    """
    Cross-exchange spread analyzer.
    
    Fetches order books from both Polymarket and Opinion for mapped events,
    and calculates real-time spreads.
    """
    
    def __init__(
        self,
        poly_connector: PolymarketConnector,
        op_connector: OpinionConnector,
    ):
        self._poly = poly_connector
        self._op = op_connector
    
    async def analyze_mapping(self, mapping: EventMapping) -> SpreadSnapshot:
        """
        Analyze a single event mapping: fetch both sides and compute spreads.
        
        Returns:
            SpreadSnapshot with all outcome spreads.
        """
        snapshot = SpreadSnapshot(mapping=mapping)
        
        # Step 1: Fetch market info from both sides (for display + token IDs)
        poly_market = None
        op_market = None
        
        try:
            poly_market = await self._poly.get_market(mapping.polymarket_condition_id)
            if poly_market:
                snapshot.poly_question = poly_market.question
        except Exception as e:
            snapshot.errors.append(f"Polymarket market fetch failed: {e}")
            logger.error("Failed to fetch Polymarket market", error=str(e))
        
        try:
            op_market = await self._op.get_market(mapping.opinion_market_id)
            if op_market:
                snapshot.op_question = op_market.question
        except Exception as e:
            snapshot.errors.append(f"Opinion market fetch failed: {e}")
            logger.error("Failed to fetch Opinion market", error=str(e))
        
        if not poly_market or not op_market:
            snapshot.errors.append("Cannot analyze: missing market data from one or both sides")
            return snapshot
        
        # Step 2: For each outcome mapping, fetch order books and compute spreads
        for poly_outcome_name, op_outcome_name in mapping.outcome_mapping.items():
            spread = await self._analyze_outcome(
                poly_market=poly_market,
                op_market=op_market,
                poly_outcome_name=poly_outcome_name,
                op_outcome_name=op_outcome_name,
            )
            if spread:
                snapshot.outcome_spreads.append(spread)
        
        return snapshot
    
    async def analyze_all(self, mappings: List[EventMapping]) -> List[SpreadSnapshot]:
        """
        Analyze multiple event mappings concurrently.
        
        Returns:
            List of SpreadSnapshots.
        """
        tasks = [self.analyze_mapping(m) for m in mappings]
        results = await asyncio.gather(*tasks, return_exceptions=True)
        
        snapshots = []
        for i, result in enumerate(results):
            if isinstance(result, Exception):
                logger.error(
                    "Failed to analyze mapping",
                    mapping_id=mappings[i].mapping_id,
                    error=str(result),
                )
                # Create error snapshot
                snap = SpreadSnapshot(mapping=mappings[i])
                snap.errors.append(str(result))
                snapshots.append(snap)
            else:
                snapshots.append(result)
        
        return snapshots
    
    async def _analyze_outcome(
        self,
        poly_market,
        op_market,
        poly_outcome_name: str,
        op_outcome_name: str,
    ) -> Optional[OutcomeSpread]:
        """
        Analyze spread for a single outcome pair.
        
        Fetches order books from both exchanges and computes the spread.
        """
        spread = OutcomeSpread(outcome_name=poly_outcome_name)
        
        # Find token IDs
        poly_token_id = None
        for outcome in poly_market.outcomes:
            if outcome.name.lower() == poly_outcome_name.lower():
                poly_token_id = outcome.id
                break
        
        op_token_id = None
        for outcome in op_market.outcomes:
            if outcome.name.lower() == op_outcome_name.lower():
                op_token_id = outcome.id
                break
        
        if not poly_token_id:
            logger.warning(
                "Polymarket outcome not found",
                outcome=poly_outcome_name,
                available=[o.name for o in poly_market.outcomes],
            )
            return None
        
        if not op_token_id:
            logger.warning(
                "Opinion outcome not found",
                outcome=op_outcome_name,
                available=[o.name for o in op_market.outcomes],
            )
            return None
        
        spread.poly_token_id = poly_token_id
        spread.op_token_id = op_token_id
        
        # Fetch order books concurrently
        poly_ob, op_ob = await asyncio.gather(
            self._poly.get_order_book(poly_token_id),
            self._op.get_order_book(op_token_id),
            return_exceptions=True,
        )
        
        # Process Polymarket order book
        if isinstance(poly_ob, Exception):
            logger.error("Polymarket orderbook fetch failed", error=str(poly_ob))
        elif poly_ob is not None:
            spread.poly_best_bid = poly_ob.best_bid
            spread.poly_best_ask = poly_ob.best_ask
            if poly_ob.bids:
                spread.poly_bid_size = poly_ob.bids[0].size
            if poly_ob.asks:
                spread.poly_ask_size = poly_ob.asks[0].size
            if spread.poly_best_bid and spread.poly_best_ask:
                spread.poly_mid = (spread.poly_best_bid + spread.poly_best_ask) / 2
        
        # Process Opinion order book
        if isinstance(op_ob, Exception):
            logger.error("Opinion orderbook fetch failed", error=str(op_ob))
        elif op_ob is not None:
            spread.op_best_bid = op_ob.best_bid
            spread.op_best_ask = op_ob.best_ask
            if op_ob.bids:
                spread.op_bid_size = op_ob.bids[0].size
            if op_ob.asks:
                spread.op_ask_size = op_ob.asks[0].size
            if spread.op_best_bid and spread.op_best_ask:
                spread.op_mid = (spread.op_best_bid + spread.op_best_ask) / 2
        
        # Compute spreads
        # Direction 1: Buy on Polymarket (pay ask), Sell on Opinion (receive bid)
        if spread.poly_best_ask and spread.op_best_bid:
            spread.buy_poly_sell_op_spread = spread.op_best_bid - spread.poly_best_ask
        
        # Direction 2: Buy on Opinion (pay ask), Sell on Polymarket (receive bid)
        if spread.op_best_ask and spread.poly_best_bid:
            spread.buy_op_sell_poly_spread = spread.poly_best_bid - spread.op_best_ask
        
        return spread
