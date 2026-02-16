"""
SQLite Storage for Trading System.

Lightweight database for storing mock trading data:
- Accounts (multi-account support)
- Positions (with cost tracking)
- Trades (with actual cost/proceeds)

Usage:
    db = TradingDatabase("data/trading.db")
    await db.initialize()
    
    account_id = await db.create_account("test_strategy", 1000)
    await db.save_trade(account_id, trade_result)
"""

import aiosqlite
import structlog
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import List, Optional

from omni_arb.models import OrderSide


logger = structlog.get_logger(__name__)


# ============================================================
# Data Models
# ============================================================

@dataclass
class Account:
    """账户信息"""
    id: int
    name: str
    initial_balance: Decimal
    available_balance: Decimal
    created_at: datetime


@dataclass
class PositionRecord:
    """持仓记录（含完整成本信息）"""
    id: int
    account_id: int
    market_id: str
    outcome: str
    size: Decimal
    total_cost: Decimal  # 累计成本（含所有买入手续费）
    is_closed: bool = False
    realized_pnl: Decimal = Decimal("0")
    created_at: Optional[datetime] = None
    
    @property
    def avg_cost_per_share(self) -> Decimal:
        """每股平均成本 = 总成本 / 数量"""
        if self.size > 0:
            return self.total_cost / self.size
        return Decimal("0")


@dataclass
class TradeRecord:
    """交易记录"""
    id: int
    account_id: int
    position_id: Optional[int]
    order_id: str
    side: str
    filled_price: Decimal
    filled_size: Decimal
    commission: Decimal
    actual_cost: Optional[Decimal]      # 买入时有效
    actual_proceeds: Optional[Decimal]  # 卖出时有效
    realized_pnl: Decimal
    executed_at: datetime


# ============================================================
# Database Schema
# ============================================================

SCHEMA_SQL = """
-- 账户表
CREATE TABLE IF NOT EXISTS accounts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE,
    initial_balance REAL NOT NULL,
    available_balance REAL NOT NULL,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

-- 持仓表
CREATE TABLE IF NOT EXISTS positions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    account_id INTEGER NOT NULL,
    market_id TEXT NOT NULL,
    outcome TEXT NOT NULL,
    size REAL NOT NULL,
    total_cost REAL NOT NULL,
    is_closed INTEGER DEFAULT 0,
    realized_pnl REAL DEFAULT 0,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

-- 交易表
CREATE TABLE IF NOT EXISTS trades (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    account_id INTEGER NOT NULL,
    position_id INTEGER,
    order_id TEXT,
    side TEXT NOT NULL,
    filled_price REAL NOT NULL,
    filled_size REAL NOT NULL,
    commission REAL DEFAULT 0,
    actual_cost REAL,
    actual_proceeds REAL,
    realized_pnl REAL DEFAULT 0,
    executed_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

-- 套利快照表
CREATE TABLE IF NOT EXISTS arbitrage_snapshots (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    timestamp TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    market_count INTEGER NOT NULL,
    opportunity_count INTEGER NOT NULL,
    scan_size REAL NOT NULL,
    min_profit_pct REAL NOT NULL
);

-- 套利机会表
CREATE TABLE IF NOT EXISTS arbitrage_opportunities (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    snapshot_id INTEGER NOT NULL,
    market_id TEXT NOT NULL,
    question TEXT,
    yes_token_id TEXT,
    no_token_id TEXT,
    yes_price REAL,
    no_price REAL,
    theoretical_profit_pct REAL,
    yes_ask REAL,
    no_ask REAL,
    real_yes_avg_cost REAL,
    real_no_avg_cost REAL,
    real_profit_pct REAL,
    real_profit_abs REAL,
    liquidity_yes REAL,
    liquidity_no REAL,
    gas_cost REAL,
    sim_size REAL,
    filled_size REAL,
    analyzed INTEGER DEFAULT 0,
    orderbook_yes TEXT,
    orderbook_no TEXT
);

-- 索引
CREATE INDEX IF NOT EXISTS idx_positions_account ON positions(account_id);
CREATE INDEX IF NOT EXISTS idx_trades_account ON trades(account_id);
CREATE INDEX IF NOT EXISTS idx_trades_position ON trades(position_id);
CREATE INDEX IF NOT EXISTS idx_arb_opp_snapshot ON arbitrage_opportunities(snapshot_id);
CREATE INDEX IF NOT EXISTS idx_arb_snapshot_time ON arbitrage_snapshots(timestamp);
"""


# ============================================================
# TradingDatabase Class
# ============================================================

class TradingDatabase:
    """
    SQLite 交易数据库。
    
    支持多账户、持仓追踪、交易记录。
    """
    
    def __init__(self, db_path: str = "data/trading.db"):
        self.db_path = Path(db_path)
        self._connection: Optional[aiosqlite.Connection] = None
    
    async def initialize(self) -> None:
        """初始化数据库"""
        # 创建目录
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        
        # 连接数据库
        self._connection = await aiosqlite.connect(str(self.db_path))
        self._connection.row_factory = aiosqlite.Row
        
        # 创建表
        await self._connection.executescript(SCHEMA_SQL)
        await self._connection.commit()
        
        logger.info("Trading database initialized", path=str(self.db_path))
    
    async def close(self) -> None:
        """关闭数据库连接"""
        if self._connection:
            await self._connection.close()
            self._connection = None
    
    @property
    def conn(self) -> aiosqlite.Connection:
        """获取数据库连接"""
        if self._connection is None:
            raise RuntimeError("Database not initialized")
        return self._connection
    
    # ========================================
    # 账户操作
    # ========================================
    
    async def create_account(
        self,
        name: str,
        initial_balance: Decimal,
    ) -> int:
        """
        创建新账户。
        
        Args:
            name: 账户名称
            initial_balance: 初始资金
            
        Returns:
            新账户 ID
        """
        cursor = await self.conn.execute(
            """
            INSERT INTO accounts (name, initial_balance, available_balance)
            VALUES (?, ?, ?)
            """,
            (name, float(initial_balance), float(initial_balance)),
        )
        await self.conn.commit()
        
        account_id = cursor.lastrowid
        logger.info(
            "Account created",
            account_id=account_id,
            name=name,
            initial_balance=float(initial_balance),
        )
        return account_id
    
    async def get_account(self, account_id: int) -> Optional[Account]:
        """获取账户信息"""
        cursor = await self.conn.execute(
            "SELECT * FROM accounts WHERE id = ?",
            (account_id,),
        )
        row = await cursor.fetchone()
        
        if row is None:
            return None
        
        return Account(
            id=row["id"],
            name=row["name"],
            initial_balance=Decimal(str(row["initial_balance"])),
            available_balance=Decimal(str(row["available_balance"])),
            created_at=row["created_at"],
        )
    
    async def get_or_create_account(
        self,
        name: str,
        initial_balance: Decimal,
    ) -> int:
        """获取或创建账户"""
        cursor = await self.conn.execute(
            "SELECT id FROM accounts WHERE name = ?",
            (name,),
        )
        row = await cursor.fetchone()
        
        if row:
            return row["id"]
        
        return await self.create_account(name, initial_balance)
    
    async def update_balance(
        self,
        account_id: int,
        delta: Decimal,
    ) -> Decimal:
        """
        更新账户余额。
        
        Args:
            account_id: 账户 ID
            delta: 变化量（正数增加，负数减少）
            
        Returns:
            更新后的余额
        """
        await self.conn.execute(
            """
            UPDATE accounts 
            SET available_balance = available_balance + ?
            WHERE id = ?
            """,
            (float(delta), account_id),
        )
        await self.conn.commit()
        
        account = await self.get_account(account_id)
        return account.available_balance if account else Decimal("0")
    
    async def get_balance(self, account_id: int) -> Decimal:
        """获取可用余额"""
        account = await self.get_account(account_id)
        return account.available_balance if account else Decimal("0")
    
    # ========================================
    # 持仓操作
    # ========================================
    
    async def get_position(
        self,
        account_id: int,
        market_id: str,
        outcome: str,
    ) -> Optional[PositionRecord]:
        """获取指定持仓"""
        cursor = await self.conn.execute(
            """
            SELECT * FROM positions 
            WHERE account_id = ? AND market_id = ? AND outcome = ? AND is_closed = 0
            """,
            (account_id, market_id, outcome),
        )
        row = await cursor.fetchone()
        
        if row is None:
            return None
        
        return PositionRecord(
            id=row["id"],
            account_id=row["account_id"],
            market_id=row["market_id"],
            outcome=row["outcome"],
            size=Decimal(str(row["size"])),
            total_cost=Decimal(str(row["total_cost"])),
            is_closed=bool(row["is_closed"]),
            realized_pnl=Decimal(str(row["realized_pnl"])),
            created_at=row["created_at"],
        )
    
    async def get_positions(
        self,
        account_id: int,
        include_closed: bool = False,
    ) -> List[PositionRecord]:
        """获取账户所有持仓"""
        if include_closed:
            query = "SELECT * FROM positions WHERE account_id = ?"
            params = (account_id,)
        else:
            query = "SELECT * FROM positions WHERE account_id = ? AND is_closed = 0"
            params = (account_id,)
        
        cursor = await self.conn.execute(query, params)
        rows = await cursor.fetchall()
        
        return [
            PositionRecord(
                id=row["id"],
                account_id=row["account_id"],
                market_id=row["market_id"],
                outcome=row["outcome"],
                size=Decimal(str(row["size"])),
                total_cost=Decimal(str(row["total_cost"])),
                is_closed=bool(row["is_closed"]),
                realized_pnl=Decimal(str(row["realized_pnl"])),
                created_at=row["created_at"],
            )
            for row in rows
        ]
    
    async def create_position(
        self,
        account_id: int,
        market_id: str,
        outcome: str,
        size: Decimal,
        total_cost: Decimal,
    ) -> int:
        """创建新持仓"""
        cursor = await self.conn.execute(
            """
            INSERT INTO positions (account_id, market_id, outcome, size, total_cost)
            VALUES (?, ?, ?, ?, ?)
            """,
            (account_id, market_id, outcome, float(size), float(total_cost)),
        )
        await self.conn.commit()
        return cursor.lastrowid
    
    async def update_position(
        self,
        position_id: int,
        size: Decimal,
        total_cost: Decimal,
    ) -> None:
        """更新持仓"""
        await self.conn.execute(
            """
            UPDATE positions SET size = ?, total_cost = ?
            WHERE id = ?
            """,
            (float(size), float(total_cost), position_id),
        )
        await self.conn.commit()
    
    async def close_position(
        self,
        position_id: int,
        realized_pnl: Decimal,
    ) -> None:
        """关闭持仓"""
        await self.conn.execute(
            """
            UPDATE positions 
            SET is_closed = 1, size = 0, realized_pnl = ?
            WHERE id = ?
            """,
            (float(realized_pnl), position_id),
        )
        await self.conn.commit()
    
    # ========================================
    # 交易记录
    # ========================================
    
    async def save_trade(
        self,
        account_id: int,
        order_id: str,
        side: OrderSide,
        filled_price: Decimal,
        filled_size: Decimal,
        commission: Decimal,
        actual_cost: Optional[Decimal] = None,
        actual_proceeds: Optional[Decimal] = None,
        realized_pnl: Decimal = Decimal("0"),
        position_id: Optional[int] = None,
    ) -> int:
        """保存交易记录"""
        cursor = await self.conn.execute(
            """
            INSERT INTO trades (
                account_id, position_id, order_id, side,
                filled_price, filled_size, commission,
                actual_cost, actual_proceeds, realized_pnl
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                account_id,
                position_id,
                order_id,
                side.value,
                float(filled_price),
                float(filled_size),
                float(commission),
                float(actual_cost) if actual_cost else None,
                float(actual_proceeds) if actual_proceeds else None,
                float(realized_pnl),
            ),
        )
        await self.conn.commit()
        return cursor.lastrowid
    
    async def get_trades(
        self,
        account_id: int,
        limit: int = 100,
    ) -> List[TradeRecord]:
        """获取交易记录"""
        cursor = await self.conn.execute(
            """
            SELECT * FROM trades 
            WHERE account_id = ?
            ORDER BY executed_at DESC
            LIMIT ?
            """,
            (account_id, limit),
        )
        rows = await cursor.fetchall()
        
        return [
            TradeRecord(
                id=row["id"],
                account_id=row["account_id"],
                position_id=row["position_id"],
                order_id=row["order_id"],
                side=row["side"],
                filled_price=Decimal(str(row["filled_price"])),
                filled_size=Decimal(str(row["filled_size"])),
                commission=Decimal(str(row["commission"])),
                actual_cost=Decimal(str(row["actual_cost"])) if row["actual_cost"] else None,
                actual_proceeds=Decimal(str(row["actual_proceeds"])) if row["actual_proceeds"] else None,
                realized_pnl=Decimal(str(row["realized_pnl"])),
                executed_at=row["executed_at"],
            )
            for row in rows
        ]
    
    # ========================================
    # 统计
    # ========================================
    
    async def get_account_summary(self, account_id: int) -> dict:
        """
        获取账户汇总信息。
        
        Returns:
            {
                "initial_balance": ...,
                "available_balance": ...,
                "total_cost_in_positions": ...,
                "total_realized_pnl": ...,
                "trade_count": ...,
            }
        """
        account = await self.get_account(account_id)
        if not account:
            return {}
        
        # 持仓成本
        cursor = await self.conn.execute(
            """
            SELECT COALESCE(SUM(total_cost), 0) as total_cost
            FROM positions
            WHERE account_id = ? AND is_closed = 0
            """,
            (account_id,),
        )
        row = await cursor.fetchone()
        total_cost_in_positions = Decimal(str(row["total_cost"]))
        
        # 已实现盈亏
        cursor = await self.conn.execute(
            """
            SELECT COALESCE(SUM(realized_pnl), 0) as total_pnl
            FROM trades
            WHERE account_id = ?
            """,
            (account_id,),
        )
        row = await cursor.fetchone()
        total_realized_pnl = Decimal(str(row["total_pnl"]))
        
        # 交易次数
        cursor = await self.conn.execute(
            "SELECT COUNT(*) as count FROM trades WHERE account_id = ?",
            (account_id,),
        )
        row = await cursor.fetchone()
        trade_count = row["count"]
        
        return {
            "initial_balance": account.initial_balance,
            "available_balance": account.available_balance,
            "total_cost_in_positions": total_cost_in_positions,
            "total_realized_pnl": total_realized_pnl,
            "trade_count": trade_count,
            "total_equity": account.available_balance + total_cost_in_positions,
        }
    
    # ========================================
    # 套利快照
    # ========================================
    
    async def save_arbitrage_snapshot(
        self,
        opportunities: list,
        scan_size: float = 100.0,
        min_profit_pct: float = 0.5,
        market_count: int = 0,
    ) -> int:
        """
        保存套利扫描快照。
        
        Args:
            opportunities: ArbitrageOpportunity 列表
            scan_size: 扫描时使用的模拟买入数量
            min_profit_pct: 最小利润百分比过滤
            market_count: 扫描的市场总数
            
        Returns:
            snapshot_id
        """
        # 创建快照记录
        cursor = await self.conn.execute(
            """
            INSERT INTO arbitrage_snapshots 
                (market_count, opportunity_count, scan_size, min_profit_pct)
            VALUES (?, ?, ?, ?)
            """,
            (market_count, len(opportunities), scan_size, min_profit_pct),
        )
        await self.conn.commit()
        snapshot_id = cursor.lastrowid
        
        # 保存每个机会
        for opp in opportunities:
            await self.conn.execute(
                """
                INSERT INTO arbitrage_opportunities (
                    snapshot_id, market_id, question,
                    yes_token_id, no_token_id,
                    yes_price, no_price, theoretical_profit_pct,
                    yes_ask, no_ask,
                    real_yes_avg_cost, real_no_avg_cost,
                    real_profit_pct, real_profit_abs,
                    liquidity_yes, liquidity_no,
                    gas_cost, sim_size, filled_size, analyzed,
                    orderbook_yes, orderbook_no
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    snapshot_id,
                    opp.market_id,
                    opp.question,
                    opp.yes_token_id,
                    opp.no_token_id,
                    float(opp.yes_price),
                    float(opp.no_price),
                    float(opp.theoretical_profit_pct),
                    float(opp.yes_ask) if opp.yes_ask else None,
                    float(opp.no_ask) if opp.no_ask else None,
                    float(opp.real_yes_avg_cost) if opp.real_yes_avg_cost else None,
                    float(opp.real_no_avg_cost) if opp.real_no_avg_cost else None,
                    float(opp.real_profit_pct) if opp.real_profit_pct is not None else None,
                    float(opp.real_profit_abs) if opp.real_profit_abs is not None else None,
                    float(opp.liquidity_yes) if opp.liquidity_yes else None,
                    float(opp.liquidity_no) if opp.liquidity_no else None,
                    float(opp.gas_cost),
                    float(opp.sim_size),
                    float(opp.filled_size) if opp.filled_size else None,
                    1 if opp.analyzed else 0,
                    opp.orderbook_yes_json,
                    opp.orderbook_no_json,
                ),
            )
        
        await self.conn.commit()
        
        logger.info(
            "Arbitrage snapshot saved",
            snapshot_id=snapshot_id,
            opportunities=len(opportunities),
        )
        
        return snapshot_id
    
    async def get_arbitrage_snapshots(self, limit: int = 10) -> list:
        """获取最近的套利快照列表"""
        cursor = await self.conn.execute(
            """
            SELECT * FROM arbitrage_snapshots
            ORDER BY timestamp DESC
            LIMIT ?
            """,
            (limit,),
        )
        rows = await cursor.fetchall()
        return [dict(row) for row in rows]
    
    async def get_arbitrage_opportunities(self, snapshot_id: int) -> list:
        """获取指定快照的套利机会"""
        cursor = await self.conn.execute(
            """
            SELECT * FROM arbitrage_opportunities
            WHERE snapshot_id = ?
            ORDER BY real_profit DESC
            """,
            (snapshot_id,),
        )
        rows = await cursor.fetchall()
        return [dict(row) for row in rows]

