#!/usr/bin/env python3
"""
Interactive Arbitrage Scanner.

交互式套利扫描器，直接扫描高交易量市场的订单簿。

Usage:
    python scripts/explore_arbitrage.py

Commands:
    scan [top_n] [size]       - 扫描 top_n 市场 (默认 top_n=200, size=100)
    list [all|arb|profit]     - 列出扫描结果
    detail <id>               - 查看机会详情（含订单簿）
    save                      - 保存当前快照到数据库
    history                   - 查看历史快照
    load <snapshot_id>        - 加载历史快照
    help                      - 帮助
    quit                      - 退出
"""

import asyncio
import json
import sys
from decimal import Decimal
from pathlib import Path

# 添加项目路径
sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

from omni_arb.utils.config import load_config
from omni_arb.connectors.polymarket import PolymarketConnector
from omni_arb.storage.sqlite_store import TradingDatabase
from omni_arb.arbitrage.scanner import ArbitrageScanner, ArbitrageOpportunity, ScanResult


def print_header(text: str):
    print(f"\n{'=' * 60}")
    print(f"  {text}")
    print('=' * 60)


def print_summary(result: ScanResult):
    """打印扫描汇总"""
    print(f"\n📊 扫描汇总:")
    print(f"   总市场数:       {result.total_markets}")
    print(f"   Yes/No 市场:    {result.two_token_markets}")
    print(f"   扫描了订单簿:   {result.scanned_orderbooks} (top {result.top_n})")
    print(f"   记录数据:       {len(result.candidates)}")
    print(f"   ask_sum < 1:    {result.arb_signal_count} 🎯")
    print(f"   真实利润 > 0:   {result.profitable_count}")
    print(f"   模拟买入:       {result.scan_size} 单位")


def print_opportunity_row(opp: ArbitrageOpportunity, index: int):
    """打印一行"""
    if opp.has_arb_signal:
        icon = "🎯"
    elif opp.ask_sum and opp.ask_sum < Decimal("1.01"):
        icon = "🟡"
    else:
        icon = "⚪"
    
    ask_str = f"ask_sum={float(opp.ask_sum):.4f}" if opp.ask_sum else "no asks"
    vol_str = f"vol24h=${float(opp.volume_24h):,.0f}"
    
    profit_str = ""
    if opp.real_profit_pct is not None:
        profit_str = f"  真实利润={float(opp.real_profit_pct):.2f}%"
    elif opp.theoretical_profit_pct is not None:
        profit_str = f"  理论利润={float(opp.theoretical_profit_pct):.2f}%"
    
    liq_str = ""
    if opp.liquidity_yes is not None:
        liq_str = f"  流动性Y=${float(opp.liquidity_yes):,.0f} N=${float(opp.liquidity_no):,.0f}"
    
    print(f"  {icon} [{index:3d}] {opp.question[:45]}...")
    print(f"         {ask_str}  |  {vol_str}{profit_str}{liq_str}")


def print_opportunity_detail(opp: ArbitrageOpportunity):
    """打印详情"""
    print(f"\n{'─' * 60}")
    print(f"📋 {opp.question}")
    print(f"{'─' * 60}")
    print(f"Market ID: {opp.market_id}")
    print(f"时间: {opp.timestamp}")
    print(f"24h 交易量: ${float(opp.volume_24h):,.2f}")
    
    print(f"\n📈 Market API (参考):")
    print(f"  Yes Price: {opp.yes_price}")
    print(f"  No Price:  {opp.no_price}")
    
    if opp.analyzed:
        print(f"\n📊 订单簿分析:")
        print(f"  Yes Best Ask: {opp.yes_ask}")
        print(f"  No Best Ask:  {opp.no_ask}")
        
        if opp.ask_sum:
            signal = "🎯 有套利!" if opp.has_arb_signal else "❌ 无套利"
            print(f"  Ask Sum:      {float(opp.ask_sum):.6f}  ({signal})")
            if opp.theoretical_profit_pct:
                print(f"  理论利润:     {float(opp.theoretical_profit_pct):.4f}%")
        
        if opp.real_profit_pct is not None:
            print(f"\n💰 真实利润 (模拟 {opp.sim_size} 单位):")
            print(f"  Yes 加权均价: {opp.real_yes_avg_cost}")
            print(f"  No 加权均价:  {opp.real_no_avg_cost}")
            print(f"  可成交数量:   {opp.filled_size}")
            print(f"  Gas 费用:     ${float(opp.gas_cost):.4f}")
            icon = "✅" if opp.is_profitable else "❌"
            print(f"  真实利润:     {float(opp.real_profit_pct):.4f}% ({icon})")
            if opp.real_profit_abs is not None:
                print(f"  绝对利润:     ${float(opp.real_profit_abs):.6f}")
        
        print(f"\n📦 流动性:")
        print(f"  Yes Asks: ${float(opp.liquidity_yes):,.2f}" if opp.liquidity_yes else "  Yes: N/A")
        print(f"  No Asks:  ${float(opp.liquidity_no):,.2f}" if opp.liquidity_no else "  No: N/A")
        
        # 订单簿快照
        if opp.orderbook_yes_json:
            print(f"\n📖 Yes 订单簿 (前5档 asks):")
            ob = json.loads(opp.orderbook_yes_json)
            for ask in ob.get("asks", [])[:5]:
                print(f"    {ask['price']} × {ask['size']}")
        
        if opp.orderbook_no_json:
            print(f"\n📖 No 订单簿 (前5档 asks):")
            ob = json.loads(opp.orderbook_no_json)
            for ask in ob.get("asks", [])[:5]:
                print(f"    {ask['price']} × {ask['size']}")
    else:
        print(f"\n⚠️  分析未完成")


class InteractiveScanner:
    """交互式扫描器"""
    
    def __init__(self):
        self.config = None
        self.connector = None
        self.database = None
        self.scanner = None
        self.last_result: ScanResult = None
    
    async def initialize(self):
        print_header("初始化")
        
        self.config = load_config()
        print(f"  数据库: {self.config.trading.db_path}")
        
        self.database = TradingDatabase(self.config.trading.db_path)
        await self.database.initialize()
        print("  ✅ 数据库已连接")
        
        self.connector = PolymarketConnector(self.config.platforms.polymarket)
        await self.connector.initialize()
        print("  ✅ Polymarket 已连接")
        
        self.scanner = ArbitrageScanner(
            connector=self.connector,
            database=self.database,
        )
        print("  ✅ 扫描器已就绪")
    
    async def cleanup(self):
        if self.connector:
            await self.connector.close()
        if self.database:
            await self.database.close()
    
    async def cmd_scan(self, args: list):
        """扫描高流量市场"""
        top_n = int(args[0]) if args else 200
        size = Decimal(args[1]) if len(args) > 1 else Decimal("100")
        
        print(f"\n🔍 扫描 top {top_n} 高流量市场 (模拟 size={size})...")
        print(f"   Step 1: 获取所有市场...")
        print(f"   Step 2: 按 24h 交易量排序, 取前 {top_n}...")
        print(f"   Step 3: 逐个获取订单簿, 检查 ask_sum...")
        
        self.last_result = await self.scanner.full_scan(
            size=size,
            top_n=top_n,
        )
        
        print_summary(self.last_result)
        
        # 显示 top 10
        if self.last_result.candidates:
            print(f"\n前 10 个 (按 ask_sum 升序):")
            for i, opp in enumerate(self.last_result.candidates[:10]):
                print_opportunity_row(opp, i)
            
            if len(self.last_result.candidates) > 10:
                print(f"\n   ... 还有 {len(self.last_result.candidates) - 10} 个, 使用 'list' 查看")
    
    async def cmd_list(self, args: list):
        """列出结果"""
        if not self.last_result or not self.last_result.candidates:
            print("\n❌ 没有扫描结果, 请先执行 'scan'")
            return
        
        filter_type = args[0].lower() if args else "all"
        
        candidates = self.last_result.candidates
        if filter_type == "arb":
            candidates = [c for c in candidates if c.has_arb_signal]
            print(f"\n只显示 ask_sum < 1 的 ({len(candidates)} 个) 🎯:")
        elif filter_type == "profit":
            candidates = [c for c in candidates if c.is_profitable]
            print(f"\n只显示有真实利润的 ({len(candidates)} 个):")
        else:
            print(f"\n所有记录 ({len(candidates)} 个):")
        
        for idx, opp in enumerate(candidates):
            orig_idx = self.last_result.candidates.index(opp)
            print_opportunity_row(opp, orig_idx)
    
    async def cmd_detail(self, args: list):
        """查看详情"""
        if not self.last_result or not self.last_result.candidates:
            print("\n❌ 没有扫描结果")
            return
        
        if not args:
            print("\n❌ 请指定 ID, 例如: detail 0")
            return
        
        try:
            idx = int(args[0])
            if idx < 0 or idx >= len(self.last_result.candidates):
                print(f"\n❌ ID 超出范围 (0-{len(self.last_result.candidates)-1})")
                return
            
            print_opportunity_detail(self.last_result.candidates[idx])
        except ValueError:
            print("\n❌ 无效的 ID")
    
    async def cmd_save(self, args: list):
        """保存快照"""
        if not self.last_result or not self.last_result.candidates:
            print("\n❌ 没有扫描结果可保存")
            return
        
        snapshot_id = await self.scanner.save_snapshot(self.last_result)
        print(f"\n✅ 快照已保存, ID: {snapshot_id}, 包含 {len(self.last_result.candidates)} 条记录")
    
    async def cmd_history(self, args: list):
        """查看历史"""
        snapshots = await self.database.get_arbitrage_snapshots(limit=10)
        
        if not snapshots:
            print("\n❌ 没有历史快照")
            return
        
        print(f"\n📜 历史快照 ({len(snapshots)} 个):")
        for s in snapshots:
            print(f"  [{s['id']}] {s['timestamp']}  |  "
                  f"扫描 {s['market_count']} 市场, "
                  f"记录 {s['opportunity_count']} 条")
    
    async def cmd_load(self, args: list):
        """加载历史"""
        if not args:
            print("\n❌ 请指定快照 ID, 例如: load 1")
            return
        
        try:
            snapshot_id = int(args[0])
            opps = await self.database.get_arbitrage_opportunities(snapshot_id)
            
            if not opps:
                print(f"\n❌ 快照 {snapshot_id} 没有数据")
                return
            
            print(f"\n📦 加载快照 {snapshot_id} ({len(opps)} 条):")
            for i, opp in enumerate(opps):
                ask_sum = ""
                if opp.get('yes_ask') and opp.get('no_ask'):
                    s = opp['yes_ask'] + opp['no_ask']
                    ask_sum = f"ask_sum={s:.4f}"
                profit = ""
                if opp.get('real_profit_pct') is not None:
                    profit = f"  利润={opp['real_profit_pct']*100:.2f}%"
                
                print(f"  [{i}] {opp['question'][:45]}...")
                print(f"       {ask_sum}{profit}")
        except ValueError:
            print("\n❌ 无效的快照 ID")
    
    def cmd_help(self, args=None):
        print("""
命令列表:
  scan [top_n] [size]      - 扫描 top_n 高流量市场 (默认 200, size=100)
  list [all|arb|profit]    - 列出结果 (arb=ask_sum<1, profit=真实利润>0)
  detail <id>              - 查看详情 (含订单簿)
  save                     - 保存快照
  history                  - 查看历史
  load <snapshot_id>       - 加载历史  
  help                     - 帮助
  quit / exit              - 退出

示例:
  > scan                  # 扫描 top 200 高流量市场
  > scan 50               # 只扫描 top 50
  > scan 100 200          # top 100, 模拟买 200 单位
  > list arb              # 只看有套利信号的
  > detail 0              # 查看第 0 条详情
  > save                  # 保存到数据库
        """)
    
    async def run(self):
        await self.initialize()
        
        print("\n💡 输入 'help' 查看命令, 'scan' 开始扫描, 'quit' 退出")
        
        while True:
            try:
                user_input = input("\narb> ").strip()
                if not user_input:
                    continue
                
                parts = user_input.split()
                cmd = parts[0].lower()
                args = parts[1:]
                
                if cmd in ("quit", "exit", "q"):
                    break
                elif cmd == "scan":
                    await self.cmd_scan(args)
                elif cmd == "list":
                    await self.cmd_list(args)
                elif cmd == "detail":
                    await self.cmd_detail(args)
                elif cmd == "save":
                    await self.cmd_save(args)
                elif cmd == "history":
                    await self.cmd_history(args)
                elif cmd == "load":
                    await self.cmd_load(args)
                elif cmd == "help":
                    self.cmd_help(args)
                else:
                    print(f"❌ 未知命令: {cmd}, 输入 'help' 查看帮助")
            
            except KeyboardInterrupt:
                break
            except Exception as e:
                print(f"\n❌ 错误: {e}")
                import traceback
                traceback.print_exc()
        
        print("\n👋 再见!")
        await self.cleanup()


async def main():
    scanner = InteractiveScanner()
    await scanner.run()


if __name__ == "__main__":
    asyncio.run(main())
