#!/usr/bin/env python3
"""
交互式交易测试脚本 (带资金管理)

用于探索和调试 Mock/Real 交易逻辑。
支持 SQLite 数据库持久化和资金管理。

Usage:
    # Mock 模式（默认，安全）
    python scripts/explore_trading.py
    
    # 指定账户名和初始资金
    python scripts/explore_trading.py --account "策略A" --balance 500
    
    # 查看账户汇总
    python scripts/explore_trading.py --summary
"""

import asyncio
import argparse
from decimal import Decimal
from typing import Optional

from omni_arb.connectors.polymarket import PolymarketConnector
from omni_arb.execution.trading import (
    TradingMode,
    TradingExecutorFactory,
    TradeResult,
)
from omni_arb.models import Order, OrderSide, OrderStatus, Platform
from omni_arb.storage.sqlite_store import TradingDatabase
from omni_arb.utils.config import load_config


# ============================================================
# 配置
# ============================================================

TEST_ORDER_PRICE = Decimal("0.01")
TEST_ORDER_SIZE = Decimal("5")


# ============================================================
# 辅助函数
# ============================================================

def print_section(title: str):
    print("\n" + "=" * 60)
    print(f"  {title}")
    print("=" * 60)


def print_result(result: TradeResult):
    status = "✅ 成功" if result.success else "❌ 失败"
    mode = "🎭 Mock" if result.is_mock else "💰 Real"
    
    print(f"\n{mode} 交易结果: {status}")
    print(f"  订单ID: {result.order_id}")
    print(f"  方向: {result.side.value}")
    print(f"  请求: {result.requested_size} @ {result.requested_price}")
    print(f"  成交: {result.filled_size} @ {result.filled_price}")
    print(f"  手续费: {result.commission}")
    
    if result.side == OrderSide.BUY:
        print(f"  实际花费: {result.actual_cost}")
    else:
        print(f"  实际收入: {result.actual_proceeds}")
        print(f"  已实现盈亏: {result.realized_pnl}")
    
    if not result.success:
        print(f"  ❌ 错误: {result.error_message}")


# ============================================================
# 主测试流程
# ============================================================

async def run_trading_test(
    mode: TradingMode = TradingMode.MOCK,
    account_name: str = "default",
    initial_balance: float = 1000.0,
    market_slug: Optional[str] = None,
):
    """运行交易测试"""
    
    print_section("1. 加载配置")
    config = load_config()
    print(f"  交易模式: {mode.value}")
    print(f"  数据库: {config.trading.db_path}")
    
    # ========== 断点位置 1 ==========
    # breakpoint()
    
    print_section("2. 初始化数据库")
    db = TradingDatabase(config.trading.db_path)
    await db.initialize()
    
    account_id = await db.get_or_create_account(
        account_name, 
        Decimal(str(initial_balance))
    )
    account = await db.get_account(account_id)
    
    print(f"  账户ID: {account_id}")
    print(f"  账户名: {account.name}")
    print(f"  初始资金: {account.initial_balance}")
    print(f"  可用余额: {account.available_balance}")
    
    # ========== 断点位置 2 ==========
    # breakpoint()
    
    print_section("3. 初始化 Polymarket")
    connector = PolymarketConnector(config.platforms.polymarket)
    await connector.initialize()
    
    print_section("4. 创建执行器")
    executor = TradingExecutorFactory.create(
        mode=mode,
        connector=connector,
        database=db,
        account_id=account_id,
        slippage_bps=config.trading.mock_slippage_bps,
    )
    print(f"  执行器: {type(executor).__name__}")
    
    # ========== 断点位置 3 ==========
    # breakpoint()
    
    print_section("5. 获取市场")
    
    if market_slug:
        market = await connector.get_market(market_slug)
    else:
        markets = await connector.get_markets(limit=5)
        market = markets[0] if markets else None
    
    if not market:
        print("  ❌ 没有可用市场")
        await cleanup(connector, db)
        return
    
    print(f"  市场: {market.question[:50]}...")
    selected_outcome = market.outcomes[0]
    token_id = selected_outcome.id
    
    print_section("6. 获取订单簿")
    orderbook = await connector.get_order_book(token_id)
    
    if orderbook:
        print(f"  Best Bid: {orderbook.best_bid}")
        print(f"  Best Ask: {orderbook.best_ask}")
    
    # ========== 断点位置 4 ==========
    # breakpoint()
    
    print_section("7. 执行买入")
    
    balance_before = await executor.get_balance()
    print(f"  买入前余额: {balance_before}")
    
    buy_order = Order(
        id="explore_buy_1",
        platform=Platform.POLYMARKET,
        market_id=market.market_id,
        outcome=token_id,
        side=OrderSide.BUY,
        price=TEST_ORDER_PRICE,
        size=Decimal("1000"),
        status=OrderStatus.PENDING,
    )
    
    buy_result = await executor.execute_trade(buy_order)
    print_result(buy_result)
    
    balance_after_buy = await executor.get_balance()
    print(f"  买入后余额: {balance_after_buy}")
    print(f"  余额变化: {balance_after_buy - balance_before}")
    
    # ========== 断点位置 5 ==========
    # breakpoint()
    
    print_section("8. 查看持仓")
    positions = await executor.get_positions()
    
    if positions:
        for i, pos in enumerate(positions, 1):
            print(f"  [{i}] {pos.outcome[:30]}...")
            print(f"      数量: {pos.size}")
            print(f"      平均成本: {pos.avg_entry_price}")
    else:
        print("  无持仓")
    
    # ========== 断点位置 6 ==========
    # breakpoint()
    
    if buy_result.success:
        print_section("9. 执行卖出")
        
        sell_order = Order(
            id="explore_sell_1",
            platform=Platform.POLYMARKET,
            market_id=market.market_id,
            outcome=token_id,
            side=OrderSide.SELL,
            price=Decimal("0.99"),
            size=buy_result.filled_size,
            status=OrderStatus.PENDING,
        )
        
        sell_result = await executor.execute_trade(sell_order)
        print_result(sell_result)
        
        balance_after_sell = await executor.get_balance()
        print(f"  卖出后余额: {balance_after_sell}")
        print(f"  总盈亏: {balance_after_sell - balance_before}")
        
        # ========== 断点位置 7 ==========
        # breakpoint()
    
    print_section("10. 账户汇总")
    summary = await db.get_account_summary(account_id)
    
    print(f"  初始资金: {summary['initial_balance']}")
    print(f"  可用余额: {summary['available_balance']}")
    print(f"  持仓成本: {summary['total_cost_in_positions']}")
    print(f"  总权益: {summary['total_equity']}")
    print(f"  累计盈亏: {summary['total_realized_pnl']}")
    print(f"  交易次数: {summary['trade_count']}")
    
    await cleanup(connector, db)
    
    print("\n" + "=" * 60)
    print("  ✅ 测试完成！")
    print("=" * 60)


async def show_summary(account_name: str = "default"):
    """显示账户汇总"""
    config = load_config()
    db = TradingDatabase(config.trading.db_path)
    await db.initialize()
    
    account_id = await db.get_or_create_account(account_name, Decimal("0"))
    summary = await db.get_account_summary(account_id)
    
    print_section(f"账户汇总: {account_name}")
    print(f"  初始资金: {summary['initial_balance']}")
    print(f"  可用余额: {summary['available_balance']}")
    print(f"  持仓成本: {summary['total_cost_in_positions']}")
    print(f"  总权益: {summary['total_equity']}")
    print(f"  累计盈亏: {summary['total_realized_pnl']}")
    print(f"  交易次数: {summary['trade_count']}")
    
    # 显示持仓
    positions = await db.get_positions(account_id)
    if positions:
        print("\n  持仓列表:")
        for pos in positions:
            print(f"    - {pos.outcome[:40]}...")
            print(f"      数量: {pos.size}, 成本: {pos.total_cost}")
    
    # 显示最近交易
    trades = await db.get_trades(account_id, limit=5)
    if trades:
        print("\n  最近交易:")
        for trade in trades:
            print(f"    - {trade.side} {trade.filled_size} @ {trade.filled_price}")
    
    await db.close()


async def cleanup(connector, db):
    await connector.close()
    await db.close()


# ============================================================
# 入口
# ============================================================

def main():
    parser = argparse.ArgumentParser(description="交互式交易测试脚本")
    
    parser.add_argument("--mode", "-m", choices=["mock", "real"], default="mock")
    parser.add_argument("--account", "-a", default="default", help="账户名称")
    parser.add_argument("--balance", "-b", type=float, default=1000.0, help="初始资金")
    parser.add_argument("--slug", "-s", type=str, default=None, help="市场 slug")
    parser.add_argument("--summary", action="store_true", help="只显示账户汇总")
    
    args = parser.parse_args()
    
    if args.summary:
        asyncio.run(show_summary(args.account))
    else:
        mode = TradingMode(args.mode)
        asyncio.run(run_trading_test(
            mode=mode,
            account_name=args.account,
            initial_balance=args.balance,
            market_slug=args.slug,
        ))


if __name__ == "__main__":
    main()
