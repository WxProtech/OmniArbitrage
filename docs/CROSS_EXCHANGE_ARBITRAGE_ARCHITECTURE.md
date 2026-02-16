# Cross-Exchange Arbitrage Architecture

## Polymarket × Opinion 跨交易所套利系统设计

### 1. 背景概述

Polymarket 和 Opinion 是两个预测市场交易所，它们经常会上线相同事件（如"Bitcoin 是否在 2026 年达到 $200k？"）。由于两所之间**没有直接的市场价格耦合机制**，同一事件在两个平台上的定价可能存在差异，这就产生了**跨平台套利机会**。

**核心策略**：在价格较低的平台买入 outcome，在价格较高的平台卖出同一 outcome，赚取价差。

> [!IMPORTANT]
> 由于两个交易所的事件名称可能不同（例如 Polymarket 叫 "Will BTC reach $200k?" 而 Opinion 叫 "Bitcoin price above 200000"），需要**手动映射**或**智能匹配**来确认是同一事件。

---

### 2. 现有代码基础

```
src/omni_arb/
├── connectors/
│   ├── base.py              # BaseConnector 抽象接口
│   ├── polymarket/client.py  # ✅ 完整实现 (市场/订单簿/交易)
│   └── opinion/client.py     # ✅ 完整实现 (市场/订单簿/交易)
├── core/
│   ├── aggregator.py         # MarketDataAggregator (TODO: 接入 Opinion)
│   ├── detector.py           # ArbitrageDetector (跨平台+概率套利)
│   ├── order.py              # OrderManager
│   └── risk.py               # RiskManager
├── arbitrage/
│   └── scanner.py            # ArbitrageScanner (仅 Polymarket 单所)
├── execution/
│   ├── router.py             # SmartOrderRouter
│   ├── executor.py           # 执行器
│   ├── tracker.py            # 仓位追踪
│   └── trading.py            # 交易逻辑
├── models/
│   └── market.py             # UnifiedMarket, MarketPair, ArbitrageOpportunity
└── utils/
    └── config.py             # 配置 (两平台均已支持)
```

**已具备的能力**：
- ✅ 两个交易所的 Connector（市场获取、订单簿、下单/撤单/查询）
- ✅ 统一数据模型 (`UnifiedMarket`, `MarketPair`, `ArbitrageOpportunity`)
- ✅ 基础的跨平台匹配逻辑 (`MarketDataAggregator._calculate_match_confidence`)
- ✅ 套利检测 (`ArbitrageDetector`)
- ✅ 风控 (`RiskManager`)、路由 (`SmartOrderRouter`)

**缺失/需补齐**：
- ❌ `MarketDataAggregator` 未接入 Opinion（代码有 TODO）
- ❌ 没有手动事件映射能力（自动匹配在事件名称差异大时不可靠）
- ❌ 缺少跨所价差实时对比工具
- ❌ `ArbitrageScanner` 仅支持 Polymarket 单所场内套利
- ❌ 没有跨所订单簿深度联合分析

---

### 3. 系统架构设计

```mermaid
graph TB
    subgraph "数据层 (Data Layer)"
        PM[Polymarket Connector]
        OP[Opinion Connector]
    end

    subgraph "事件映射层 (Event Mapping)"
        MM[ManualMarketMapper<br/>手动事件映射]
        AM[AutoMarketMatcher<br/>自动匹配辅助]
    end

    subgraph "分析层 (Analysis Layer)"
        CA[CrossExchangeAnalyzer<br/>跨所价差分析]
        OBA[OrderBookAnalyzer<br/>深度分析]
    end

    subgraph "决策层 (Decision Layer)"
        AD[ArbitrageDetector<br/>套利信号检测]
        RM[RiskManager<br/>风控]
    end

    subgraph "执行层 (Execution Layer)"
        SOR[SmartOrderRouter<br/>智能路由]
        EX[Executor<br/>执行器]
    end

    subgraph "展示层 (Presentation)"
        CLI[InteractiveCLI<br/>交互式命令行]
        DASH[Dashboard<br/>仪表盘 - 未来]
    end

    PM --> MM
    OP --> MM
    PM --> AM
    OP --> AM
    MM --> CA
    AM --> MM
    CA --> AD
    OBA --> CA
    AD --> RM
    RM --> SOR
    SOR --> EX
    EX --> PM
    EX --> OP
    CLI --> MM
    CLI --> CA
    CLI --> AD
```

---

### 4. 核心模块设计

#### 4.1 ManualMarketMapper（手动事件映射器）

**职责**：维护两个交易所之间"同一事件"的手动映射关系。

```python
@dataclass
class EventMapping:
    """一个跨平台事件映射"""
    mapping_id: str                    # 唯一 ID
    event_name: str                    # 用户自定义名称 (如 "BTC $200k")
    polymarket_market_id: str          # Polymarket 条件 ID / slug
    opinion_market_id: str             # Opinion 市场 ID
    outcome_mapping: Dict[str, str]    # outcome 映射 {"Yes": "Yes", "No": "No"}
    created_at: datetime
    active: bool = True
```

**关键设计**：
- 映射支持持久化（JSON/YAML 文件或 SQLite）
- 支持 CLI 交互式添加映射
- 自动匹配器辅助推荐候选映射（用户确认）

#### 4.2 CrossExchangeAnalyzer（跨所价差分析器）

**职责**：给定一组事件映射，同时拉取两个交易所的价格/订单簿，计算价差。

```python
@dataclass
class SpreadSnapshot:
    """某一时刻的价差快照"""
    mapping: EventMapping
    timestamp: datetime
    
    # Polymarket 侧
    poly_yes_price: Decimal       # best ask
    poly_no_price: Decimal
    poly_yes_liquidity: Decimal   # ask 侧可用深度
    poly_no_liquidity: Decimal
    
    # Opinion 侧
    op_yes_price: Decimal
    op_no_price: Decimal
    op_yes_liquidity: Decimal
    op_no_liquidity: Decimal
    
    # 价差分析
    yes_spread_bps: Decimal       # Yes outcome 两所价差 (基点)
    no_spread_bps: Decimal        # No outcome 两所价差
    best_arb_direction: str       # "buy_poly_sell_op" / "buy_op_sell_poly" / "none"
    estimated_profit_pct: Decimal # 预估利润率
    max_arb_size: Decimal         # 受限于深度的最大套利量
```

**工作流程**：

```
1. 读取事件映射列表
2. 并行获取两所的订单簿 (get_order_book)
3. 计算每个 outcome 的 best ask (买入价) 和 best bid (卖出价)
4. 价差 = 一所的 best_ask - 另一所的 best_bid
5. 如果存在正价差 → 套利机会
6. 计算受深度限制的最大可执行量
```

#### 4.3 交互式 CLI（Milestone 1 的核心交付物）

扩展现有 `scripts/` 风格，类似 `explore_opinion.py` 的交互式模式：

```
Commands:
  map add <poly_id> <opinion_id> [name]  - 添加事件映射
  map list                               - 查看所有映射
  map remove <mapping_id>                - 删除映射
  
  search <keyword>                       - 搜索两所市场 (辅助查找)
  
  compare <mapping_id>                   - 对比单个事件的价差
  compare all                            - 对比所有映射事件
  
  watch <mapping_id> [interval]          - 持续监控某事件价差
  watch all [interval]                   - 持续监控所有事件
  
  detail <mapping_id>                    - 查看完整订单簿对比
```

---

### 5. Milestones 路线图

---

#### Milestone 1: 手动映射 + 价差对比 🎯 (当前优先)

**目标**：手动输入同一事件的两所 ID，实时对比价差。

**交付物**：
1. `ManualMarketMapper` — 事件映射管理
2. `CrossExchangeAnalyzer` — 价差计算引擎
3. `scripts/explore_cross_arb.py` — 交互式 CLI
4. `MarketDataAggregator` 接入 Opinion Connector

**详细任务**：

| # | 任务 | 文件 | 说明 |
|---|------|------|------|
| 1.1 | 接入 Opinion Connector | `core/aggregator.py` | 取消 TODO 注释，初始化 `OpinionConnector` |
| 1.2 | 创建 EventMapping 模型 | `models/event_mapping.py` [NEW] | 事件映射数据结构 |
| 1.3 | 实现 ManualMarketMapper | `core/market_mapper.py` [NEW] | 映射的 CRUD + JSON 持久化 |
| 1.4 | 实现 CrossExchangeAnalyzer | `core/cross_exchange_analyzer.py` [NEW] | 并行拉取两所数据 + 价差计算 |
| 1.5 | 创建交互式 CLI | `scripts/explore_cross_arb.py` [NEW] | 手动添加映射、实时对比 |
| 1.6 | 单元测试 | `tests/unit/test_market_mapper.py` [NEW] | 映射逻辑测试 |

---

#### Milestone 2: 自动辅助匹配

**目标**：自动推荐两所可能匹配的事件，减少手动工作。

**交付物**：
1. `AutoMarketMatcher` — 基于文本相似度推荐匹配
2. CLI `suggest` 命令 — 展示候选匹配列表
3. 升级 `MarketDataAggregator._calculate_match_confidence`

**任务要点**：
- 使用 NLP 技术（TF-IDF / fuzzy matching / embedding）提高匹配准确度
- `suggest <keyword>` → 搜索两所同时含此关键词的事件 → 显示匹配度 → 用户确认
- 可选：接入 LLM API 做语义理解匹配

---

#### Milestone 3: 实时监控 + 告警

**目标**：持续监控多个事件的价差，触发告警。

**交付物**：
1. `SpreadMonitor` — 后台持续扫描价差
2. 告警系统（终端通知 / Telegram / Discord）
3. 历史价差数据存储（SQLite）
4. CLI `watch` 命令

---

#### Milestone 4: 自动执行套利

**目标**：发现机会后自动下单执行（需严格风控）。

**交付物**：
1. `CrossExchangeExecutor` — 跨所下单编排
2. 对接已有 `SmartOrderRouter` + `RiskManager`
3. 对冲保护（一侧成交后另一侧未成交的处理）
4. 交易记录 + PnL 追踪

---

#### Milestone 5: 高级功能

**目标**：优化收益和体验。

**交付物**：
1. Web Dashboard (价差热力图、历史收益曲线)
2. 多 outcome 市场支持（不仅限 Yes/No 二元市场）
3. 手续费 + gas 精确建模
4. 资金效率优化（合并跨平台资金管理）

---

### 6. 关键设计决策

#### 6.1 为什么优先手动映射而非自动匹配？

| 考虑 | 说明 |
|------|------|
| **准确性** | 自动匹配在名称差异大时可能误匹配，套利错误代价极高 |
| **事件数量** | 跨平台重叠的高质量事件数通常不多（几十个），手动成本可控 |
| **迭代速度** | 先跑通核心价差对比链路，再叠加智能匹配 |

#### 6.2 价差计算使用 Order Book 而非 Market Price

Market API 返回的价格是 midpoint（中间价），不代表实际可成交价。**必须使用 order book 的 best ask / best bid** 来计算真实价差，并考虑深度限制。

#### 6.3 数据模型复用

尽量复用已有的 `UnifiedMarket`、`MarketPair`、`ArbitrageOpportunity` 模型，新增字段通过继承或组合方式扩展，避免重复。

---

### 7. Milestone 1 详细数据流

```
                    用户 CLI 输入
                         │
          ┌──────────────┴──────────────┐
          │   map add <poly_id>         │
          │          <opinion_id>       │
          │          [name]             │
          └──────────────┬──────────────┘
                         │
                         ▼
              ┌─────────────────────┐
              │  ManualMarketMapper │
              │  (验证 + 持久化)      │
              └────────┬────────────┘
                       │
          ┌────────────┴────────────┐
          │   compare <mapping_id>  │
          └────────────┬────────────┘
                       │
          ┌────────────┴────────────┐
          │  CrossExchangeAnalyzer  │
          └────────────┬────────────┘
                       │
            ┌──────────┴──────────┐
            ▼                     ▼
    PolymarketConnector    OpinionConnector
    get_order_book()       get_order_book()
            │                     │
            └──────────┬──────────┘
                       │
                       ▼
              ┌─────────────────┐
              │   SpreadSnapshot │
              │   价差计算 + 展示  │
              └─────────────────┘
                       │
                       ▼
        ┌──────────────────────────────────┐
        │ 📊 输出:                          │
        │ Event: BTC $200k                  │
        │ Poly Yes: 0.45 (ask)  │ Op Yes: 0.48 (ask)  │
        │ Poly No:  0.57 (ask)  │ Op No:  0.54 (ask)  │
        │ Best Arb: Buy Poly Yes → Sell Op Yes          │
        │ Spread: 300 bps │ Est. Profit: 2.8%          │
        │ Max Size: $500 (limited by Op liquidity)      │
        └──────────────────────────────────┘
```
