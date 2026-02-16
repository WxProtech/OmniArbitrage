#!/usr/bin/env python3
"""
交互式 Opinion 交易所探索脚本

用于测试 Opinion API 连接器，浏览市场、查看订单簿、下单/撤单。

Usage:
    python scripts/explore_opinion.py

Commands:
    markets [page] [limit]     - 获取市场列表
    detail <market_id>         - 查看市场详情
    ob <token_id>              - 查看订单簿
    price <token_id>           - 查看最新价格
    history <token_id> [1d]    - 查看价格历史
    search <keyword>           - 搜索市场
    top [n]                    - 交易量前 N 的市场

    === 交易 (需要 private_key) ===
    enable                     - 开启交易权限
    balance                    - 查看余额
    buy <idx> <price> <amount> - 限价买入
    sell <idx> <price> <amount>- 限价卖出
    orders [market_id]         - 查看我的订单
    positions                  - 查看我的持仓
    cancel <order_id>          - 撤单
    cancel_all                 - 撤销所有订单

    help                       - 帮助
    quit                       - 退出
"""

import asyncio
import sys
from datetime import datetime
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

from omni_arb.utils.config import load_config
from omni_arb.connectors.opinion import OpinionConnector
from omni_arb.connectors.opinion.models import OpinionOrderBook


def print_header(text: str):
    print(f"\n{'=' * 60}")
    print(f"  {text}")
    print('=' * 60)


def print_market_row(m, idx: int = 0):
    """打印一行市场信息"""
    vol_str = f"vol_24h=${float(m.volume_24h):,.0f}" if m.volume_24h else ""
    outcomes_str = f"{len(m.outcomes)} outcomes"
    print(f"  [{idx:3d}] [{m.market_id}] {m.question[:50]}")
    print(f"         {vol_str}  |  {outcomes_str}")


def print_orderbook(ob: OpinionOrderBook, max_levels: int = 10):
    """打印订单簿"""
    print(f"\n📖 订单簿 (token: {ob.token_id[:20]}...)")
    print(f"   Market: {ob.market}")
    print(f"   Timestamp: {ob.timestamp}")
    
    print(f"\n   {'─' * 40}")
    print(f"   {'ASKS (卖单)':^40}")
    print(f"   {'─' * 40}")
    
    # Asks 逆序显示（高价在上）
    asks_to_show = ob.asks[:max_levels]
    for level in reversed(asks_to_show):
        bar = "█" * min(int(float(level.size) / 100), 30)
        print(f"   {float(level.price):>8.4f}  |  {float(level.size):>10.2f}  {bar}")
    
    # 分隔线
    spread = ""
    if ob.best_ask and ob.best_bid:
        s = ob.best_ask - ob.best_bid
        spread = f"spread={float(s):.4f}"
    print(f"   {'─' * 40}")
    print(f"   Best Ask: {ob.best_ask}  |  Best Bid: {ob.best_bid}  ({spread})")
    print(f"   {'─' * 40}")
    
    print(f"   {'BIDS (买单)':^40}")
    print(f"   {'─' * 40}")
    
    bids_to_show = ob.bids[:max_levels]
    for level in bids_to_show:
        bar = "█" * min(int(float(level.size) / 100), 30)
        print(f"   {float(level.price):>8.4f}  |  {float(level.size):>10.2f}  {bar}")
    
    print(f"\n   Total bid levels: {len(ob.bids)}, ask levels: {len(ob.asks)}")
    
    if ob.bids:
        total_bid_size = sum(float(l.size) for l in ob.bids)
        print(f"   Total bid size: {total_bid_size:,.2f}")
    if ob.asks:
        total_ask_size = sum(float(l.size) for l in ob.asks)
        print(f"   Total ask size: {total_ask_size:,.2f}")


class InteractiveOpinion:
    """交互式 Opinion 探索器"""
    
    def __init__(self):
        self.config = None
        self.connector: OpinionConnector = None
        self.cached_markets = []  # 最近一次获取的市场列表
    
    async def initialize(self):
        print_header("初始化 Opinion 连接器")
        
        self.config = load_config()
        
        opinion_cfg = self.config.platforms.opinion
        print(f"  API URL: {opinion_cfg.api_url}")
        print(f"  API Key: {'✅ 已配置' if opinion_cfg.api_key else '❌ 未配置'}")
        print(f"  Private Key: {'✅ 已配置' if opinion_cfg.private_key else '❌ 未配置 (交易不可用)'}")
        
        if not opinion_cfg.api_key:
            print("\n  ⚠️  没有 API key！请在 ~/.omni_arb/config.yaml 中配置:")
            print("     opinion:")
            print('       api_key_value: "YOUR_KEY"')
        
        self.connector = OpinionConnector(opinion_cfg)
        await self.connector.initialize()
        
        trading_status = "✅ 可用" if self.connector.has_trading else "❌ 不可用 (需要 private_key)"
        print(f"  ✅ 连接器已就绪")
        print(f"  💰 交易功能: {trading_status}")
    
    async def cleanup(self):
        if self.connector:
            await self.connector.close()
    
    # ====== Helper: resolve token from index ======
    
    def _resolve_token(self, args: list, default_side: str = "yes"):
        """
        从 args 中解析 token_id.
        支持: 
          - 直接 token_id
          - 数字 index (从 cached_markets)
          - 数字 index + side (yes/no)
        Returns: (token_id, market_id, market_title) or (None, None, None)
        """
        if not args:
            return None, None, None
        
        token_id = args[0]
        market_id = None
        market_title = None
        
        if token_id.isdigit() and self.cached_markets:
            idx = int(token_id)
            if idx < len(self.cached_markets):
                market = self.cached_markets[idx]
                market_id = int(market.market_id)
                market_title = market.question
                side = args[1].lower() if len(args) > 1 else default_side
                
                for o in market.outcomes:
                    if o.name.lower() == side or (side == "yes" and o == market.outcomes[0]):
                        token_id = o.id
                        print(f"  → [{idx}] {market.question[:40]}... {o.name}")
                        return token_id, market_id, market_title
                
                if market.outcomes:
                    token_id = market.outcomes[0].id
                    print(f"  → [{idx}] {market.question[:40]}... {market.outcomes[0].name}")
                    return token_id, market_id, market_title
        
        return token_id, market_id, market_title
    
    # ==================== Market Data ====================
    
    async def cmd_markets(self, args: list):
        """获取市场列表"""
        page = int(args[0]) if args else 1
        limit = int(args[1]) if len(args) > 1 else 10
        
        print(f"\n🔍 获取市场 (page={page}, limit={limit})...")
        markets = await self.connector.get_markets(
            limit=limit,
            page=page,
            sort_by=5,  # 24h volume desc
        )
        
        if not markets:
            print("  ❌ 没有获取到市场")
            return
        
        self.cached_markets = markets
        print(f"\n📊 市场列表 ({len(markets)} 个):")
        for i, m in enumerate(markets):
            print_market_row(m, i)
            # 显示 outcomes
            for o in m.outcomes:
                tid = o.id[:20] + "..." if len(o.id) > 20 else o.id
                print(f"           └ {o.name}: {tid}")
    
    async def cmd_detail(self, args: list):
        """查看市场详情"""
        if not args:
            print("❌ 请指定 market_id, 例如: detail 123")
            return
        
        market_id = args[0]
        print(f"\n🔍 获取市场 {market_id} 详情...")
        
        market = await self.connector.get_market(market_id)
        if not market:
            print(f"  ❌ 未找到市场 {market_id}")
            return
        
        print(f"\n{'─' * 60}")
        print(f"📋 {market.question}")
        print(f"{'─' * 60}")
        print(f"  Market ID:   {market.market_id}")
        print(f"  Platform:    {market.platform.value}")
        print(f"  Volume 24h:  ${float(market.volume_24h):,.2f}")
        print(f"  Total Vol:   ${float(market.total_volume):,.2f}")
        print(f"  End Time:    {market.end_time}")
        print(f"  Created:     {market.created_at}")
        print(f"  Description: {market.description[:100]}..." if len(market.description) > 100 else f"  Description: {market.description}")
        
        print(f"\n  Outcomes ({len(market.outcomes)}):")
        for o in market.outcomes:
            print(f"    • {o.name}")
            print(f"      Token ID: {o.id}")
        
        # 顺便获取各 outcome 的价格
        print(f"\n  💰 最新价格:")
        for o in market.outcomes:
            p = await self.connector.get_price(o.id)
            if p:
                print(f"    • {o.name}: {p.price} (side={p.side}, size={p.size})")
            else:
                print(f"    • {o.name}: ❌ 无数据")
    
    async def cmd_orderbook(self, args: list):
        """查看订单簿"""
        token_id, _, _ = self._resolve_token(args)
        if not token_id:
            if self.cached_markets:
                print("💡 用法: ob <index> [yes|no]  或  ob <token_id>")
            else:
                print("❌ 请先 markets 获取市场, 再用 ob <index>")
            return
        
        print(f"\n📊 获取订单簿 (token: {token_id[:20]}...)...")
        ob = await self.connector.get_order_book(token_id)
        
        if not ob:
            print("  ❌ 没有订单簿数据")
            return
        
        print_orderbook(ob)
    
    async def cmd_price(self, args: list):
        """查看最新价格"""
        if not args:
            print("❌ 请指定 token_id 或 index")
            return
        
        token_id = args[0]
        
        # 支持 index 选择 — 显示所有 outcomes
        if token_id.isdigit() and self.cached_markets:
            idx = int(token_id)
            if idx < len(self.cached_markets):
                market = self.cached_markets[idx]
                print(f"\n💰 {market.question[:50]}:")
                for o in market.outcomes:
                    p = await self.connector.get_price(o.id)
                    if p:
                        print(f"  {o.name}: {p.price} (side={p.side}, size={p.size}, ts={p.timestamp})")
                    else:
                        print(f"  {o.name}: ❌ 无数据")
                return
        
        p = await self.connector.get_price(token_id)
        if p:
            print(f"\n💰 Token {token_id[:20]}...")
            print(f"  Price: {p.price}")
            print(f"  Side:  {p.side}")
            print(f"  Size:  {p.size}")
            print(f"  Time:  {p.timestamp}")
        else:
            print("  ❌ 无价格数据")
    
    async def cmd_history(self, args: list):
        """查看价格历史"""
        if not args:
            print("❌ 请指定 token_id, 例如: history 0x1234 1d")
            return
        
        token_id = args[0]
        interval = args[1] if len(args) > 1 else "1d"
        
        # 支持 index
        if token_id.isdigit() and self.cached_markets:
            idx = int(token_id)
            if idx < len(self.cached_markets):
                market = self.cached_markets[idx]
                token_id = market.outcomes[0].id if market.outcomes else token_id
                print(f"  → {market.question[:30]}... {market.outcomes[0].name if market.outcomes else ''}")
        
        print(f"\n📈 价格历史 (interval={interval})...")
        history = await self.connector.get_price_history(token_id, interval=interval)
        
        if not history:
            print("  ❌ 无历史数据")
            return
        
        print(f"\n  共 {len(history)} 条记录:")
        for h in history[-20:]:  # 最近20条
            ts = datetime.fromtimestamp(h["t"])
            print(f"  {ts.strftime('%Y-%m-%d %H:%M')}  |  {h['p']}")
        
        if len(history) > 20:
            print(f"  ... 前面还有 {len(history) - 20} 条")
    
    async def cmd_search(self, args: list):
        """搜索市场 (翻页查找含关键词的市场)"""
        if not args:
            print("❌ 请指定关键词, 例如: search btc")
            return
        
        keyword = " ".join(args).lower()
        print(f"\n🔍 搜索 \"{keyword}\" (翻页扫描前 100 个市场)...")
        
        matches = []
        for page in range(1, 6):  # 搜索前 5 页 (100 个)
            markets = await self.connector.get_markets(
                limit=20, page=page, sort_by=5,
            )
            if not markets:
                break
            
            for m in markets:
                if keyword in m.question.lower():
                    matches.append(m)
        
        if not matches:
            print(f"  ❌ 没有找到包含 \"{keyword}\" 的市场")
            return
        
        self.cached_markets = matches
        print(f"\n📊 搜索结果 ({len(matches)} 个):")
        for i, m in enumerate(matches):
            print_market_row(m, i)
    
    async def cmd_top(self, args: list):
        """获取交易量排名前 N 的市场"""
        n = int(args[0]) if args else 20
        
        pages_needed = (n + 19) // 20  # 每页最多 20
        print(f"\n🏆 获取交易量 Top {n} 市场...")
        
        all_markets = []
        for page in range(1, pages_needed + 1):
            markets = await self.connector.get_markets(
                limit=20, page=page, sort_by=5,
            )
            if not markets:
                break
            all_markets.extend(markets)
        
        all_markets = all_markets[:n]
        self.cached_markets = all_markets
        
        print(f"\n📊 Top {len(all_markets)} 市场 (按 24h 交易量):")
        for i, m in enumerate(all_markets):
            print_market_row(m, i)
    
    # ==================== Trading ====================
    
    async def cmd_enable(self, args: list):
        """开启交易权限"""
        if not self.connector.has_trading:
            print("❌ 交易不可用，请配置 private_key_value")
            return
        
        print("\n🔓 正在开启交易权限 (链上 approve)...")
        print("   这可能需要一些时间...")
        try:
            result = await self.connector.enable_trading()
            print(f"   ✅ 交易已开启!")
            print(f"   tx_hash: {result.get('tx_hash', 'N/A')}")
        except Exception as e:
            print(f"   ❌ 开启失败: {e}")
    
    async def cmd_balance(self, args: list):
        """查看余额"""
        if not self.connector.has_trading:
            print("❌ 交易不可用，请配置 private_key_value")
            return
        
        print("\n💰 查询余额...")
        try:
            result = await self.connector.get_balance()
            print(f"\n💰 账户余额:")
            if isinstance(result, dict):
                for key, val in result.items():
                    print(f"  {key}: {val}")
            else:
                print(f"  {result}")
        except Exception as e:
            print(f"  ❌ 查询失败: {e}")
    
    async def cmd_buy(self, args: list):
        """限价买入"""
        if not self.connector.has_trading:
            print("❌ 交易不可用，请配置 private_key_value")
            return
        
        if len(args) < 3:
            print("❌ 用法: buy <index|token_id> <price> <amount_usdc>")
            print("   例如: buy 0 0.50 10   (以 0.50 买入第 0 个市场 YES, 用 10 USDC)")
            return
        
        token_id, market_id, market_title = self._resolve_token([args[0]])
        if not token_id:
            print("❌ 无法解析 token")
            return
        
        if not market_id:
            # 没有 market_id, 尝试从缓存获取
            print("❌ 请先用 markets 命令获取市场列表, 再用 index 下单")
            return
        
        price = args[1]
        amount = args[2]
        
        print(f"\n🛒 限价买入:")
        print(f"   市场: [{market_id}] {market_title[:40]}...")
        print(f"   Token: {token_id[:20]}...")
        print(f"   价格: {price}")
        print(f"   金额: {amount} USDC")
        
        confirm = input("   确认? (y/n): ").strip().lower()
        if confirm != "y":
            print("   ❌ 已取消")
            return
        
        try:
            result = await self.connector.place_limit_order(
                market_id=market_id,
                token_id=token_id,
                price=price,
                amount=amount,
                side="buy",
            )
            print(f"   ✅ 下单成功!")
            print(f"   Result: {result}")
        except Exception as e:
            print(f"   ❌ 下单失败: {e}")
    
    async def cmd_sell(self, args: list):
        """限价卖出"""
        if not self.connector.has_trading:
            print("❌ 交易不可用，请配置 private_key_value")
            return
        
        if len(args) < 3:
            print("❌ 用法: sell <index|token_id> <price> <amount_shares>")
            print("   例如: sell 0 0.80 100   (以 0.80 卖出第 0 个市场 YES 100 shares)")
            return
        
        token_id, market_id, market_title = self._resolve_token([args[0]])
        if not token_id or not market_id:
            print("❌ 请先用 markets 命令获取市场列表, 再用 index 下单")
            return
        
        price = args[1]
        amount = args[2]
        
        print(f"\n📤 限价卖出:")
        print(f"   市场: [{market_id}] {market_title[:40]}...")
        print(f"   Token: {token_id[:20]}...")
        print(f"   价格: {price}")
        print(f"   数量: {amount} shares")
        
        confirm = input("   确认? (y/n): ").strip().lower()
        if confirm != "y":
            print("   ❌ 已取消")
            return
        
        try:
            result = await self.connector.place_limit_order(
                market_id=market_id,
                token_id=token_id,
                price=price,
                amount=amount,
                side="sell",
            )
            print(f"   ✅ 下单成功!")
            print(f"   Result: {result}")
        except Exception as e:
            print(f"   ❌ 下单失败: {e}")
    
    async def cmd_orders(self, args: list):
        """查看我的订单"""
        if not self.connector.has_trading:
            print("❌ 交易不可用，请配置 private_key_value")
            return
        
        market_id = int(args[0]) if args else 0
        status = args[1] if len(args) > 1 else ""
        
        print(f"\n📋 查询订单" + (f" (market={market_id})" if market_id else "") + "...")
        try:
            orders = await self.connector.get_my_orders(
                market_id=market_id,
                status=status,
                limit=20,
            )
            
            if not orders:
                print("  📭 没有订单")
                return
            
            print(f"\n📋 我的订单 ({len(orders)} 个):")
            for o in orders:
                side_icon = "🟢" if o.side_enum == "Buy" else "🔴"
                status_icon = {
                    "Pending": "⏳", "Filled": "✅", "Canceled": "❌",
                    "Expired": "⏰", "Failed": "💥",
                }.get(o.status_enum, "❓")
                
                print(f"  {status_icon} {side_icon} {o.side_enum} {o.outcome} @ {o.price}")
                print(f"     ID: {o.order_id}")
                print(f"     Market: [{o.market_id}] {o.market_title[:40]}")
                print(f"     Type: {o.trading_method_enum} | Status: {o.status_enum}")
                print(f"     Shares: {o.order_shares} (filled: {o.filled_shares})")
                print(f"     Amount: {o.order_amount} (filled: {o.filled_amount})")
                if o.created_at:
                    ts = datetime.fromtimestamp(o.created_at / 1000)
                    print(f"     Created: {ts}")
                print()
                
        except Exception as e:
            print(f"  ❌ 查询失败: {e}")
    
    async def cmd_positions(self, args: list):
        """查看我的持仓"""
        if not self.connector.has_trading:
            print("❌ 交易不可用，请配置 private_key_value")
            return
        
        market_id = int(args[0]) if args else 0
        
        print(f"\n📊 查询持仓...")
        try:
            positions = await self.connector.get_my_positions(
                market_id=market_id,
                limit=20,
            )
            
            if not positions:
                print("  📭 没有持仓")
                return
            
            print(f"\n📊 我的持仓 ({len(positions)} 个):")
            for pos in positions:
                pnl_icon = "📈" if pos.unrealized_pnl >= 0 else "📉"
                print(f"  {pnl_icon} [{pos.market_id}] {pos.market_title[:40]}")
                print(f"     {pos.outcome_side_enum}: {pos.outcome}")
                print(f"     持有: {pos.shares_owned} shares (冻结: {pos.shares_frozen})")
                print(f"     均价: {pos.avg_entry_price}")
                print(f"     当前价值: {pos.current_value}")
                print(f"     未实现PnL: {pos.unrealized_pnl} ({pos.unrealized_pnl_pct})")
                print()
                
        except Exception as e:
            print(f"  ❌ 查询失败: {e}")
    
    async def cmd_cancel(self, args: list):
        """撤销单个订单"""
        if not self.connector.has_trading:
            print("❌ 交易不可用，请配置 private_key_value")
            return
        
        if not args:
            print("❌ 用法: cancel <order_id>")
            return
        
        order_id = args[0]
        print(f"\n🗑️ 撤销订单 {order_id}...")
        
        try:
            success = await self.connector.cancel_order(order_id)
            if success:
                print(f"   ✅ 已撤销")
            else:
                print(f"   ❌ 撤销失败")
        except Exception as e:
            print(f"   ❌ 撤销失败: {e}")
    
    async def cmd_cancel_all(self, args: list):
        """撤销所有订单"""
        if not self.connector.has_trading:
            print("❌ 交易不可用，请配置 private_key_value")
            return
        
        market_id = int(args[0]) if args else None
        
        confirm = input(f"   ⚠️  确认撤销{'市场 ' + str(market_id) + ' 的' if market_id else '所有'}订单? (y/n): ").strip().lower()
        if confirm != "y":
            print("   ❌ 已取消")
            return
        
        print(f"\n🗑️ 撤销{'市场 ' + str(market_id) + ' 的' if market_id else '所有'}订单...")
        try:
            result = await self.connector.cancel_all_orders(market_id=market_id)
            print(f"   ✅ 已撤销")
            print(f"   Result: {result}")
        except Exception as e:
            print(f"   ❌ 撤销失败: {e}")
    
    # ==================== Help ====================
    
    def cmd_help(self, args=None):
        print("""
命令列表:
  === 市场数据 ===
  markets [page] [limit]     - 获取市场列表 (默认 page=1, limit=10)
  detail <market_id>         - 查看市场详情 + 价格
  ob <token_id|index> [side] - 查看订单簿 (可用 index 选, side=yes/no)
  price <token_id|index>     - 最新价格 (可用 index 选)
  history <token_id> [1d]    - 价格历史 (interval: 1m/1h/1d/1w/max)
  search <keyword>           - 搜索市场 (前 100 个)
  top [n]                    - 交易量前 N 的市场

  === 交易 (需要 private_key) ===
  enable                     - 开启交易权限 (首次需要)
  balance                    - 查看余额
  buy <idx> <price> <usdc>   - 限价买入 (用 USDC)
  sell <idx> <price> <shares>- 限价卖出 (用 shares)
  orders [market_id]         - 查看订单 (可选 market_id 筛选)
  positions [market_id]      - 查看持仓
  cancel <order_id>          - 撤销订单
  cancel_all [market_id]     - 撤销所有订单

  === 其他 ===
  help                       - 帮助
  quit / exit                - 退出

💡 小技巧:
  1. 先用 markets 或 top 获取列表
  2. 用 数字index 快速引用, 例如:
     > markets
     > ob 0 yes        # 查看第 0 个市场 Yes 的订单簿
     > buy 0 0.50 10   # 以 0.50 买入第 0 个市场 YES, 用 10 USDC
     > price 2         # 查看第 2 个市场的价格
        """)
    
    # ==================== Main Loop ====================
    
    async def run(self):
        await self.initialize()
        
        print("\n💡 输入 'help' 查看命令, 'markets' 浏览市场, 'quit' 退出")
        
        while True:
            try:
                user_input = input("\nopinion> ").strip()
                if not user_input:
                    continue
                
                parts = user_input.split()
                cmd = parts[0].lower()
                args = parts[1:]
                
                if cmd in ("quit", "exit", "q"):
                    break
                elif cmd in ("markets", "m"):
                    await self.cmd_markets(args)
                elif cmd == "detail":
                    await self.cmd_detail(args)
                elif cmd in ("ob", "orderbook"):
                    await self.cmd_orderbook(args)
                elif cmd in ("price", "p"):
                    await self.cmd_price(args)
                elif cmd in ("history", "hist"):
                    await self.cmd_history(args)
                elif cmd == "search":
                    await self.cmd_search(args)
                elif cmd == "top":
                    await self.cmd_top(args)
                # Trading commands
                elif cmd == "enable":
                    await self.cmd_enable(args)
                elif cmd == "balance":
                    await self.cmd_balance(args)
                elif cmd == "buy":
                    await self.cmd_buy(args)
                elif cmd == "sell":
                    await self.cmd_sell(args)
                elif cmd == "orders":
                    await self.cmd_orders(args)
                elif cmd in ("positions", "pos"):
                    await self.cmd_positions(args)
                elif cmd == "cancel":
                    await self.cmd_cancel(args)
                elif cmd in ("cancel_all", "cancelall"):
                    await self.cmd_cancel_all(args)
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
    explorer = InteractiveOpinion()
    await explorer.run()


if __name__ == "__main__":
    asyncio.run(main())
