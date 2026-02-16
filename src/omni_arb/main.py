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
from omni_arb.core.cross_exchange_analyzer import CrossExchangeAnalyzer
from omni_arb.core.market_mapper import ManualMarketMapper
from omni_arb.core.risk import RiskManager
from omni_arb.execution.trading import TradingExecutorFactory, TradingMode
from omni_arb.execution.tracker import PositionTracker
from omni_arb.models import Platform


logger = structlog.get_logger(__name__)


class OmniArbitrage:
    """Main application class for the arbitrage system."""
    
    def __init__(self, config: Config):
        self.config = config
        self._running = False
        self._shutdown_event = asyncio.Event()
        
        # Data layer
        self.aggregator = MarketDataAggregator(config)
        self.mapper = ManualMarketMapper()
        
        # Risk & tracking
        self.risk_manager = RiskManager(config)
        self.position_tracker = PositionTracker()
        
        # Detection & execution — initialized after connectors are ready
        self.analyzer: Optional[CrossExchangeAnalyzer] = None
        self.trading_executor = None
        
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
            
            # Load event mappings
            mapping_count = self.mapper.load()
            logger.info("Loaded event mappings", count=mapping_count)
            
            # Initialize cross-exchange analyzer
            poly_connector = self.aggregator.get_connector(Platform.POLYMARKET)
            op_connector = self.aggregator.get_connector(Platform.OPINION)
            
            if poly_connector and op_connector:
                self.analyzer = CrossExchangeAnalyzer(poly_connector, op_connector)
            else:
                logger.warning(
                    "Cannot initialize CrossExchangeAnalyzer — "
                    "both Polymarket and Opinion connectors are required"
                )
            
            # Initialize trading executor
            trading_mode = TradingMode.MOCK if self.config.general.dry_run else TradingMode.REAL
            if poly_connector:
                self.trading_executor = TradingExecutorFactory.create(
                    mode=trading_mode,
                    connector=poly_connector,
                )
            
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
            if not self.analyzer:
                logger.debug("No analyzer available, skipping cycle")
                return
            
            # Get active event mappings
            mappings = self.mapper.get_all(active_only=True)
            if not mappings:
                logger.debug("No active event mappings configured")
                return
            
            # Analyze all mappings for cross-exchange spreads
            snapshots = await self.analyzer.analyze_all(mappings)
            
            # Process snapshots that have opportunities
            for snapshot in snapshots:
                if snapshot.has_opportunity:
                    self._opportunities_found += 1
                    
                    best = snapshot.best_outcome
                    if best:
                        logger.info(
                            "Found cross-exchange opportunity",
                            event=snapshot.mapping.event_name,
                            outcome=best.outcome_name,
                            direction=best.best_direction,
                            spread_bps=float(best.best_spread_bps),
                        )
                        
                        await self._process_snapshot(snapshot)
                    
        except Exception as e:
            logger.error("Error in arbitrage cycle", error=str(e))
    
    async def _process_snapshot(self, snapshot) -> None:
        """Process a spread snapshot with a detected opportunity."""
        best = snapshot.best_outcome
        if not best:
            return
        
        if self.config.general.dry_run:
            # Simulation mode — log the opportunity
            logger.info(
                "🔍 [DRY RUN] Would execute arbitrage",
                event=snapshot.mapping.event_name,
                outcome=best.outcome_name,
                direction=best.best_direction,
                spread_bps=float(best.best_spread_bps),
                poly_ask=float(best.poly_best_ask) if best.poly_best_ask else None,
                poly_bid=float(best.poly_best_bid) if best.poly_best_bid else None,
                op_ask=float(best.op_best_ask) if best.op_best_ask else None,
                op_bid=float(best.op_best_bid) if best.op_best_bid else None,
            )
            self._trades_executed += 1
        else:
            # Real execution via TradingExecutorFactory
            if self.trading_executor:
                logger.info(
                    "🚀 Executing arbitrage",
                    event=snapshot.mapping.event_name,
                    direction=best.best_direction,
                    spread_bps=float(best.best_spread_bps),
                )
                # TODO: Create Order from snapshot and execute via trading_executor
                # result = await self.trading_executor.execute_trade(order)
                logger.warning("Real execution not yet wired — use scripts for trading")
    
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
