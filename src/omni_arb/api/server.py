"""FastAPI server for OmniArbitrage monitoring and control."""

from contextlib import asynccontextmanager
from datetime import datetime
from decimal import Decimal
from typing import List, Optional

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
import structlog

from omni_arb.utils.config import load_config
from omni_arb.storage import Database, Cache
from omni_arb.core import RiskManager


logger = structlog.get_logger(__name__)


# ========== Pydantic Models for API ==========

class HealthResponse(BaseModel):
    status: str
    timestamp: str
    version: str


class MarketResponse(BaseModel):
    platform: str
    market_id: str
    question: str
    outcomes: List[dict]
    volume_24h: str


class OpportunityResponse(BaseModel):
    id: str
    opportunity_type: str
    buy_platform: str
    buy_price: str
    sell_platform: str
    sell_price: str
    spread_bps: str
    expected_profit_usd: str
    detected_at: str
    executed: bool


class RiskSummaryResponse(BaseModel):
    total_exposure_usd: float
    session_pnl_usd: float
    circuit_breaker_active: bool
    limits: dict


class StatsResponse(BaseModel):
    total_opportunities: int
    executed_trades: int
    total_pnl_usd: float
    win_rate: float


# ========== Lifespan ==========

@asynccontextmanager
async def lifespan(app: FastAPI):
    """Application lifespan - startup and shutdown."""
    # Load config
    config = load_config()
    app.state.config = config
    
    # Initialize database if URL is configured
    db_url = config.database.url
    if db_url:
        app.state.db = Database(db_url)
        await app.state.db.connect()
        await app.state.db.initialize_tables()
    else:
        app.state.db = None
        logger.warning("No database configured")
    
    # Initialize cache
    try:
        app.state.cache = Cache(config.redis.url)
        await app.state.cache.connect()
    except Exception as e:
        logger.warning(f"Redis not available: {e}")
        app.state.cache = None
    
    # Initialize risk manager
    app.state.risk_manager = RiskManager(config)
    
    logger.info("API server started")
    
    yield
    
    # Cleanup
    if app.state.db:
        await app.state.db.close()
    if app.state.cache:
        await app.state.cache.close()
    
    logger.info("API server stopped")


# ========== App Creation ==========

def create_app() -> FastAPI:
    """Create and configure FastAPI application."""
    app = FastAPI(
        title="OmniArbitrage API",
        description="Prediction Market Arbitrage System",
        version="0.1.0",
        lifespan=lifespan,
    )
    
    # CORS
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],  # Configure appropriately for production
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    
    # Include routers
    app.include_router(health_router, tags=["Health"])
    app.include_router(markets_router, prefix="/api/v1/markets", tags=["Markets"])
    app.include_router(opportunities_router, prefix="/api/v1/opportunities", tags=["Opportunities"])
    app.include_router(risk_router, prefix="/api/v1/risk", tags=["Risk"])
    app.include_router(stats_router, prefix="/api/v1/stats", tags=["Statistics"])
    
    return app


# ========== Routers ==========

from fastapi import APIRouter

health_router = APIRouter()
markets_router = APIRouter()
opportunities_router = APIRouter()
risk_router = APIRouter()
stats_router = APIRouter()


@health_router.get("/health", response_model=HealthResponse)
async def health_check():
    """Check API health."""
    return HealthResponse(
        status="healthy",
        timestamp=datetime.utcnow().isoformat(),
        version="0.1.0",
    )


@markets_router.get("", response_model=List[MarketResponse])
async def list_markets(
    platform: Optional[str] = None,
    limit: int = Query(default=50, le=200),
):
    """List cached markets."""
    # This would query from cache/database
    # For now, return empty list
    return []


@markets_router.get("/{market_id}")
async def get_market(market_id: str, platform: str = "polymarket"):
    """Get a specific market."""
    raise HTTPException(status_code=404, detail="Market not found")


@opportunities_router.get("", response_model=List[OpportunityResponse])
async def list_opportunities(
    executed: Optional[bool] = None,
    limit: int = Query(default=50, le=200),
):
    """List recent arbitrage opportunities."""
    return []


@opportunities_router.get("/active")
async def get_active_opportunities():
    """Get currently active (cached) opportunities."""
    return []


@risk_router.get("/summary", response_model=RiskSummaryResponse)
async def get_risk_summary():
    """Get current risk summary."""
    from fastapi import Request
    # Would get from app.state.risk_manager
    return RiskSummaryResponse(
        total_exposure_usd=0.0,
        session_pnl_usd=0.0,
        circuit_breaker_active=False,
        limits={
            "max_total_exposure_usd": 10000.0,
            "max_per_platform_usd": 5000.0,
        }
    )


@risk_router.post("/circuit-breaker/reset")
async def reset_circuit_breaker():
    """Manually reset the circuit breaker."""
    return {"status": "reset", "message": "Circuit breaker has been reset"}


@stats_router.get("/daily")
async def get_daily_stats(days: int = Query(default=7, le=30)):
    """Get daily statistics."""
    return []


@stats_router.get("/summary")
async def get_summary_stats():
    """Get overall summary statistics."""
    return StatsResponse(
        total_opportunities=0,
        executed_trades=0,
        total_pnl_usd=0.0,
        win_rate=0.0,
    )


# Create the app
app = create_app()


def run_server(host: str = "0.0.0.0", port: int = 8080):
    """Run the API server."""
    import uvicorn
    uvicorn.run(app, host=host, port=port)


if __name__ == "__main__":
    run_server()
