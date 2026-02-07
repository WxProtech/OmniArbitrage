"""Risk management module."""

from datetime import datetime, timedelta
from decimal import Decimal
from typing import Dict, Optional

import structlog

from omni_arb.models import ArbitrageOpportunity, Position, Platform
from omni_arb.utils.config import Config


logger = structlog.get_logger(__name__)


class RiskManager:
    """
    Manages risk controls for the arbitrage system.
    
    Responsibilities:
    - Enforce position limits
    - Track exposure per market/platform
    - Circuit breaker on excessive losses
    """
    
    def __init__(self, config: Config):
        """
        Initialize the risk manager.
        
        Args:
            config: Application configuration.
        """
        self.config = config
        self.risk_config = config.risk
        
        # State tracking
        self._positions: Dict[str, Position] = {}  # key: platform:market_id:outcome
        self._exposure_by_platform: Dict[Platform, Decimal] = {}
        self._exposure_by_market: Dict[str, Decimal] = {}
        self._total_pnl: Decimal = Decimal("0")
        self._session_pnl: Decimal = Decimal("0")
        
        # Circuit breaker state
        self._circuit_breaker_triggered = False
        self._circuit_breaker_until: Optional[datetime] = None
    
    def check_opportunity(self, opportunity: ArbitrageOpportunity) -> bool:
        """
        Check if an arbitrage opportunity passes risk checks.
        
        Args:
            opportunity: The opportunity to evaluate.
            
        Returns:
            True if the opportunity can be executed.
        """
        # Check circuit breaker
        if self._is_circuit_breaker_active():
            logger.warning("Circuit breaker active, rejecting opportunity")
            return False
        
        # Check total exposure limit
        current_total = sum(self._exposure_by_platform.values())
        new_exposure = opportunity.max_size_usd
        
        if current_total + new_exposure > Decimal(str(self.risk_config.max_total_exposure_usd)):
            logger.warning(
                "Total exposure limit reached",
                current=float(current_total),
                limit=self.risk_config.max_total_exposure_usd,
            )
            return False
        
        # Check per-platform exposure
        for platform in [opportunity.buy_platform, opportunity.sell_platform]:
            platform_exposure = self._exposure_by_platform.get(platform, Decimal("0"))
            if platform_exposure + (new_exposure / 2) > Decimal(str(self.risk_config.max_per_platform_usd)):
                logger.warning(
                    "Platform exposure limit reached",
                    platform=platform.value,
                    current=float(platform_exposure),
                    limit=self.risk_config.max_per_platform_usd,
                )
                return False
        
        # Check per-market exposure
        for market_id in [opportunity.buy_market_id, opportunity.sell_market_id]:
            market_exposure = self._exposure_by_market.get(market_id, Decimal("0"))
            if market_exposure + (new_exposure / 2) > Decimal(str(self.risk_config.max_per_market_usd)):
                logger.warning(
                    "Market exposure limit reached",
                    market_id=market_id,
                    current=float(market_exposure),
                    limit=self.risk_config.max_per_market_usd,
                )
                return False
        
        return True
    
    def calculate_position_size(
        self,
        opportunity: ArbitrageOpportunity
    ) -> Decimal:
        """
        Calculate the optimal position size for an opportunity.
        
        Considers:
        - Remaining risk limits
        - Liquidity constraints
        - Expected profit margin
        
        Args:
            opportunity: The opportunity to size.
            
        Returns:
            Recommended position size in USD.
        """
        max_size = opportunity.max_size_usd
        
        # Limit by total exposure
        current_total = sum(self._exposure_by_platform.values())
        remaining_total = Decimal(str(self.risk_config.max_total_exposure_usd)) - current_total
        max_size = min(max_size, remaining_total)
        
        # Limit by platform exposure
        for platform in [opportunity.buy_platform, opportunity.sell_platform]:
            platform_exposure = self._exposure_by_platform.get(platform, Decimal("0"))
            remaining_platform = Decimal(str(self.risk_config.max_per_platform_usd)) - platform_exposure
            max_size = min(max_size, remaining_platform * 2)  # *2 because split between platforms
        
        # Ensure minimum size makes sense
        min_profitable_size = self._calculate_min_profitable_size(opportunity)
        if max_size < min_profitable_size:
            return Decimal("0")
        
        return max_size
    
    def _calculate_min_profitable_size(
        self,
        opportunity: ArbitrageOpportunity
    ) -> Decimal:
        """Calculate minimum position size to cover transaction costs."""
        # TODO: Estimate gas costs and trading fees
        estimated_fees = Decimal("5")  # Placeholder: $5 in fees
        spread = opportunity.spread_bps / Decimal("10000")
        
        if spread == 0:
            return Decimal("inf")
        
        return estimated_fees / spread
    
    def record_trade(
        self,
        opportunity: ArbitrageOpportunity,
        size_usd: Decimal,
        pnl: Decimal
    ) -> None:
        """
        Record a completed trade for risk tracking.
        
        Args:
            opportunity: The executed opportunity.
            size_usd: Position size in USD.
            pnl: Realized profit/loss.
        """
        # Update exposure tracking
        half_size = size_usd / 2
        
        for platform in [opportunity.buy_platform, opportunity.sell_platform]:
            current = self._exposure_by_platform.get(platform, Decimal("0"))
            self._exposure_by_platform[platform] = current + half_size
        
        for market_id in [opportunity.buy_market_id, opportunity.sell_market_id]:
            current = self._exposure_by_market.get(market_id, Decimal("0"))
            self._exposure_by_market[market_id] = current + half_size
        
        # Update PnL
        self._session_pnl += pnl
        self._total_pnl += pnl
        
        # Check circuit breaker
        if self._session_pnl < -Decimal(str(self.risk_config.circuit_breaker_loss_usd)):
            self._trigger_circuit_breaker()
    
    def _trigger_circuit_breaker(self) -> None:
        """Activate the circuit breaker."""
        self._circuit_breaker_triggered = True
        self._circuit_breaker_until = datetime.utcnow() + timedelta(
            seconds=self.risk_config.circuit_breaker_cooldown
        )
        logger.error(
            "Circuit breaker triggered!",
            session_pnl=float(self._session_pnl),
            cooldown_until=self._circuit_breaker_until.isoformat(),
        )
    
    def _is_circuit_breaker_active(self) -> bool:
        """Check if circuit breaker is currently active."""
        if not self._circuit_breaker_triggered:
            return False
        
        if self._circuit_breaker_until and datetime.utcnow() > self._circuit_breaker_until:
            # Cooldown expired, reset
            self._circuit_breaker_triggered = False
            self._circuit_breaker_until = None
            self._session_pnl = Decimal("0")  # Reset session PnL
            logger.info("Circuit breaker reset after cooldown")
            return False
        
        return True
    
    def get_risk_summary(self) -> dict:
        """Get a summary of current risk state."""
        return {
            "total_exposure_usd": float(sum(self._exposure_by_platform.values())),
            "exposure_by_platform": {
                p.value: float(e) for p, e in self._exposure_by_platform.items()
            },
            "session_pnl_usd": float(self._session_pnl),
            "total_pnl_usd": float(self._total_pnl),
            "circuit_breaker_active": self._is_circuit_breaker_active(),
            "limits": {
                "max_total_exposure_usd": self.risk_config.max_total_exposure_usd,
                "max_per_platform_usd": self.risk_config.max_per_platform_usd,
                "max_per_market_usd": self.risk_config.max_per_market_usd,
            }
        }
