# AKsignal 项目架构

## 当前定位

AKsignal 是金融数据资产与专题研究平台，覆盖 Collection、Data Assets、Serving、Research。它负责金融数据采集、身份与口径标准化、质量治理、历史快照及来源证据、可信文件供给，以及基于数据资产的市场观察和专题研究。

GridTrading 独立负责策略开发、参数优化、策略回测、交易信号、交易账本和自动化交易运行。AKsignal 不新增或维护交易策略、选筹、账户映射、买卖信号或组合执行链。

## 数据与研究产品主链

```text
Longbridge / EM / Sina / Tencent / SSE / CNINFO / CSIndex / CFFEX / TDX
                         ↓
       raw 历史基座、身份、来源与质量证据
                         ↓
          Market Facts 标准化与质量 Gate
                         ↓
       ├── 文件供给（按契约读取）
       └── 研究产品（按需调用公共金融算子）→ 报告与目录
```

| 能力 | 权威入口 | 职责 |
|---|---|---|
| Data Assets | [资产与来源](ARCHITECTURE_MAP.md)、[存储说明](../data/README.md) | 维护身份、价格口径、质量、版本及证据。观察池用腾讯原始行情与公告证据自主前复权，新浪收盘用于校验 |
| Financial Operators | [算子登记](../src/common/indicators/registry.yaml) | HPR 和 ETF Risk Profile 消费明确输入，不负责取数或发布 |
| Research Products | [产品登记](../config/research_products.yaml) | 定义产物、依赖、生成方式和新鲜度策略。首页是登记与实际证据的投影 |
| Jobs | [运行手册](WATCHLIST_RUNTIME.md) | 编排任务与交付，记录运行身份和回执。上线代码版本与产品版本各自管理 |

Market Facts 统一日报已于 2026-12-18 退役，不再有 `make run-day` 日常入口。九个研究产品的固定入口是 [`http://localhost:8765/`](LOCAL_WEB_SERVICE.md)（V2.1 只读本地 Web 服务，按请求实时投影 Registry）。V2.1.1 起静态 `dashboards/` 目录已退役，daily 只写被 Git 忽略的 `data/` 状态。保留的 75 万手 ETF 观察池仍有独立日程。当前行业正式来源为 TDX Research Industry；SW 历史行情和来源证据保留，但 SW RPS 更新、确认及报告链已退役。详见 [日报退役记录](MARKET_FACTS_DAILY_RETIREMENT.md)。

正式事实不能被研究解释或下游策略改写。来源失败、目标日缺失、历史不足和价格口径未知必须显式保留，不能用旧数据冒充新数据，也不能把价格位置解释为交易建议。

## 核心模块

| 模块 | 职责 |
|---|---|
| `src/market_facts/` | 数据契约、来源适配、日期/质量门、个股/指数/衍生品/TDX 行业事实及 ETF 横截面事实 |
| `src/etf_signal/` | ETF 行情采集、主表、历史补齐、分类事实和日指标计算；不含 Rotation 报告或交易信号 |
| `src/observation/` | 已随统一日报退役；由 Git 历史与归档证据保留 |
| `src/research/baskets/` | 正式 Basket Compare V2 的 comparison/nav/report 链路 |
| `src/hub/` | 只读已 hash-pin 的 Basket Compare 研究摘要；不抓行情、不执行策略。Daily Hub 已退役 |
| `src/webapp/` | V2.1 只读本地 Web 服务（`http://localhost:8765/`）：Registry 实时投影、JSON API、产物读取；不采集、不写盘、不调度。`dashboards/` 静态目录已退役 |

正式入口、数据来源及当前覆盖范围以 [ARCHITECTURE_MAP](ARCHITECTURE_MAP.md)、[OBSERVATION_DATA_SOURCES](OBSERVATION_DATA_SOURCES.md) 和 [PROJECT_STRUCTURE](PROJECT_STRUCTURE.md) 为准。

## 下游 Serving 边界

当前 Serving 主要是本地、版本化文件与内部 Python readers。V2.1 新增的 `http://localhost:8765/` 是仅本机回环的只读展示 API（`src/webapp/`），不是跨项目数据供给契约，也不改变 GridTrading 的读取方式。GridTrading 的已知读取仍包括一次性研究脚本直接读取 ETF master/cache 路径；完整跨项目契约尚待设计。本轮不修改 GridTrading、不引入新的数据供给基础设施。后续文件契约至少应绑定 schema、资产身份、trade/source date、price basis、质量状态、日历版本、来源及内容 SHA-256。

## 退役模块与历史记录

ETF Rotation/候选/账户/交易信号链、旧 SW 行业 RPS 运行链和 Basket legacy 实现不属于当前产品能力。正式 ETF/TDX 数据采集及日报依赖的事实计算继续保留。历史设计和验证记录不等于可运行入口；历史批次、SW 数据、Manifest 与官方来源证据按数据保留规则处理。
