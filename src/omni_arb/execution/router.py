"""Smart Order Router for optimal execution.

Routes orders to achieve best execution considering:
- Fees and gas costs
- Slippage estimation
- Liquidity depth
- Execution timing
"""

from dataclasses import dataclass
from decimal import Decimal
from typing import List, Optional, Tuple
import asyncio

import structlog

from omni_arb.models import (
    ArbitrageOpportunity,
    Order,
    OrderSide,
    OrderStatus,
    Platform,
)
from omni_arb.connectors.base import BaseConnector
from omni_arb.utils.config import Config


logger = structlog.get_logger(__name__)


@dataclass
class ExecutionPlan:
    """Plan for executing an arbitrage opportunity."""
    opportunity: ArbitrageOpportunity
    
    # Calculated optimal sizes
    buy_size: Decimal
    sell_size: Decimal
    
    # Estimated costs
    estimated_buy_fees: Decimal
    estimated_sell_fees: Decimal
    estimated_gas: Decimal
    
    # Expected outcome
    expected_net_profit: Decimal
    
    # Execution order
    execute_buy_first: bool  # True if buy side should execute first
    
    # Risk assessment
    slippage_risk: float  # 0-1
    liquidity_score: float  # 0-1
    
    @property
    def total_fees(self) -> Decimal:
        return self.estimated_buy_fees + self.estimated_sell_fees + self.estimated_gas
    
    @property
    def is_profitable(self) -> bool:
        return self.expected_net_profit > Decimal("0")


@dataclass
class ExecutionResult:
    """Result of executing an arbitrage plan."""
    success: bool
    plan: ExecutionPlan
    
    buy_order: Optional[Order] = None
    sell_order: Optional[Order] = None
    
    realized_pnl: Decimal = Decimal("0")
    actual_fees: Decimal = Decimal("0")
    
    error: Optional[str] = None
    
    @property
    def slippage(self) -> Decimal:
        """Actual slippage vs expected."""
        if not self.buy_order or not self.sell_order:
            return Decimal("0")
        
        expected = self.plan.opportunity.sell_price - self.plan.opportunity.buy_price
        actual = self.sell_order.price - self.buy_order.price
        return expected - actual


class SmartOrderRouter:
    """
    Routes and executes orders optimally.
    
    For cross-platform arbitrage, the key challenge is that orders
    cannot be atomic. This router implements strategies to minimize
    execution risk.
    """
    
    # Fee estimates by platform (in basis points)
    PLATFORM_FEES = {
        Platform.POLYMARKET: Decimal("20"),  # 0.20%
        Platform.OPINION: Decimal("25"),     # 0.25%
    }
    
    # Gas estimates in USD
    GAS_ESTIMATES = {
        Platform.POLYMARKET: Decimal("0.50"),  # Polygon is cheap
        Platform.OPINION: Decimal("1.00"),
    }
    
    def __init__(
        self,
        config: Config,
        connectors: dict[Platform, BaseConnector],
    ):
        """
        Initialize the router.
        
        Args:
            config: Application configuration
            connectors: Map of platform to connector
        """
        self.config = config
        self.connectors = connectors
        self.slippage_tolerance = Decimal(str(config.arbitrage.slippage_tolerance))
    
    def create_execution_plan(
        self,
        opportunity: ArbitrageOpportunity,
        max_size_usd: Optional[Decimal] = None,
    ) -> ExecutionPlan:
        """
        Create an execution plan for an arbitrage opportunity.
        
        Args:
            opportunity: The opportunity to execute
            max_size_usd: Maximum position size (overrides config)
            
        Returns:
            Execution plan with optimal sizing and order.
        """
        if max_size_usd is None:
            max_size_usd = Decimal(str(self.config.arbitrage.max_position_usd))
        
        # Limit by available liquidity
        size = min(max_size_usd, opportunity.max_size_usd)
        
        # Estimate fees
        buy_fees = self._estimate_fees(opportunity.buy_platform, size)
        sell_fees = self._estimate_fees(opportunity.sell_platform, size)
        gas = self._estimate_gas(opportunity.buy_platform, opportunity.sell_platform)
        
        # Calculate expected profit after fees
        gross_spread = opportunity.sell_price - opportunity.buy_price
        gross_profit = gross_spread * (size / opportunity.buy_price)
        net_profit = gross_profit - buy_fees - sell_fees - gas
        
        # Determine execution order
        # Execute the less liquid side first to reduce risk
        execute_buy_first = self._should_execute_buy_first(opportunity)
        
        # Assess risks
        slippage_risk = self._estimate_slippage_risk(opportunity, size)
        liquidity_score = self._calculate_liquidity_score(opportunity)
        
        return ExecutionPlan(
            opportunity=opportunity,
            buy_size=size,
            sell_size=size,
            estimated_buy_fees=buy_fees,
            estimated_sell_fees=sell_fees,
            estimated_gas=gas,
            expected_net_profit=net_profit,
            execute_buy_first=execute_buy_first,
            slippage_risk=slippage_risk,
            liquidity_score=liquidity_score,
        )
    
    async def execute_plan(self, plan: ExecutionPlan) -> ExecutionResult:
        """
        Execute an arbitrage plan.
        
        Args:
            plan: The execution plan
            
        Returns:
            Execution result with orders and PnL.
        """
        if not plan.is_profitable:
            logger.warning("Refusing to execute unprofitable plan")
            return ExecutionResult(
                success=False,
                plan=plan,
                error="Plan is not profitable after fees",
            )
        
        opportunity = plan.opportunity
        
        # Get connectors
        buy_connector = self.connectors.get(opportunity.buy_platform)
        sell_connector = self.connectors.get(opportunity.sell_platform)
        
        if not buy_connector or not sell_connector:
            return ExecutionResult(
                success=False,
                plan=plan,
                error="Missing connector for one or both platforms",
            )
        
        try:
            # Create orders
            buy_order = self._create_order(
                opportunity.buy_platform,
                opportunity.buy_market_id,
                opportunity.buy_outcome,
                OrderSide.BUY,
                opportunity.buy_price,
                plan.buy_size,
            )
            
            sell_order = self._create_order(
                opportunity.sell_platform,
                opportunity.sell_market_id,
                opportunity.sell_outcome,
                OrderSide.SELL,
                opportunity.sell_price,
                plan.sell_size,
            )
            
            # Execute in the determined order
            if plan.execute_buy_first:
                buy_order = await buy_connector.place_order(buy_order)
                if buy_order.status == OrderStatus.FAILED:
                    return ExecutionResult(
                        success=False,
                        plan=plan,
                        buy_order=buy_order,
                        error=f"Buy order failed: {buy_order.error_message}",
                    )
                
                sell_order = await sell_connector.place_order(sell_order)
                if sell_order.status == OrderStatus.FAILED:
                    # Need to unwind buy position
                    await self._unwind_order(buy_connector, buy_order)
                    return ExecutionResult(
                        success=False,
                        plan=plan,
                        buy_order=buy_order,
                        sell_order=sell_order,
                        error=f"Sell order failed: {sell_order.error_message}",
                    )
            else:
                # Sell first
                sell_order = await sell_connector.place_order(sell_order)
                if sell_order.status == OrderStatus.FAILED:
                    return ExecutionResult(
                        success=False,
                        plan=plan,
                        sell_order=sell_order,
                        error=f"Sell order failed: {sell_order.error_message}",
                    )
                
                buy_order = await buy_connector.place_order(buy_order)
                if buy_order.status == OrderStatus.FAILED:
                    await self._unwind_order(sell_connector, sell_order)
                    return ExecutionResult(
                        success=False,
                        plan=plan,
                        buy_order=buy_order,
                        sell_order=sell_order,
                        error=f"Buy order failed: {buy_order.error_message}",
                    )
            
            # Wait for fills
            # TODO: Implement proper fill monitoring
            await asyncio.sleep(1)
            
            # Calculate realized PnL
            realized_pnl = self._calculate_realized_pnl(buy_order, sell_order)
            
            logger.info(
                "Arbitrage executed successfully",
                opportunity_id=opportunity.id,
                realized_pnl=float(realized_pnl),
            )
            
            return ExecutionResult(
                success=True,
                plan=plan,
                buy_order=buy_order,
                sell_order=sell_order,
                realized_pnl=realized_pnl,
                actual_fees=plan.total_fees,  # TODO: Get actual fees
            )
            
        except Exception as e:
            logger.error("Execution failed", error=str(e))
            return ExecutionResult(
                success=False,
                plan=plan,
                error=str(e),
            )
    
    def _estimate_fees(self, platform: Platform, size_usd: Decimal) -> Decimal:
        """Estimate trading fees for a platform."""
        fee_bps = self.PLATFORM_FEES.get(platform, Decimal("30"))
        return size_usd * fee_bps / Decimal("10000")
    
    def _estimate_gas(self, *platforms: Platform) -> Decimal:
        """Estimate total gas costs."""
        total = Decimal("0")
        for platform in platforms:
            total += self.GAS_ESTIMATES.get(platform, Decimal("2.00"))
        return total
    
    def _should_execute_buy_first(self, opportunity: ArbitrageOpportunity) -> bool:
        """
        Determine which side to execute first.
        
        General strategy: Execute the less liquid side first.
        This reduces the risk of getting stuck in a one-sided position.
        """
        # For now, simple heuristic: smaller markets first
        # Could be enhanced with actual liquidity data
        return True  # Default to buy first
    
    def _estimate_slippage_risk(
        self,
        opportunity: ArbitrageOpportunity,
        size_usd: Decimal,
    ) -> float:
        """
        Estimate slippage risk (0-1 scale).
        
        Higher values mean more risk.
        """
        # Simple heuristic based on size vs max size
        if opportunity.max_size_usd == 0:
            return 1.0
        
        utilization = float(size_usd / opportunity.max_size_usd)
        return min(utilization * 0.5, 1.0)  # Cap at 1.0
    
    def _calculate_liquidity_score(self, opportunity: ArbitrageOpportunity) -> float:
        """
        Calculate liquidity score (0-1 scale).
        
        Higher values mean better liquidity.
        """
        # Based on liquidity_score from opportunity
        return opportunity.liquidity_score
    
    def _create_order(
        self,
        platform: Platform,
        market_id: str,
        outcome: str,
        side: OrderSide,
        price: Decimal,
        size: Decimal,
    ) -> Order:
        """Create an order object."""
        import uuid
        from datetime import datetime
        
        return Order(
            id=str(uuid.uuid4()),
            platform=platform,
            market_id=market_id,
            outcome=outcome,
            side=side,
            price=price,
            size=size,
            status=OrderStatus.PENDING,
            created_at=datetime.utcnow(),
        )
    
    async def _unwind_order(
        self,
        connector: BaseConnector,
        order: Order,
    ) -> None:
        """Attempt to unwind a filled order."""
        logger.warning(
            "Attempting to unwind order",
            order_id=order.id,
            platform=order.platform.value,
        )
        # TODO: Place opposite order to close position
    
    def _calculate_realized_pnl(
        self,
        buy_order: Order,
        sell_order: Order,
    ) -> Decimal:
        """Calculate realized PnL from executed orders."""
        if not buy_order or not sell_order:
            return Decimal("0")
        
        # Assuming same size filled
        filled = min(buy_order.filled_size, sell_order.filled_size)
        if filled == 0:
            filled = min(buy_order.size, sell_order.size)
        
        gross_pnl = (sell_order.price - buy_order.price) * filled
        
        # Subtract estimated fees (actual fees come from execution)
        # TODO: Get actual fees from orders
        
        return gross_pnl
