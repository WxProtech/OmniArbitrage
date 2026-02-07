# OmniArbitrage

跨平台预测市场套利系统，支持 Polymarket、Opinion Market 等平台的自动化套利交易。

## 功能特性

- 🔄 多平台市场数据聚合
- 🎯 智能套利机会检测
- ⚡ 高效交易执行
- 🛡️ 完善的风险管理
- 📊 实时监控仪表板

## 快速开始

### 安装

```bash
# 克隆项目
cd OmniArbitrage

# 创建虚拟环境
python -m venv venv
source venv/bin/activate  # Linux/Mac
# 或 venv\Scripts\activate  # Windows

# 安装依赖
pip install -e ".[dev]"
```

### 配置

**⚠️ 安全建议：将配置放在项目外部，避免误提交私钥！**

```bash
# 方式1 (推荐): 将配置放在主目录，永远不会被 git 追踪
mkdir -p ~/.omni_arb
cp config/config.example.yaml ~/.omni_arb/config.yaml
vim ~/.omni_arb/config.yaml

# 方式2: 使用环境变量指定配置路径
export OMNI_ARB_CONFIG=/path/to/your/secure/config.yaml

# 方式3: 项目本地 (已被 .gitignore 忽略，但仍有误提交风险)
cp config/config.example.yaml config/config.yaml
```

配置加载优先级：
1. `OMNI_ARB_CONFIG` 环境变量
2. `~/.omni_arb/config.yaml` (推荐)
3. `./config/config.yaml`
4. `./config/config.example.yaml` (只读模板)

### 运行

```bash
# 模拟运行模式
python -m omni_arb.main --dry-run

# 正式运行
python -m omni_arb.main
```

## 项目结构

```
OmniArbitrage/
├── src/omni_arb/      # 主代码
│   ├── connectors/    # 平台连接器
│   ├── core/          # 核心引擎
│   ├── execution/     # 执行层
│   └── ...
├── config/            # 配置文件
├── tests/             # 测试代码
└── docs/              # 文档
```

## 支持的平台

| 平台 | 状态 |
|------|------|
| Polymarket | 🚧 开发中 |
| Opinion Market | 📋 计划中 |

## License

MIT License
