"""
Arbitrage Opportunity Scanner.

策略: 获取高交易量市场 → 直接扫描订单簿 → 找 yes_ask + no_ask < 1 的机会

注意: market API 的 price 永远 yes+no=1.0 (互补概率),
     套利空间只存在于订单簿的 ask 价格之间。

Usage:
    scanner = ArbitrageScanner(connector, database)
    result = await scanner.full_scan(size=Decimal("100"), top_n=200)
    
    for c in result.candidates:
        print(f"  {c.question}: ask_sum={c.ask_sum} profit={c.profit_pct:.2f}%")
"""

from dataclasses import dataclass, field
from datetime import datetime, timezone
from decimal import Decimal
from typing import List, Optional, TYPE_CHECKING
import json
import asyncio

import structlog

from omni_arb.models import OrderSide
from omni_arb.execution.trading import simulate_orderbook_fill

if TYPE_CHECKING:
    from omni_arb.connectors.polymarket import PolymarketConnector
    from omni_arb.connectors.polymarket.models import OrderBook
    from omni_arb.models.market import UnifiedMarket
    from omni_arb.storage.sqlite_store import TradingDatabase


logger = structlog.get_logger(__name__)


# ============================================================
# Data Models
# ============================================================

@dataclass
class ArbitrageOpportunity:
    """
    套利机会数据（完整记录）。
    
    记录所有扫描过的高流量市场的订单簿数据,
    无论是否有利可图。
    """
    market_id: str
    question: str
    yes_token_id: str
    no_token_id: str
    
    # 市场信息
    yes_price: Decimal       # market API 的 yes price (参考)
    no_price: Decimal        # market API 的 no price (参考)
    volume_24h: Decimal = Decimal("0")  # 24h 交易量
    
    # 订单簿数据 (核心)
    yes_ask: Optional[Decimal] = None       # Yes 最佳 ask
    no_ask: Optional[Decimal] = None        # No 最佳 ask
    ask_sum: Optional[Decimal] = None       # yes_ask + no_ask (< 1 有套利)
    theoretical_profit_pct: Optional[Decimal] = None  # (1 - ask_sum) * 100
    
    # 模拟吃单后真实数据
    real_yes_avg_cost: Optional[Decimal] = None  # Yes 加权均价
    real_no_avg_cost: Optional[Decimal] = None   # No 加权均价
    real_profit_pct: Optional[Decimal] = None    # 真实利润百分比
    real_profit_abs: Optional[Decimal] = None    # 真实利润绝对值
    
    liquidity_yes: Optional[Decimal] = None  # Yes ask 总量
    liquidity_no: Optional[Decimal] = None   # No ask 总量
    
    gas_cost: Decimal = Decimal("0.10")  # 2笔交易 gas
    sim_size: Decimal = Decimal("100")   # 模拟买入数量
    filled_size: Optional[Decimal] = None  # 实际可成交数量
    
    analyzed: bool = False    # 是否已完成分析
    
    timestamp: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    
    # 订单簿快照 (JSON)
    orderbook_yes_json: Optional[str] = None
    orderbook_no_json: Optional[str] = None
    
    @property
    def profit_pct(self) -> float:
        """真实利润百分比 (如已分析) 或理论利润"""
        if self.real_profit_pct is not None:
            return float(self.real_profit_pct)
        if self.theoretical_profit_pct is not None:
            return float(self.theoretical_profit_pct)
        return 0.0
    
    @property
    def is_profitable(self) -> bool:
        """是否有利可图 (ask_sum < 1 且真实利润 > 0)"""
        if self.real_profit_pct is not None:
            return self.real_profit_pct > Decimal("0")
        if self.ask_sum is not None:
            return self.ask_sum < Decimal("1")
        return False
    
    @property
    def has_arb_signal(self) -> bool:
        """是否有套利信号 (ask_sum < 1)"""
        return self.ask_sum is not None and self.ask_sum < Decimal("1")


@dataclass
class ScanResult:
    """扫描结果汇总"""
    total_markets: int = 0        # 获取到的市场总数
    two_token_markets: int = 0    # 有 Yes/No 的市场数
    scanned_orderbooks: int = 0   # 扫描了订单簿的数量
    candidates: List[ArbitrageOpportunity] = field(default_factory=list)
    arb_signal_count: int = 0     # ask_sum < 1 的数量
    profitable_count: int = 0     # 真实利润 > 0 的数量
    scan_size: Decimal = Decimal("100")
    top_n: int = 0                # 扫描的 top N 数量
    timestamp: datetime = field(default_factory=lambda: datetime.now(timezone.utc))


# ============================================================
# ArbitrageScanner
# ============================================================

class ArbitrageScanner:
    """
    套利扫描器。
    
    策略:
    1. 获取所有市场, 按交易量排序
    2. 取 top N 高流量市场
    3. 直接获取订单簿, 检查 yes_ask + no_ask < 1
    4. 对有信号的市场做深度分析 (模拟吃单)
    """
    
    def __init__(
        self,
        connector: "PolymarketConnector",
        database: Optional["TradingDatabase"] = None,
        gas_per_trade: Decimal = Decimal("0.05"),
    ):
        self.connector = connector
        self.database = database
        self.gas_per_trade = gas_per_trade
    
    # ========================================
    # 获取市场
    # ========================================
    
    async def _fetch_all_markets(
        self,
        page_size: int = 500,
    ) -> list:
        """
        翻页获取所有活跃市场。
        """
        all_markets = []
        offset = 0
        
        while True:
            batch = await self.connector.get_markets(
                limit=page_size,
                offset=offset,
            )
            
            if not batch:
                break
            
            all_markets.extend(batch)
            
            logger.info(
                "Fetched market page",
                offset=offset,
                batch_size=len(batch),
                total=len(all_markets),
            )
            
            if len(batch) < page_size:
                break
            
            offset += page_size
            await asyncio.sleep(0.1)
        
        logger.info("All markets fetched", total=len(all_markets))
        return all_markets
    
    def _get_top_markets(
        self,
        markets: list,
        top_n: int = 200,
    ) -> list:
        """
        筛选 Yes/No 二元市场, 按 24h 交易量降序排列, 取 top N。
        """
        two_token = [m for m in markets if len(m.outcomes) == 2]
        
        # 按 24h 交易量降序
        two_token.sort(key=lambda m: m.volume_24h, reverse=True)
        
        top = two_token[:top_n]
        
        logger.info(
            "Top markets selected",
            total_two_token=len(two_token),
            top_n=len(top),
            top_volume_24h=float(top[0].volume_24h) if top else 0,
            min_volume_24h=float(top[-1].volume_24h) if top else 0,
        )
        
        return top
    
    # ========================================
    # 订单簿扫描
    # ========================================
    
    async def _scan_market_orderbook(
        self,
        market: "UnifiedMarket",
        size: Decimal,
    ) -> Optional[ArbitrageOpportunity]:
        """
        获取单个市场的订单簿, 检查套利信号, 并做深度分析。
        
        Returns:
            ArbitrageOpportunity (完整数据) 或 None
        """
        outcomes = market.outcomes
        
        # 识别 Yes/No
        yes_outcome = None
        no_outcome = None
        for o in outcomes:
            if o.name.lower() == "yes":
                yes_outcome = o
            elif o.name.lower() == "no":
                no_outcome = o
        
        if not yes_outcome or not no_outcome:
            yes_outcome = outcomes[0]
            no_outcome = outcomes[1]
        
        try:
            # 获取订单簿
            yes_ob = await self.connector.get_order_book(yes_outcome.id)
            no_ob = await self.connector.get_order_book(no_outcome.id)
            
            if not yes_ob or not no_ob:
                return None
            
            # 构造结果
            opp = ArbitrageOpportunity(
                market_id=market.market_id,
                question=market.question,
                yes_token_id=yes_outcome.id,
                no_token_id=no_outcome.id,
                yes_price=yes_outcome.price,
                no_price=no_outcome.price,
                volume_24h=market.volume_24h,
                sim_size=size,
            )
            
            # 填充订单簿数据
            opp.yes_ask = yes_ob.best_ask
            opp.no_ask = no_ob.best_ask
            opp.liquidity_yes = sum(l.size for l in yes_ob.asks)
            opp.liquidity_no = sum(l.size for l in no_ob.asks)
            opp.orderbook_yes_json = self._serialize_orderbook(yes_ob)
            opp.orderbook_no_json = self._serialize_orderbook(no_ob)
            
            # 计算 ask sum
            if opp.yes_ask and opp.no_ask:
                opp.ask_sum = opp.yes_ask + opp.no_ask
                opp.theoretical_profit_pct = (Decimal("1") - opp.ask_sum) * 100
            
            # 如果有套利信号, 做深度分析 (模拟吃单)
            if opp.has_arb_signal:
                self._deep_analyze(opp, yes_ob, no_ob, size)
            
            opp.analyzed = True
            return opp
            
        except Exception as e:
            logger.warning(
                "Failed to scan market orderbook",
                market_id=market.market_id,
                error=str(e),
            )
            return None
    
    def _deep_analyze(
        self,
        opp: ArbitrageOpportunity,
        yes_ob: "OrderBook",
        no_ob: "OrderBook",
        size: Decimal,
    ) -> None:
        """
        深度分析: 模拟吃单, 计算真实利润。
        """
        # 模拟吃单
        yes_filled, yes_avg, yes_total = simulate_orderbook_fill(
            yes_ob, OrderSide.BUY, size
        )
        no_filled, no_avg, no_total = simulate_orderbook_fill(
            no_ob, OrderSide.BUY, size
        )
        
        opp.real_yes_avg_cost = yes_avg
        opp.real_no_avg_cost = no_avg
        
        # 可成交数量
        actual_size = min(yes_filled, no_filled)
        opp.filled_size = actual_size
        
        if actual_size <= Decimal("0"):
            return
        
        # 流动性不足时重新计算
        if actual_size < size:
            yes_filled, yes_avg, yes_total = simulate_orderbook_fill(
                yes_ob, OrderSide.BUY, actual_size
            )
            no_filled, no_avg, no_total = simulate_orderbook_fill(
                no_ob, OrderSide.BUY, actual_size
            )
            opp.real_yes_avg_cost = yes_avg
            opp.real_no_avg_cost = no_avg
        
        # 真实利润
        total_cost = yes_total + no_total
        gas_cost = self.gas_per_trade * 2
        opp.gas_cost = gas_cost
        
        settlement = actual_size  # 无论哪边赢, 份额价值 1
        real_profit_abs = settlement - total_cost - gas_cost
        real_profit_pct = (real_profit_abs / total_cost * 100) if total_cost > 0 else Decimal("0")
        
        opp.real_profit_abs = real_profit_abs
        opp.real_profit_pct = real_profit_pct
    
    # ========================================
    # 主扫描流程
    # ========================================
    
    async def full_scan(
        self,
        size: Decimal = Decimal("100"),
        top_n: int = 200,
        max_ask_sum: Optional[Decimal] = None,
        page_size: int = 500,
    ) -> ScanResult:
        """
        完整扫描:
        1. 获取所有市场, 按 24h 交易量排序
        2. 取 top_n 高流量市场
        3. 获取订单簿, 检查 ask_sum
        4. 对 ask_sum < 1 的做深度分析
        
        Args:
            size: 模拟买入数量
            top_n: 扫描交易量前 N 的市场
            max_ask_sum: 可选, 只记录 ask_sum < 此值的 (None = 记录全部)
            page_size: 获取市场每页数量
        """
        result = ScanResult(scan_size=size, top_n=top_n)
        
        # Step 1: 获取所有市场
        logger.info("Step 1: Fetching all markets...")
        all_markets = await self._fetch_all_markets(page_size=page_size)
        result.total_markets = len(all_markets)
        
        # Step 2: 按交易量排序, 取 top N
        two_token = [m for m in all_markets if len(m.outcomes) == 2]
        result.two_token_markets = len(two_token)
        
        top_markets = self._get_top_markets(all_markets, top_n=top_n)
        
        logger.info(
            "Step 2: Top markets selected",
            total=result.total_markets,
            two_token=result.two_token_markets,
            scanning=len(top_markets),
        )
        
        # Step 3: 扫描订单簿
        logger.info(f"Step 3: Scanning {len(top_markets)} order books...")
        
        candidates = []
        for i, market in enumerate(top_markets):
            logger.info(
                "Scanning orderbook",
                progress=f"{i+1}/{len(top_markets)}",
                question=market.question[:40],
                volume_24h=float(market.volume_24h),
            )
            
            opp = await self._scan_market_orderbook(market, size)
            
            if opp:
                result.scanned_orderbooks += 1
                
                # 过滤
                if max_ask_sum is not None and opp.ask_sum is not None:
                    if opp.ask_sum >= max_ask_sum:
                        continue
                
                candidates.append(opp)
                
                if opp.has_arb_signal:
                    result.arb_signal_count += 1
                    logger.info(
                        "🎯 Arb signal found!",
                        question=market.question[:40],
                        ask_sum=float(opp.ask_sum),
                        theoretical=f"{opp.profit_pct:.2f}%",
                    )
                
                if opp.is_profitable:
                    result.profitable_count += 1
            
            # 避免限速 (每个市场 2 个订单簿请求)
            await asyncio.sleep(0.2)
        
        # 排序: 有套利的在前, 按 ask_sum 升序
        candidates.sort(
            key=lambda x: x.ask_sum if x.ask_sum is not None else Decimal("999"),
        )
        
        result.candidates = candidates
        
        logger.info(
            "Scan complete",
            total_markets=result.total_markets,
            scanned=result.scanned_orderbooks,
            recorded=len(result.candidates),
            arb_signals=result.arb_signal_count,
            profitable=result.profitable_count,
        )
        
        return result
    
    # ========================================
    # 兼容旧接口
    # ========================================
    
    async def scan_all_markets(
        self,
        size: Decimal = Decimal("100"),
        min_profit_pct: Decimal = Decimal("0.5"),
        limit: int = 100,
    ) -> List[ArbitrageOpportunity]:
        """旧接口兼容"""
        result = await self.full_scan(size=size, top_n=limit)
        return [c for c in result.candidates if c.profit_pct >= float(min_profit_pct)]
    
    # ========================================
    # 工具方法
    # ========================================
    
    def _serialize_orderbook(self, orderbook: "OrderBook") -> str:
        """将订单簿序列化为 JSON (前10档)"""
        data = {
            "token_id": orderbook.token_id,
            "bids": [
                {"price": str(l.price), "size": str(l.size)}
                for l in orderbook.bids[:10]
            ],
            "asks": [
                {"price": str(l.price), "size": str(l.size)}
                for l in orderbook.asks[:10]
            ],
        }
        return json.dumps(data)
    
    async def save_snapshot(
        self,
        scan_result: ScanResult,
    ) -> Optional[int]:
        """保存扫描结果到数据库"""
        if not self.database:
            logger.warning("No database configured, cannot save snapshot")
            return None
        
        snapshot_id = await self.database.save_arbitrage_snapshot(
            opportunities=scan_result.candidates,
            scan_size=float(scan_result.scan_size),
            min_profit_pct=0.0,
            market_count=scan_result.total_markets,
        )
        
        logger.info(
            "Saved arbitrage snapshot",
            snapshot_id=snapshot_id,
            candidates=len(scan_result.candidates),
        )
        
        return snapshot_id
