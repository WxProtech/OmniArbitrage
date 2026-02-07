"""Database operations for OmniArbitrage.

Uses asyncpg for PostgreSQL async operations.
"""

from datetime import datetime
from decimal import Decimal
from typing import List, Optional, Dict, Any
import json

import asyncpg
import structlog

from omni_arb.models import (
    UnifiedMarket,
    ArbitrageOpportunity,
    Order,
    Position,
    Platform,
    OrderStatus,
)


logger = structlog.get_logger(__name__)


# SQL for creating tables
CREATE_TABLES_SQL = """
-- Markets table
CREATE TABLE IF NOT EXISTS markets (
    id SERIAL PRIMARY KEY,
    platform VARCHAR(50) NOT NULL,
    market_id VARCHAR(255) NOT NULL,
    question TEXT NOT NULL,
    description TEXT,
    end_time TIMESTAMPTZ,
    created_at TIMESTAMPTZ DEFAULT NOW(),
    updated_at TIMESTAMPTZ DEFAULT NOW(),
    metadata JSONB,
    UNIQUE(platform, market_id)
);

-- Price history (time-series)
CREATE TABLE IF NOT EXISTS prices (
    id SERIAL PRIMARY KEY,
    platform VARCHAR(50) NOT NULL,
    market_id VARCHAR(255) NOT NULL,
    outcome VARCHAR(255) NOT NULL,
    price DECIMAL(18, 8) NOT NULL,
    liquidity DECIMAL(18, 2),
    recorded_at TIMESTAMPTZ DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_prices_market_time 
ON prices (platform, market_id, recorded_at DESC);

-- Detected arbitrage opportunities
CREATE TABLE IF NOT EXISTS opportunities (
    id VARCHAR(255) PRIMARY KEY,
    opportunity_type VARCHAR(50) NOT NULL,
    buy_platform VARCHAR(50) NOT NULL,
    buy_market_id VARCHAR(255) NOT NULL,
    buy_outcome VARCHAR(255) NOT NULL,
    buy_price DECIMAL(18, 8) NOT NULL,
    sell_platform VARCHAR(50) NOT NULL,
    sell_market_id VARCHAR(255) NOT NULL,
    sell_outcome VARCHAR(255) NOT NULL,
    sell_price DECIMAL(18, 8) NOT NULL,
    spread_bps DECIMAL(18, 4) NOT NULL,
    expected_profit_usd DECIMAL(18, 4) NOT NULL,
    max_size_usd DECIMAL(18, 4) NOT NULL,
    detected_at TIMESTAMPTZ NOT NULL,
    executed BOOLEAN DEFAULT FALSE,
    executed_at TIMESTAMPTZ,
    execution_result JSONB
);

CREATE INDEX IF NOT EXISTS idx_opportunities_detected 
ON opportunities (detected_at DESC);

-- Trade orders
CREATE TABLE IF NOT EXISTS orders (
    id VARCHAR(255) PRIMARY KEY,
    platform VARCHAR(50) NOT NULL,
    market_id VARCHAR(255) NOT NULL,
    outcome VARCHAR(255) NOT NULL,
    side VARCHAR(10) NOT NULL,
    price DECIMAL(18, 8) NOT NULL,
    size DECIMAL(18, 8) NOT NULL,
    filled_size DECIMAL(18, 8) DEFAULT 0,
    status VARCHAR(50) NOT NULL,
    created_at TIMESTAMPTZ NOT NULL,
    updated_at TIMESTAMPTZ,
    filled_at TIMESTAMPTZ,
    tx_hash VARCHAR(255),
    error_message TEXT,
    opportunity_id VARCHAR(255) REFERENCES opportunities(id)
);

CREATE INDEX IF NOT EXISTS idx_orders_status ON orders (status);

-- Positions
CREATE TABLE IF NOT EXISTS positions (
    id SERIAL PRIMARY KEY,
    platform VARCHAR(50) NOT NULL,
    market_id VARCHAR(255) NOT NULL,
    outcome VARCHAR(255) NOT NULL,
    size DECIMAL(18, 8) NOT NULL,
    avg_entry_price DECIMAL(18, 8) NOT NULL,
    current_price DECIMAL(18, 8),
    unrealized_pnl DECIMAL(18, 4) DEFAULT 0,
    realized_pnl DECIMAL(18, 4) DEFAULT 0,
    updated_at TIMESTAMPTZ DEFAULT NOW(),
    UNIQUE(platform, market_id, outcome)
);

-- PnL summary
CREATE TABLE IF NOT EXISTS pnl_summary (
    id SERIAL PRIMARY KEY,
    period_start TIMESTAMPTZ NOT NULL,
    period_end TIMESTAMPTZ NOT NULL,
    total_trades INTEGER NOT NULL,
    winning_trades INTEGER NOT NULL,
    losing_trades INTEGER NOT NULL,
    gross_profit DECIMAL(18, 4) NOT NULL,
    gross_loss DECIMAL(18, 4) NOT NULL,
    net_pnl DECIMAL(18, 4) NOT NULL,
    fees_paid DECIMAL(18, 4) DEFAULT 0,
    created_at TIMESTAMPTZ DEFAULT NOW()
);
"""


class Database:
    """Async PostgreSQL database handler."""
    
    def __init__(self, url: str):
        """
        Initialize database connection.
        
        Args:
            url: PostgreSQL connection URL
        """
        self.url = url
        self._pool: Optional[asyncpg.Pool] = None
    
    async def connect(self) -> None:
        """Establish database connection pool."""
        self._pool = await asyncpg.create_pool(
            self.url,
            min_size=2,
            max_size=10,
        )
        logger.info("Database connection pool created")
    
    async def close(self) -> None:
        """Close database connection pool."""
        if self._pool:
            await self._pool.close()
            self._pool = None
        logger.info("Database connection pool closed")
    
    async def initialize_tables(self) -> None:
        """Create tables if they don't exist."""
        async with self._pool.acquire() as conn:
            await conn.execute(CREATE_TABLES_SQL)
        logger.info("Database tables initialized")
    
    # ========== Markets ==========
    
    async def upsert_market(self, market: UnifiedMarket) -> None:
        """Insert or update a market."""
        async with self._pool.acquire() as conn:
            await conn.execute("""
                INSERT INTO markets (platform, market_id, question, description, end_time, metadata, updated_at)
                VALUES ($1, $2, $3, $4, $5, $6, NOW())
                ON CONFLICT (platform, market_id) 
                DO UPDATE SET question = $3, description = $4, end_time = $5, 
                              metadata = $6, updated_at = NOW()
            """,
                market.platform.value,
                market.market_id,
                market.question,
                market.description,
                market.end_time,
                json.dumps({"tags": market.tags}),
            )
    
    async def record_price(
        self,
        platform: Platform,
        market_id: str,
        outcome: str,
        price: Decimal,
        liquidity: Optional[Decimal] = None
    ) -> None:
        """Record a price point."""
        async with self._pool.acquire() as conn:
            await conn.execute("""
                INSERT INTO prices (platform, market_id, outcome, price, liquidity)
                VALUES ($1, $2, $3, $4, $5)
            """,
                platform.value,
                market_id,
                outcome,
                price,
                liquidity,
            )
    
    # ========== Opportunities ==========
    
    async def save_opportunity(self, opp: ArbitrageOpportunity) -> None:
        """Save a detected opportunity."""
        async with self._pool.acquire() as conn:
            await conn.execute("""
                INSERT INTO opportunities (
                    id, opportunity_type, buy_platform, buy_market_id, buy_outcome, buy_price,
                    sell_platform, sell_market_id, sell_outcome, sell_price,
                    spread_bps, expected_profit_usd, max_size_usd, detected_at
                ) VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, $13, $14)
                ON CONFLICT (id) DO NOTHING
            """,
                opp.id,
                opp.opportunity_type,
                opp.buy_platform.value,
                opp.buy_market_id,
                opp.buy_outcome,
                opp.buy_price,
                opp.sell_platform.value,
                opp.sell_market_id,
                opp.sell_outcome,
                opp.sell_price,
                opp.spread_bps,
                opp.expected_profit_usd,
                opp.max_size_usd,
                opp.detected_at,
            )
    
    async def mark_opportunity_executed(
        self,
        opportunity_id: str,
        result: dict
    ) -> None:
        """Mark an opportunity as executed."""
        async with self._pool.acquire() as conn:
            await conn.execute("""
                UPDATE opportunities 
                SET executed = TRUE, executed_at = NOW(), execution_result = $2
                WHERE id = $1
            """,
                opportunity_id,
                json.dumps(result),
            )
    
    async def get_recent_opportunities(
        self,
        limit: int = 100,
        executed_only: bool = False
    ) -> List[dict]:
        """Get recent opportunities."""
        async with self._pool.acquire() as conn:
            if executed_only:
                rows = await conn.fetch("""
                    SELECT * FROM opportunities 
                    WHERE executed = TRUE
                    ORDER BY detected_at DESC LIMIT $1
                """, limit)
            else:
                rows = await conn.fetch("""
                    SELECT * FROM opportunities 
                    ORDER BY detected_at DESC LIMIT $1
                """, limit)
            return [dict(row) for row in rows]
    
    # ========== Orders ==========
    
    async def save_order(self, order: Order, opportunity_id: Optional[str] = None) -> None:
        """Save an order."""
        async with self._pool.acquire() as conn:
            await conn.execute("""
                INSERT INTO orders (
                    id, platform, market_id, outcome, side, price, size,
                    filled_size, status, created_at, tx_hash, error_message, opportunity_id
                ) VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, $13)
                ON CONFLICT (id) DO UPDATE SET
                    filled_size = $8, status = $9, updated_at = NOW(),
                    tx_hash = $11, error_message = $12
            """,
                order.id,
                order.platform.value,
                order.market_id,
                order.outcome,
                order.side.value,
                order.price,
                order.size,
                order.filled_size,
                order.status.value,
                order.created_at,
                order.tx_hash,
                order.error_message,
                opportunity_id,
            )
    
    # ========== Positions ==========
    
    async def update_position(self, position: Position) -> None:
        """Update or create a position."""
        async with self._pool.acquire() as conn:
            await conn.execute("""
                INSERT INTO positions (
                    platform, market_id, outcome, size, avg_entry_price,
                    current_price, unrealized_pnl, realized_pnl
                ) VALUES ($1, $2, $3, $4, $5, $6, $7, $8)
                ON CONFLICT (platform, market_id, outcome) DO UPDATE SET
                    size = $4, avg_entry_price = $5, current_price = $6,
                    unrealized_pnl = $7, realized_pnl = $8, updated_at = NOW()
            """,
                position.platform.value,
                position.market_id,
                position.outcome,
                position.size,
                position.avg_entry_price,
                position.current_price,
                position.unrealized_pnl,
                position.realized_pnl,
            )
    
    async def get_all_positions(self) -> List[dict]:
        """Get all open positions."""
        async with self._pool.acquire() as conn:
            rows = await conn.fetch("""
                SELECT * FROM positions WHERE size > 0
            """)
            return [dict(row) for row in rows]
    
    # ========== Statistics ==========
    
    async def get_daily_stats(self, days: int = 7) -> List[dict]:
        """Get daily PnL statistics."""
        async with self._pool.acquire() as conn:
            rows = await conn.fetch("""
                SELECT 
                    DATE(detected_at) as date,
                    COUNT(*) as total_opportunities,
                    SUM(CASE WHEN executed THEN 1 ELSE 0 END) as executed_count,
                    SUM(expected_profit_usd) as total_expected_profit
                FROM opportunities
                WHERE detected_at > NOW() - INTERVAL '%s days'
                GROUP BY DATE(detected_at)
                ORDER BY date DESC
            """ % days)
            return [dict(row) for row in rows]
