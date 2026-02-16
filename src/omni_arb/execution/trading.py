"""
Trading Executor Module - Dual-mode trading system with capital management.

Supports two modes:
- MOCK: Simulates trades using real orderbook data, records to SQLite
- REAL: Executes actual trades via Polymarket API

Usage:
    from omni_arb.execution.trading import TradingExecutorFactory, TradingMode
    
    db = TradingDatabase("data/trading.db")
    await db.initialize()
    account_id = await db.create_account("test", 1000)
    
    executor = TradingExecutorFactory.create(
        mode=TradingMode.MOCK,
        connector=connector,
        database=db,
        account_id=account_id,
    )
    result = await executor.execute_trade(order)
"""

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime, timezone
from decimal import Decimal
from enum import Enum
from typing import List, Optional, Tuple, TYPE_CHECKING

import structlog

from omni_arb.models import Order, OrderSide, OrderStatus, Position, Platform

if TYPE_CHECKING:
    from omni_arb.connectors.polymarket import PolymarketConnector
    from omni_arb.storage.sqlite_store import TradingDatabase
    from omni_arb.connectors.polymarket.models import OrderBook


logger = structlog.get_logger(__name__)


def simulate_orderbook_fill(
    orderbook: "OrderBook",
    side: OrderSide,
    requested_size: Decimal,
) -> Tuple[Decimal, Decimal, Decimal]:
    """
    模拟订单簿吃单，计算加权平均成交价格。
    
    Args:
        orderbook: 订单簿数据
        side: 交易方向 (BUY 吃 asks, SELL 吃 bids)
        requested_size: 请求数量
        
    Returns:
        (filled_size, avg_price, total_cost): 成交数量、加权平均价格、总成本
        
    Example:
        买入 50 单位，订单簿 asks:
        - 0.55: 10 单位
        - 0.56: 30 单位
        - 0.58: 20 单位
        
        实际成交: 50 单位 (10+30+10)
        总成本: 0.55*10 + 0.56*30 + 0.58*10 = 28.1
        加权平均价格: 28.1 / 50 = 0.562
    """
    # 根据方向选择吃单的一侧
    # BUY -> 吃 asks (从低价到高价)
    # SELL -> 吃 bids (从高价到低价)
    levels = orderbook.asks if side == OrderSide.BUY else orderbook.bids
    
    if not levels:
        return Decimal("0"), Decimal("0"), Decimal("0")
    
    remaining = requested_size
    total_cost = Decimal("0")
    filled_size = Decimal("0")
    
    for level in levels:
        if remaining <= Decimal("0"):
            break
        
        # 计算这一档可以吃多少
        take_size = min(remaining, level.size)
        level_cost = take_size * level.price
        
        filled_size += take_size
        total_cost += level_cost
        remaining -= take_size
        
        logger.debug(
            "Orderbook level consumed",
            price=float(level.price),
            available=float(level.size),
            taken=float(take_size),
            remaining=float(remaining),
        )
    
    # 计算加权平均价格
    avg_price = total_cost / filled_size if filled_size > 0 else Decimal("0")
    
    logger.info(
        "Orderbook fill simulation",
        side=side.value,
        requested=float(requested_size),
        filled=float(filled_size),
        avg_price=float(avg_price),
        total_cost=float(total_cost),
    )
    
    return filled_size, avg_price, total_cost


class TradingMode(str, Enum):
    """Trading execution mode."""
    MOCK = "mock"   # 模拟交易，仅数据库记录
    REAL = "real"   # 实盘交易


class InsufficientFundsError(Exception):
    """余额不足异常"""
    pass


@dataclass
class TradeResult:
    """交易执行结果"""
    order_id: str
    is_mock: bool  # True = 模拟交易
    
    # 原始订单信息
    market_id: str
    outcome: str
    side: OrderSide
    
    # 成交信息
    requested_price: Decimal
    requested_size: Decimal
    filled_price: Decimal
    filled_size: Decimal
    
    # 费用
    commission: Decimal = Decimal("0")
    slippage: Decimal = Decimal("0")  # 滑点 (filled_price - requested_price)
    
    # 实际金额（核心修正）
    actual_cost: Decimal = Decimal("0")      # 买入时：实际花费
    actual_proceeds: Decimal = Decimal("0")  # 卖出时：实际收入
    
    # PnL (仅平仓时有效)
    realized_pnl: Decimal = Decimal("0")
    
    # 时间戳
    executed_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    
    # 状态
    success: bool = True
    error_message: Optional[str] = None
    
    @property
    def total_cost(self) -> Decimal:
        """交易总成本 = 成交金额 + 手续费"""
        return self.filled_price * self.filled_size + self.commission
    
    @property
    def net_value(self) -> Decimal:
        """净值（买入为负，卖出为正）"""
        if self.side == OrderSide.BUY:
            return -self.actual_cost
        return self.actual_proceeds


class TradingExecutorBase(ABC):
    """
    交易执行器抽象基类。
    
    定义统一的交易接口，具体实现（Mock/Real）继承此类。
    支持资金管理和数据库持久化。
    """
    
    def __init__(
        self,
        connector: "PolymarketConnector",
        database: Optional["TradingDatabase"] = None,
        account_id: Optional[int] = None,
    ):
        self.connector = connector
        self.database = database
        self.account_id = account_id
        
        # 内存中的持仓缓存（无数据库时使用）
        self._positions: dict[str, Position] = {}
    
    @property
    @abstractmethod
    def mode(self) -> TradingMode:
        """返回当前交易模式"""
        pass
    
    @abstractmethod
    async def execute_trade(self, order: Order) -> TradeResult:
        """
        执行交易。
        
        Args:
            order: 待执行的订单
            
        Returns:
            TradeResult: 交易结果
        """
        pass
    
    async def get_balance(self) -> Decimal:
        """获取可用余额"""
        if self.database and self.account_id:
            return await self.database.get_balance(self.account_id)
        return Decimal("999999")  # 无数据库时返回无限余额
    
    async def check_balance(self, required: Decimal) -> bool:
        """检查余额是否足够"""
        balance = await self.get_balance()
        return balance >= required
    
    async def get_positions(self) -> List[Position]:
        """获取所有持仓"""
        if self.database and self.account_id:
            from omni_arb.storage.sqlite_store import PositionRecord
            records = await self.database.get_positions(self.account_id)
            return [
                Position(
                    platform=Platform.POLYMARKET,
                    market_id=r.market_id,
                    outcome=r.outcome,
                    size=r.size,
                    avg_entry_price=r.avg_cost_per_share,
                    current_price=r.avg_cost_per_share,
                )
                for r in records
            ]
        return list(self._positions.values())
    
    async def get_position(self, market_id: str, outcome: str) -> Optional[Position]:
        """获取指定市场的持仓"""
        if self.database and self.account_id:
            record = await self.database.get_position(self.account_id, market_id, outcome)
            if record:
                return Position(
                    platform=Platform.POLYMARKET,
                    market_id=record.market_id,
                    outcome=record.outcome,
                    size=record.size,
                    avg_entry_price=record.avg_cost_per_share,
                    current_price=record.avg_cost_per_share,
                )
            return None
        
        key = f"{market_id}:{outcome}"
        return self._positions.get(key)
    
    async def _update_position_buy(
        self,
        result: TradeResult,
    ) -> Optional[int]:
        """
        买入时更新持仓。
        
        Returns:
            position_id: 持仓 ID
        """
        if self.database and self.account_id:
            # 数据库模式
            position = await self.database.get_position(
                self.account_id, result.market_id, result.outcome
            )
            
            if position is None:
                # 新建持仓
                position_id = await self.database.create_position(
                    account_id=self.account_id,
                    market_id=result.market_id,
                    outcome=result.outcome,
                    size=result.filled_size,
                    total_cost=result.actual_cost,
                )
            else:
                # 增加持仓
                new_size = position.size + result.filled_size
                new_cost = position.total_cost + result.actual_cost
                await self.database.update_position(position.id, new_size, new_cost)
                position_id = position.id
            
            # 更新余额（扣款）
            await self.database.update_balance(self.account_id, -result.actual_cost)
            
            return position_id
        else:
            # 内存模式
            key = f"{result.market_id}:{result.outcome}"
            current = self._positions.get(key)
            
            if current is None:
                self._positions[key] = Position(
                    platform=Platform.POLYMARKET,
                    market_id=result.market_id,
                    outcome=result.outcome,
                    size=result.filled_size,
                    avg_entry_price=result.filled_price,
                    current_price=result.filled_price,
                )
            else:
                total_cost = current.size * current.avg_entry_price + result.actual_cost
                new_size = current.size + result.filled_size
                current.avg_entry_price = total_cost / new_size
                current.size = new_size
            
            return None
    
    async def _update_position_sell(
        self,
        result: TradeResult,
    ) -> tuple[Optional[int], Decimal]:
        """
        卖出时更新持仓。
        
        Returns:
            (position_id, realized_pnl)
        """
        realized_pnl = Decimal("0")
        position_id = None
        
        if self.database and self.account_id:
            # 数据库模式
            position = await self.database.get_position(
                self.account_id, result.market_id, result.outcome
            )
            
            if position is not None:
                position_id = position.id
                
                # 计算 PnL = 实际收入 - (持仓成本 * 卖出比例)
                sell_ratio = result.filled_size / position.size
                cost_basis = position.total_cost * sell_ratio
                realized_pnl = result.actual_proceeds - cost_basis
                
                new_size = position.size - result.filled_size
                new_cost = position.total_cost - cost_basis
                
                if new_size <= Decimal("0.0001"):
                    # 全部平仓
                    await self.database.close_position(position.id, realized_pnl)
                else:
                    # 部分平仓
                    await self.database.update_position(position.id, new_size, new_cost)
                
                # 更新余额（入账）
                await self.database.update_balance(self.account_id, result.actual_proceeds)
        else:
            # 内存模式
            key = f"{result.market_id}:{result.outcome}"
            current = self._positions.get(key)
            
            if current is not None:
                sell_ratio = result.filled_size / current.size
                cost_basis = current.avg_entry_price * result.filled_size
                realized_pnl = result.actual_proceeds - cost_basis
                
                current.size -= result.filled_size
                if current.size <= Decimal("0.0001"):
                    del self._positions[key]
        
        return position_id, realized_pnl
    
    async def _record_trade(self, result: TradeResult, position_id: Optional[int] = None) -> None:
        """记录交易到数据库"""
        if self.database and self.account_id:
            await self.database.save_trade(
                account_id=self.account_id,
                order_id=result.order_id,
                side=result.side,
                filled_price=result.filled_price,
                filled_size=result.filled_size,
                commission=result.commission,
                actual_cost=result.actual_cost if result.side == OrderSide.BUY else None,
                actual_proceeds=result.actual_proceeds if result.side == OrderSide.SELL else None,
                realized_pnl=result.realized_pnl,
                position_id=position_id,
            )
        
        logger.info(
            "Trade recorded",
            order_id=result.order_id,
            is_mock=result.is_mock,
            side=result.side.value,
            filled_price=float(result.filled_price),
            actual_cost=float(result.actual_cost),
            actual_proceeds=float(result.actual_proceeds),
            pnl=float(result.realized_pnl),
        )


class MockTradingExecutor(TradingExecutorBase):
    """
    模拟交易执行器。
    
    使用真实订单簿数据模拟成交，不实际发送订单。
    支持资金管理，会检查余额并更新。
    """
    
    def __init__(
        self,
        connector: "PolymarketConnector",
        database: Optional["TradingDatabase"] = None,
        account_id: Optional[int] = None,
        slippage_bps: int = 10,
        use_real_gas: bool = True,
    ):
        super().__init__(connector, database, account_id)
        self.slippage_bps = slippage_bps
        self.use_real_gas = use_real_gas
        self._gas_fetcher = None
    
    @property
    def mode(self) -> TradingMode:
        return TradingMode.MOCK
    
    async def execute_trade(self, order: Order) -> TradeResult:
        """
        模拟执行交易。
        
        基于真实订单簿数据：
        1. 获取当前订单簿
        2. 模拟成交价格（含滑点）
        3. 计算实际成本/收入（手续费后）
        4. 检查余额（买入时）
        5. 更新持仓和余额
        """
        logger.info(
            "Mock executing trade",
            order_id=order.id,
            side=order.side.value,
            price=float(order.price),
            size=float(order.size),
        )
        
        try:
            # 获取订单簿
            orderbook = await self.connector.get_order_book(order.outcome)
            
            if orderbook is None:
                return TradeResult(
                    order_id=order.id,
                    is_mock=True,
                    market_id=order.market_id,
                    outcome=order.outcome,
                    side=order.side,
                    requested_price=order.price,
                    requested_size=order.size,
                    filled_price=Decimal("0"),
                    filled_size=Decimal("0"),
                    success=False,
                    error_message="Failed to fetch orderbook",
                )
            
            # 模拟吃单：遍历订单簿计算加权平均成交价
            filled_size, avg_price, total_notional = simulate_orderbook_fill(
                orderbook=orderbook,
                side=order.side,
                requested_size=order.size,
            )
            
            # 如果流动性不足
            if filled_size < order.size:
                logger.warning(
                    "Insufficient liquidity",
                    requested=float(order.size),
                    available=float(filled_size),
                )
            
            if filled_size <= Decimal("0"):
                return TradeResult(
                    order_id=order.id,
                    is_mock=True,
                    market_id=order.market_id,
                    outcome=order.outcome,
                    side=order.side,
                    requested_price=order.price,
                    requested_size=order.size,
                    filled_price=Decimal("0"),
                    filled_size=Decimal("0"),
                    success=False,
                    error_message="No liquidity in orderbook",
                )
            
            filled_price = avg_price
            
            # 计算 gas 费用（使用真实 Polygon gas 价格）
            if self.use_real_gas:
                from omni_arb.utils.gas import get_gas_fetcher
                if self._gas_fetcher is None:
                    self._gas_fetcher = get_gas_fetcher()
                gas_fee = await self._gas_fetcher.get_transaction_fee()
            else:
                gas_fee = Decimal("0.05")  # 默认 $0.05
            
            # 计算实际金额
            if order.side == OrderSide.BUY:
                # 买入: 实际花费 = 吃单总金额 + gas
                actual_cost = total_notional + gas_fee
                actual_proceeds = Decimal("0")
                
                # 检查余额
                if not await self.check_balance(actual_cost):
                    balance = await self.get_balance()
                    return TradeResult(
                        order_id=order.id,
                        is_mock=True,
                        market_id=order.market_id,
                        outcome=order.outcome,
                        side=order.side,
                        requested_price=order.price,
                        requested_size=order.size,
                        filled_price=Decimal("0"),
                        filled_size=Decimal("0"),
                        success=False,
                        error_message=f"Insufficient funds: need {actual_cost}, have {balance}",
                    )
            else:
                # 卖出: 实际收入 = 吃单总金额 - gas
                actual_cost = Decimal("0")
                actual_proceeds = total_notional - gas_fee
            
            slippage = filled_price - order.price
            
            # 创建初始结果
            result = TradeResult(
                order_id=order.id,
                is_mock=True,
                market_id=order.market_id,
                outcome=order.outcome,
                side=order.side,
                requested_price=order.price,
                requested_size=order.size,
                filled_price=filled_price,
                filled_size=filled_size,
                commission=gas_fee,
                slippage=slippage,
                actual_cost=actual_cost,
                actual_proceeds=actual_proceeds,
                success=True,
            )
            
            # 更新持仓和余额
            if order.side == OrderSide.BUY:
                position_id = await self._update_position_buy(result)
            else:
                position_id, realized_pnl = await self._update_position_sell(result)
                result.realized_pnl = realized_pnl
            
            # 记录交易
            await self._record_trade(result, position_id)
            
            logger.info(
                "Mock trade completed",
                order_id=order.id,
                filled_price=float(filled_price),
                actual_cost=float(actual_cost),
                actual_proceeds=float(actual_proceeds),
                pnl=float(result.realized_pnl),
            )
            
            return result
            
        except Exception as e:
            logger.error("Mock trade failed", error=str(e))
            return TradeResult(
                order_id=order.id,
                is_mock=True,
                market_id=order.market_id,
                outcome=order.outcome,
                side=order.side,
                requested_price=order.price,
                requested_size=order.size,
                filled_price=Decimal("0"),
                filled_size=Decimal("0"),
                success=False,
                error_message=str(e),
            )


class RealTradingExecutor(TradingExecutorBase):
    """
    实盘交易执行器。
    
    调用 Polymarket API 执行真实交易。
    """
    
    @property
    def mode(self) -> TradingMode:
        return TradingMode.REAL
    
    async def execute_trade(self, order: Order) -> TradeResult:
        """
        执行真实交易。
        """
        logger.info(
            "Real executing trade",
            order_id=order.id,
            side=order.side.value,
            price=float(order.price),
            size=float(order.size),
        )
        
        try:
            result_order = await self.connector.place_order(order)
            
            if result_order.status == OrderStatus.FAILED:
                return TradeResult(
                    order_id=order.id,
                    is_mock=False,
                    market_id=order.market_id,
                    outcome=order.outcome,
                    side=order.side,
                    requested_price=order.price,
                    requested_size=order.size,
                    filled_price=Decimal("0"),
                    filled_size=Decimal("0"),
                    success=False,
                    error_message=result_order.error_message or "Order failed",
                )
            
            filled_price = result_order.price
            filled_size = result_order.filled_size or result_order.size
            
            # 计算实际金额
            if order.side == OrderSide.BUY:
                actual_cost = filled_price * filled_size
                actual_proceeds = Decimal("0")
            else:
                actual_cost = Decimal("0")
                actual_proceeds = filled_price * filled_size
            
            result = TradeResult(
                order_id=result_order.tx_hash or order.id,
                is_mock=False,
                market_id=order.market_id,
                outcome=order.outcome,
                side=order.side,
                requested_price=order.price,
                requested_size=order.size,
                filled_price=filled_price,
                filled_size=filled_size,
                slippage=filled_price - order.price,
                actual_cost=actual_cost,
                actual_proceeds=actual_proceeds,
                success=True,
            )
            
            # 更新持仓
            if order.side == OrderSide.BUY:
                position_id = await self._update_position_buy(result)
            else:
                position_id, realized_pnl = await self._update_position_sell(result)
                result.realized_pnl = realized_pnl
            
            await self._record_trade(result, position_id)
            
            logger.info(
                "Real trade completed",
                order_id=result.order_id,
                filled_price=float(filled_price),
                pnl=float(result.realized_pnl),
            )
            
            return result
            
        except Exception as e:
            logger.error("Real trade failed", error=str(e))
            return TradeResult(
                order_id=order.id,
                is_mock=False,
                market_id=order.market_id,
                outcome=order.outcome,
                side=order.side,
                requested_price=order.price,
                requested_size=order.size,
                filled_price=Decimal("0"),
                filled_size=Decimal("0"),
                success=False,
                error_message=str(e),
            )


class TradingExecutorFactory:
    """
    交易执行器工厂。
    
    根据配置创建对应的执行器实例。
    """
    
    @staticmethod
    def create(
        mode: TradingMode,
        connector: "PolymarketConnector",
        database: Optional["TradingDatabase"] = None,
        account_id: Optional[int] = None,
        slippage_bps: int = 10,
        use_real_gas: bool = False,
    ) -> TradingExecutorBase:
        """
        创建交易执行器。
        
        Args:
            mode: 交易模式
            connector: Polymarket 连接器
            database: SQLite 数据库（可选）
            account_id: 账户 ID（使用数据库时必填）
            slippage_bps: 模拟滑点（仅 Mock 模式）
            use_real_gas: 使用真实 Polygon gas 价格（仅 Mock 模式）
            
        Returns:
            TradingExecutorBase: 对应模式的执行器
        """
        if mode == TradingMode.MOCK:
            logger.info("Creating MockTradingExecutor", 
                       slippage_bps=slippage_bps,
                       use_real_gas=use_real_gas,
                       account_id=account_id)
            return MockTradingExecutor(
                connector=connector,
                database=database,
                account_id=account_id,
                slippage_bps=slippage_bps,
                use_real_gas=use_real_gas,
            )
        else:
            logger.info("Creating RealTradingExecutor", account_id=account_id)
            return RealTradingExecutor(
                connector=connector,
                database=database,
                account_id=account_id,
            )
