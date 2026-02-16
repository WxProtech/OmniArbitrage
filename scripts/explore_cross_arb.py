#!/usr/bin/env python3
"""
交互式跨交易所套利探索工具

连接 Polymarket 和 Opinion，手动添加事件映射，实时比较价差。

Usage:
    python scripts/explore_cross_arb.py

Commands:
    search <keyword>                 - 搜索两所市场
    map add <poly_id> <op_id> [name] - 添加事件映射
    map list                         - 查看所有映射
    map remove <id>                  - 删除映射
    compare <id|all>                 - 比较价差
    watch <id|all> [interval]        - 持续监控价差
    detail <id>                      - 查看详细订单簿对比
    help                             - 查看帮助
    quit                             - 退出
"""

import asyncio
import sys
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Optional

# Add src to path
sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

from omni_arb.utils.config import load_config
from omni_arb.connectors.polymarket import PolymarketConnector
from omni_arb.connectors.opinion import OpinionConnector
from omni_arb.core.market_mapper import ManualMarketMapper
from omni_arb.core.cross_exchange_analyzer import (
    CrossExchangeAnalyzer,
    SpreadSnapshot,
    OutcomeSpread,
)


# ============================================================
# Display Helpers
# ============================================================

def print_header(text: str):
    print(f"\n{'='*60}")
    print(f"  {text}")
    print(f"{'='*60}")


def print_spread_snapshot(snap: SpreadSnapshot, index: int = 0):
    """Print a spread snapshot in a formatted table."""
    prefix = f"[{index}] " if index > 0 else ""
    
    if snap.errors:
        print(f"  {prefix}⚠️  {snap.mapping.event_name}: {', '.join(snap.errors)}")
        return
    
    if not snap.outcome_spreads:
        print(f"  {prefix}⚠️  {snap.mapping.event_name}: 无订单簿数据")
        return
    
    # Header
    has_arb = "🟢" if snap.has_opportunity else "⚪"
    print(f"\n  {prefix}{has_arb} {snap.mapping.event_name}  (id: {snap.mapping.mapping_id})")
    
    if snap.poly_question:
        print(f"     Poly: {snap.poly_question[:60]}")
    if snap.op_question:
        print(f"     Op:   {snap.op_question[:60]}")
    
    # Table header
    print(f"     {'Outcome':<8} {'Poly Ask':>10} {'Poly Bid':>10} │ {'Op Ask':>10} {'Op Bid':>10} │ {'Spread':>10} {'Dir':>20}")
    print(f"     {'─'*8} {'─'*10} {'─'*10} │ {'─'*10} {'─'*10} │ {'─'*10} {'─'*20}")
    
    for s in snap.outcome_spreads:
        pa = f"{s.poly_best_ask:.4f}" if s.poly_best_ask else "   N/A"
        pb = f"{s.poly_best_bid:.4f}" if s.poly_best_bid else "   N/A"
        oa = f"{s.op_best_ask:.4f}" if s.op_best_ask else "   N/A"
        ob = f"{s.op_best_bid:.4f}" if s.op_best_bid else "   N/A"
        
        bps = f"{s.best_spread_bps:+.0f} bps"
        direction = s.best_direction.replace("_", " ") if s.has_opportunity else "—"
        
        if s.has_opportunity:
            bps = f"🔥 {bps}"
        
        print(f"     {s.outcome_name:<8} {pa:>10} {pb:>10} │ {oa:>10} {ob:>10} │ {bps:>10} {direction:>20}")


def print_detail(snap: SpreadSnapshot):
    """Print detailed order book comparison."""
    print_header(f"详情: {snap.mapping.event_name}")
    
    if snap.errors:
        print(f"  ⚠️ Errors: {', '.join(snap.errors)}")
        return
    
    print(f"  Mapping ID:  {snap.mapping.mapping_id}")
    print(f"  Poly Market: {snap.poly_question}")
    print(f"  Poly ID:     {snap.mapping.polymarket_condition_id}")
    print(f"  Op Market:   {snap.op_question}")
    print(f"  Op ID:       {snap.mapping.opinion_market_id}")
    print(f"  Timestamp:   {snap.timestamp.strftime('%H:%M:%S UTC')}")
    
    for s in snap.outcome_spreads:
        print(f"\n  ── {s.outcome_name} ──")
        print(f"  {'':>12} {'Polymarket':>14} │ {'Opinion':>14}")
        print(f"  {'Best Ask':>12} {_fmt_price(s.poly_best_ask):>14} │ {_fmt_price(s.op_best_ask):>14}")
        print(f"  {'Ask Size':>12} {_fmt_size(s.poly_ask_size):>14} │ {_fmt_size(s.op_ask_size):>14}")
        print(f"  {'Mid':>12} {_fmt_price(s.poly_mid):>14} │ {_fmt_price(s.op_mid):>14}")
        print(f"  {'Best Bid':>12} {_fmt_price(s.poly_best_bid):>14} │ {_fmt_price(s.op_best_bid):>14}")
        print(f"  {'Bid Size':>12} {_fmt_size(s.poly_bid_size):>14} │ {_fmt_size(s.op_bid_size):>14}")
        
        print(f"\n  📊 价差分析:")
        if s.buy_poly_sell_op_spread is not None:
            bps = s.buy_poly_sell_op_spread * 10000
            emoji = "✅" if s.buy_poly_sell_op_spread > 0 else "❌"
            print(f"     {emoji} 买Poly卖Op: {s.buy_poly_sell_op_spread:+.4f} ({bps:+.0f} bps)")
        if s.buy_op_sell_poly_spread is not None:
            bps = s.buy_op_sell_poly_spread * 10000
            emoji = "✅" if s.buy_op_sell_poly_spread > 0 else "❌"
            print(f"     {emoji} 买Op卖Poly: {s.buy_op_sell_poly_spread:+.4f} ({bps:+.0f} bps)")
        
        if s.has_opportunity:
            print(f"     🔥 最佳方向: {s.best_direction}")
        else:
            print(f"     ⚪ 当前无套利机会")


def _fmt_price(p: Optional[Decimal]) -> str:
    return f"{p:.4f}" if p is not None else "N/A"


def _fmt_size(s: Decimal) -> str:
    return f"{s:.2f}" if s else "N/A"


# ============================================================
# Interactive Explorer
# ============================================================

class InteractiveCrossArb:
    """交互式跨所套利探索器"""
    
    def __init__(self):
        self.config = None
        self.poly_connector: Optional[PolymarketConnector] = None
        self.op_connector: Optional[OpinionConnector] = None
        self.mapper: Optional[ManualMarketMapper] = None
        self.analyzer: Optional[CrossExchangeAnalyzer] = None
        self._last_snapshots: list = []
    
    async def initialize(self):
        """Initialize connectors and load mappings."""
        self.config = load_config()
        
        # Initialize Polymarket
        print("🔌 Initializing Polymarket connector...")
        self.poly_connector = PolymarketConnector(self.config.platforms.polymarket)
        await self.poly_connector.initialize()
        print("   ✅ Polymarket ready")
        
        # Initialize Opinion
        print("🔌 Initializing Opinion connector...")
        self.op_connector = OpinionConnector(self.config.platforms.opinion)
        await self.op_connector.initialize()
        print("   ✅ Opinion ready")
        
        # Initialize mapper and load existing mappings
        self.mapper = ManualMarketMapper()
        count = self.mapper.load()
        print(f"📋 Loaded {count} event mappings from {self.mapper.file_path}")
        
        # Initialize analyzer
        self.analyzer = CrossExchangeAnalyzer(self.poly_connector, self.op_connector)
        
        print("\n✅ All systems ready! Type 'help' for commands.\n")
    
    async def cleanup(self):
        if self.poly_connector:
            await self.poly_connector.close()
        if self.op_connector:
            await self.op_connector.close()
    
    # ========== Commands ==========
    
    async def cmd_search(self, args: list):
        """搜索两所市场（按关键词）"""
        if not args:
            print("Usage: search <keyword>")
            return
        
        keyword = " ".join(args).lower()
        print(f"\n🔍 搜索 \"{keyword}\"...\n")
        
        # Search Polymarket
        print("── Polymarket ──")
        try:
            poly_markets = await self.poly_connector.get_markets(active_only=True, limit=100)
            poly_matches = [m for m in poly_markets if keyword in m.question.lower()]
            if poly_matches:
                for i, m in enumerate(poly_matches[:10]):
                    cid = m.market_id[:16] + "..." if len(m.market_id) > 16 else m.market_id
                    print(f"  [{i}] {m.question[:60]}")
                    print(f"      ID: {cid}  Vol24h: ${m.volume_24h:,.0f}")
            else:
                print("  (无匹配结果)")
        except Exception as e:
            print(f"  ⚠️ Polymarket 搜索失败: {e}")
        
        # Search Opinion
        print("\n── Opinion ──")
        try:
            # Opinion API doesn't have keyword search, so we fetch pages and filter
            op_matches = []
            for page in range(1, 6):  # Search first 5 pages
                markets = await self.op_connector.get_markets(
                    active_only=True, limit=20, page=page, sort_by=5
                )
                for m in markets:
                    if keyword in m.question.lower():
                        op_matches.append(m)
                if not markets:
                    break
            
            if op_matches:
                for i, m in enumerate(op_matches[:10]):
                    print(f"  [{i}] {m.question[:60]}")
                    print(f"      ID: {m.market_id}  Vol24h: ${m.volume_24h:,.0f}")
            else:
                print("  (无匹配结果, 尝试搜索了前 5 页)")
        except Exception as e:
            print(f"  ⚠️ Opinion 搜索失败: {e}")
    
    async def cmd_map_add(self, args: list):
        """添加事件映射"""
        if len(args) < 2:
            print("Usage: map add <polymarket_id> <opinion_id> [event_name]")
            print("  polymarket_id: condition_id 或 slug")
            print("  opinion_id:    数字市场 ID")
            print("  event_name:    可选的自定义名称")
            return
        
        poly_id = args[0]
        op_id = args[1]
        event_name = " ".join(args[2:]) if len(args) > 2 else ""
        
        # Validate by fetching markets
        print(f"\n🔍 验证映射...")
        
        poly_market = await self.poly_connector.get_market(poly_id)
        if not poly_market:
            print(f"  ❌ Polymarket 未找到市场: {poly_id}")
            return
        print(f"  ✅ Poly: {poly_market.question[:60]}")
        print(f"     Outcomes: {[o.name for o in poly_market.outcomes]}")
        
        op_market = await self.op_connector.get_market(op_id)
        if not op_market:
            print(f"  ❌ Opinion 未找到市场: {op_id}")
            return
        print(f"  ✅ Op:   {op_market.question[:60]}")
        print(f"     Outcomes: {[o.name for o in op_market.outcomes]}")
        
        # Auto-match outcomes
        outcome_mapping = {}
        for po in poly_market.outcomes:
            for oo in op_market.outcomes:
                if po.name.lower() == oo.name.lower():
                    outcome_mapping[po.name] = oo.name
        
        if not outcome_mapping:
            # Fallback: if both have 2 outcomes, assume Yes/No mapping
            if len(poly_market.outcomes) == 2 and len(op_market.outcomes) == 2:
                outcome_mapping = {
                    poly_market.outcomes[0].name: op_market.outcomes[0].name,
                    poly_market.outcomes[1].name: op_market.outcomes[1].name,
                }
                print(f"  ⚠️ 自动映射 (基于位置): {outcome_mapping}")
            else:
                print("  ❌ 无法自动匹配 outcomes, 请调整名称后重试")
                return
        
        # Use event name from Polymarket if not provided
        if not event_name:
            event_name = poly_market.question[:50]
        
        # Determine slug
        poly_slug = ""
        if "-" in poly_id and not poly_id.startswith("0x"):
            poly_slug = poly_id
            poly_id = poly_market.market_id  # Use the actual condition_id
        
        mapping = self.mapper.add(
            event_name=event_name,
            polymarket_condition_id=poly_id,
            polymarket_slug=poly_slug,
            opinion_market_id=op_id,
            outcome_mapping=outcome_mapping,
        )
        
        print(f"\n  ✅ 映射已创建!")
        print(f"     ID: {mapping.mapping_id}")
        print(f"     Name: {mapping.event_name}")
        print(f"     Outcomes: {outcome_mapping}")
    
    async def cmd_map_list(self, args: list):
        """查看所有映射"""
        show_all = args and args[0] == "all"
        mappings = self.mapper.get_all(active_only=not show_all)
        
        if not mappings:
            print("\n  📋 暂无事件映射. 使用 'map add' 添加.")
            return
        
        print_header(f"事件映射列表 ({len(mappings)} 个)")
        for m in mappings:
            status = "✅" if m.active else "❌"
            poly_short = m.polymarket_condition_id[:12] + "..." if len(m.polymarket_condition_id) > 12 else m.polymarket_condition_id
            print(f"  {status} [{m.mapping_id}] {m.event_name}")
            print(f"     Poly: {poly_short}  Op: {m.opinion_market_id}  Outcomes: {m.outcome_mapping}")
    
    async def cmd_map_remove(self, args: list):
        """删除映射"""
        if not args:
            print("Usage: map remove <mapping_id>")
            return
        
        mapping_id = args[0]
        if self.mapper.remove(mapping_id):
            print(f"  ✅ 映射 {mapping_id} 已删除")
        else:
            print(f"  ❌ 未找到映射: {mapping_id}")
    
    async def cmd_compare(self, args: list):
        """比较价差"""
        if not args:
            print("Usage: compare <mapping_id|all>")
            return
        
        target = args[0]
        
        if target == "all":
            mappings = self.mapper.get_all(active_only=True)
            if not mappings:
                print("  📋 暂无活跃映射")
                return
        else:
            mapping = self.mapper.get(target)
            if not mapping:
                print(f"  ❌ 未找到映射: {target}")
                return
            mappings = [mapping]
        
        print(f"\n⏳ 正在获取 {len(mappings)} 个事件的价差数据...\n")
        
        snapshots = await self.analyzer.analyze_all(mappings)
        self._last_snapshots = snapshots
        
        print_header(f"跨所价差对比  ({datetime.now(timezone.utc).strftime('%H:%M:%S UTC')})")
        
        arb_count = 0
        for i, snap in enumerate(snapshots, 1):
            print_spread_snapshot(snap, index=i)
            if snap.has_opportunity:
                arb_count += 1
        
        print(f"\n  📊 汇总: {len(snapshots)} 个事件, {arb_count} 个有套利信号")
    
    async def cmd_watch(self, args: list):
        """持续监控价差"""
        target = args[0] if args else "all"
        interval = int(args[1]) if len(args) > 1 else 10
        
        if target == "all":
            mappings = self.mapper.get_all(active_only=True)
        else:
            mapping = self.mapper.get(target)
            if not mapping:
                print(f"  ❌ 未找到映射: {target}")
                return
            mappings = [mapping]
        
        if not mappings:
            print("  📋 暂无活跃映射")
            return
        
        print(f"👁 监控 {len(mappings)} 个事件, 间隔 {interval}s (Ctrl+C 停止)")
        
        try:
            while True:
                snapshots = await self.analyzer.analyze_all(mappings)
                self._last_snapshots = snapshots
                
                # Clear-ish display
                print(f"\n{'─'*60}")
                ts = datetime.now(timezone.utc).strftime('%H:%M:%S')
                
                arb_events = []
                for snap in snapshots:
                    if snap.has_opportunity:
                        arb_events.append(snap)
                
                if arb_events:
                    print(f"  🔔 [{ts}] 发现 {len(arb_events)} 个套利信号!")
                    for snap in arb_events:
                        best = snap.best_outcome
                        if best:
                            dir_str = best.best_direction.replace("_", " ")
                            print(f"     🔥 {snap.mapping.event_name}: {best.outcome_name} {best.best_spread_bps:+.0f} bps ({dir_str})")
                else:
                    print(f"  ⚪ [{ts}] 无套利信号 (扫描 {len(snapshots)} 个事件)")
                
                await asyncio.sleep(interval)
                
        except KeyboardInterrupt:
            print("\n  ⏹ 监控已停止")
    
    async def cmd_detail(self, args: list):
        """查看详细订单簿对比"""
        if not args:
            print("Usage: detail <mapping_id>")
            return
        
        mapping_id = args[0]
        mapping = self.mapper.get(mapping_id)
        if not mapping:
            print(f"  ❌ 未找到映射: {mapping_id}")
            return
        
        print(f"\n⏳ 正在获取详细数据...\n")
        snap = await self.analyzer.analyze_mapping(mapping)
        print_detail(snap)
    
    async def cmd_help(self, args=None):
        print_header("跨所套利工具 - 命令列表")
        print("""
  📍 事件映射
     search <keyword>                   搜索两所市场 (辅助查找 ID)
     map add <poly_id> <op_id> [name]   添加事件映射
     map list [all]                     查看映射列表 (all=含已禁用)
     map remove <mapping_id>            删除映射

  📊 价差分析
     compare <mapping_id>               比较单个事件的价差
     compare all                        比较所有活跃事件
     detail <mapping_id>                查看详细订单簿对比

  👁 监控
     watch <mapping_id|all> [interval]  持续监控 (默认 10s)

  🔧 其他
     help                               显示帮助
     quit / exit                        退出
        """)
    
    async def run(self):
        """Main interactive loop."""
        try:
            await self.initialize()
        except Exception as e:
            print(f"\n❌ 初始化失败: {e}")
            print("请检查 config.yaml 中 polymarket 和 opinion 的配置")
            return
        
        try:
            await self.cmd_help()
            
            while True:
                try:
                    raw = input("\ncross-arb> ").strip()
                except (EOFError, KeyboardInterrupt):
                    print("\n👋 再见!")
                    break
                
                if not raw:
                    continue
                
                parts = raw.split()
                cmd = parts[0].lower()
                args = parts[1:]
                
                try:
                    if cmd in ("quit", "exit", "q"):
                        print("👋 再见!")
                        break
                    elif cmd == "help":
                        await self.cmd_help(args)
                    elif cmd == "search":
                        await self.cmd_search(args)
                    elif cmd == "map":
                        if args and args[0] == "add":
                            await self.cmd_map_add(args[1:])
                        elif args and args[0] == "list":
                            await self.cmd_map_list(args[1:])
                        elif args and args[0] in ("remove", "rm", "del"):
                            await self.cmd_map_remove(args[1:])
                        else:
                            print("Usage: map [add|list|remove] ...")
                    elif cmd == "compare":
                        await self.cmd_compare(args)
                    elif cmd == "watch":
                        await self.cmd_watch(args)
                    elif cmd == "detail":
                        await self.cmd_detail(args)
                    else:
                        print(f"  ❓ 未知命令: {cmd}. 输入 'help' 查看帮助.")
                        
                except Exception as e:
                    print(f"  ❌ 错误: {e}")
                    import traceback
                    traceback.print_exc()
        
        finally:
            await self.cleanup()


async def main():
    app = InteractiveCrossArb()
    await app.run()


if __name__ == "__main__":
    asyncio.run(main())
