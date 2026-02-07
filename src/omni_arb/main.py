"""Main entry point for OmniArbitrage."""

import asyncio
import argparse
import signal
from typing import Optional
from decimal import Decimal

import structlog

from omni_arb.utils.config import load_config, Config
from omni_arb.utils.logger import setup_logging
from omni_arb.core.aggregator import MarketDataAggregator
from omni_arb.core.detector import ArbitrageDetector
from omni_arb.core.risk import RiskManager
from omni_arb.core.order import OrderManager
from omni_arb.execution.router import SmartOrderRouter
from omni_arb.execution.tracker import PositionTracker
from omni_arb.models import Platform


logger = structlog.get_logger(__name__)


class OmniArbitrage:
    """Main application class for the arbitrage system."""
    
    def __init__(self, config: Config):
        self.config = config
        self._running = False
        self._shutdown_event = asyncio.Event()
        
        # Initialize components
        self.aggregator = MarketDataAggregator(config)
        self.detector = ArbitrageDetector(config)
        self.risk_manager = RiskManager(config)
        self.order_manager = OrderManager(config)
        self.position_tracker = PositionTracker()
        
        # Router initialized after connectors are ready
        self.router: Optional[SmartOrderRouter] = None
        
        # Statistics
        self._cycles_run = 0
        self._opportunities_found = 0
        self._trades_executed = 0
        
    async def start(self) -> None:
        """Start the arbitrage system."""
        logger.info(
            "Starting OmniArbitrage",
            dry_run=self.config.general.dry_run,
            scan_interval=self.config.arbitrage.scan_interval_seconds,
        )
        self._running = True
        
        try:
            # Initialize connectors
            await self.aggregator.initialize()
            
            # Initialize smart router with connectors
            connectors = {
                Platform.POLYMARKET: self.aggregator.get_connector(Platform.POLYMARKET),
            }
            # Filter out None connectors
            connectors = {k: v for k, v in connectors.items() if v is not None}
            self.router = SmartOrderRouter(self.config, connectors)
            
            logger.info("All components initialized, starting main loop")
            
            # Main loop
            while self._running and not self._shutdown_event.is_set():
                await self._run_cycle()
                self._cycles_run += 1
                
                # Log periodic stats
                if self._cycles_run % 12 == 0:  # Every minute at 5s interval
                    self._log_stats()
                
                await asyncio.sleep(self.config.arbitrage.scan_interval_seconds)
                
        except asyncio.CancelledError:
            logger.info("Received shutdown signal")
        except Exception as e:
            logger.error("Fatal error in main loop", error=str(e))
            raise
        finally:
            await self.shutdown()
    
    async def _run_cycle(self) -> None:
        """Run a single arbitrage detection cycle."""
        try:
            # Fetch latest market data
            markets = await self.aggregator.fetch_all_markets()
            
            if not markets:
                logger.debug("No markets fetched")
                return
            
            # Get market pairs for cross-platform detection
            market_pairs = self.aggregator.get_market_pairs()
            
            # Detect arbitrage opportunities
            opportunities = self.detector.detect_opportunities(markets)
            
            # Also check cross-platform opportunities
            if market_pairs:
                cross_platform_opps = self.detector.detect_cross_platform_arb(market_pairs)
                opportunities.extend(cross_platform_opps)
            
            if opportunities:
                self._opportunities_found += len(opportunities)
                logger.info(
                    "Found arbitrage opportunities",
                    count=len(opportunities),
                    total_found=self._opportunities_found,
                )
                
                for opp in opportunities:
                    await self._process_opportunity(opp)
                        
        except Exception as e:
            logger.error("Error in arbitrage cycle", error=str(e))
    
    async def _process_opportunity(self, opp) -> None:
        """Process a single arbitrage opportunity."""
        # Check risk limits
        if not self.risk_manager.check_opportunity(opp):
            logger.debug(
                "Opportunity rejected by risk manager",
                opp_id=opp.id,
                spread_bps=float(opp.spread_bps),
            )
            return
        
        # Calculate optimal position size
        size = self.risk_manager.calculate_position_size(opp)
        if size <= 0:
            logger.debug("Position size too small", opp_id=opp.id)
            return
        
        if self.config.general.dry_run:
            # Simulation mode
            logger.info(
                "🔍 [DRY RUN] Would execute arbitrage",
                opportunity_id=opp.id,
                type=opp.opportunity_type,
                buy_platform=opp.buy_platform.value,
                buy_price=float(opp.buy_price),
                sell_platform=opp.sell_platform.value,
                sell_price=float(opp.sell_price),
                spread_bps=float(opp.spread_bps),
                expected_profit=float(opp.expected_profit_usd),
                position_size=float(size),
            )
            
            # Simulate tracking
            self.risk_manager.record_trade(opp, size, opp.expected_profit_usd)
            self._trades_executed += 1
            
        else:
            # Real execution
            if self.router:
                plan = self.router.create_execution_plan(opp, size)
                
                if plan.is_profitable:
                    logger.info(
                        "🚀 Executing arbitrage",
                        opportunity_id=opp.id,
                        expected_profit=float(plan.expected_net_profit),
                    )
                    
                    result = await self.router.execute_plan(plan)
                    
                    if result.success:
                        self.risk_manager.record_trade(opp, size, result.realized_pnl)
                        self._trades_executed += 1
                        logger.info(
                            "✅ Trade executed successfully",
                            realized_pnl=float(result.realized_pnl),
                        )
                    else:
                        logger.warning(
                            "❌ Trade execution failed",
                            error=result.error,
                        )
                else:
                    logger.debug(
                        "Opportunity not profitable after fees",
                        opp_id=opp.id,
                    )
    
    def _log_stats(self) -> None:
        """Log periodic statistics."""
        risk_summary = self.risk_manager.get_risk_summary()
        
        logger.info(
            "📊 Statistics",
            cycles_run=self._cycles_run,
            opportunities_found=self._opportunities_found,
            trades_executed=self._trades_executed,
            total_exposure=risk_summary["total_exposure_usd"],
            session_pnl=risk_summary["session_pnl_usd"],
            circuit_breaker=risk_summary["circuit_breaker_active"],
        )
    
    async def shutdown(self) -> None:
        """Gracefully shutdown the system."""
        logger.info("Shutting down OmniArbitrage")
        self._running = False
        
        # Log final stats
        self._log_stats()
        
        # Close connections
        await self.aggregator.close()
        
        logger.info("Shutdown complete")


async def run_arbitrage(config: Config) -> None:
    """Run the arbitrage system."""
    app = OmniArbitrage(config)
    
    # Setup signal handlers
    loop = asyncio.get_event_loop()
    
    def handle_signal():
        logger.info("Signal received, initiating shutdown...")
        asyncio.create_task(app.shutdown())
    
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, handle_signal)
    
    await app.start()


async def run_api_server(config: Config) -> None:
    """Run only the API server."""
    import uvicorn
    from omni_arb.api import app
    
    uvicorn_config = uvicorn.Config(
        app,
        host=config.api.host,
        port=config.api.port,
        log_level="info",
    )
    server = uvicorn.Server(uvicorn_config)
    await server.serve()


async def fetch_markets(config: Config) -> None:
    """Fetch and display markets (for testing)."""
    aggregator = MarketDataAggregator(config)
    
    await aggregator.initialize()
    
    try:
        markets = await aggregator.fetch_all_markets()
        
        print(f"\n📈 Found {sum(len(m) for m in markets.values())} markets\n")
        
        for platform, platform_markets in markets.items():
            print(f"\n{'='*60}")
            print(f"Platform: {platform.value}")
            print(f"{'='*60}")
            
            for i, market in enumerate(platform_markets[:10]):  # Show first 10
                print(f"\n{i+1}. {market.question[:80]}...")
                print(f"   ID: {market.market_id[:20]}...")
                print(f"   Outcomes: {', '.join(f'{o.name}={o.price:.2%}' for o in market.outcomes)}")
                print(f"   24h Volume: ${market.volume_24h:,.2f}")
                
            if len(platform_markets) > 10:
                print(f"\n   ... and {len(platform_markets) - 10} more markets")
                
    finally:
        await aggregator.close()


def main() -> None:
    """Main entry point."""
    parser = argparse.ArgumentParser(
        description="OmniArbitrage - Prediction Market Arbitrage System",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  # Run in dry-run mode (simulation)
  python -m omni_arb.main --dry-run
  
  # Run with real trading
  python -m omni_arb.main
  
  # Start only the API server
  python -m omni_arb.main --api-only
  
  # Fetch and display markets
  python -m omni_arb.main --fetch-markets
        """
    )
    
    parser.add_argument(
        "--config", 
        type=str, 
        default=None,
        help="Path to configuration file"
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Run in simulation mode without executing trades"
    )
    parser.add_argument(
        "--api-only",
        action="store_true",
        help="Run only the API server"
    )
    parser.add_argument(
        "--fetch-markets",
        action="store_true",
        help="Fetch and display available markets, then exit"
    )
    parser.add_argument(
        "--log-level",
        type=str,
        default=None,
        choices=["DEBUG", "INFO", "WARNING", "ERROR"],
        help="Override log level"
    )
    
    args = parser.parse_args()
    
    # Load configuration
    config = load_config(args.config)
    
    # Apply CLI overrides
    if args.dry_run:
        config.general.dry_run = True
    if args.log_level:
        config.general.log_level = args.log_level
    
    # Setup logging
    setup_logging(config.general.log_level)
    
    # Select mode and run
    if args.fetch_markets:
        asyncio.run(fetch_markets(config))
    elif args.api_only:
        logger.info("Starting API server only")
        asyncio.run(run_api_server(config))
    else:
        logger.info("Starting full arbitrage system")
        asyncio.run(run_arbitrage(config))


if __name__ == "__main__":
    main()
