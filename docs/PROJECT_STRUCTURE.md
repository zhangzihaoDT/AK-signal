# 项目结构与职责

## 三种架构分治

- `config/`：数据来源、资产范围、分类、观察契约与研究定义；`decisions/`记录业务取舍的“为什么”。不再承载交易策略、执行或组合规则。
- `docs/`：项目实现架构、模块职责、运行流程、部署与验收说明；`archive/`只作历史追溯。
- `data/`：实际数据及存储架构说明，按来源、raw/processed/audits/state组织，见`data/README.md`。不将大数据放进config或docs。

## 代码与工具

| 目录 | 职责 |
|---|---|
| `src/common/indicators/` | Financial Operators 公共计算层；消费已声明价格序列，不负责行情采集、来源适配或业务结论；治理见 `docs/FINANCIAL_OPERATORS.md` |
| `src/market_facts/` | 正式事实契约、来源适配、日历/质量门控、长桥股票、ETF观察事实、核心指数、CFFEX与TDX行业数据 |
| `src/market_facts/etf_adjusted/` | ETF 复权行情公共数据资产与生命周期管理唯一归属：只读读取、腾讯/CNINFO/SSE采集、公司行为与年报复核、自主复权、覆盖检查/按需生产、隔离候选验收与回归；不依赖 Financial Operators，不隐式发布 |
| `src/etf_signal/` | ETF来源路由、主表、历史采集/补齐、分类输入及日指标计算；不含信号、账户映射或独立 Rotation 报告 |
| `src/hub/` | 只读 Hub 通信：正式 Basket Compare 引用与摘要验证；不抓行情、不计算策略。Daily Hub 入口已退役 |
| `src/research/baskets/` | 当前长桥篮子获取/计算comparison、纯净值nav、report、业务配置展开与stage_log |
| `src/research/product_registry.py` | 九个研究产品的 Registry 校验、证据 probe、只读状态查询与看板目录投影 |
| `src/webapp/` | V2.1 只读本地 Web 服务：Registry 实时投影 HTML/JSON、`/products/<id>/` 产物读取、Host 与路径校验、`python -m src.webapp` 入口 |
| `src/research/etf_bottom/` | ETF历史价格位置研究辅助模块；原日报消费已退役，模块保留待后续研究确认 |
| `src/trend_engine/`、`src/selection/universe.py` | 现有股票指标计算、资产身份与观察池来源；按 Market Facts 消费边界保留 |
| `scripts/exploration/` | 手动调查与探测，生产不导入 |
| `scripts/validation/` | 可复现离线批量验收与历史回放 CLI；不得再承载可复用生产核心，`src/` 禁止反向依赖 `scripts.validation/` |
| `scripts/audits/` | 价格依据等专项审计，默认只读 |
| `dashboards/` | 离线本地目录快照及刷新工具（非 V2.1 主入口）；报告按 Registry 解析到 audits、观察池不可变版本或 Basket 固定批次 |
| `tests/` | 对应生产/研究/通信边界的回归与失败路径 |

`src/research/baskets/` 只保留正式 Basket Compare V2：`comparison.py` 计算、`nav.py` 提供净值、`report.py` 渲染；旧 `src/research/baskets/legacy/` 及 legacy CLI 已删除。

`src/research/etf_full_history/` 已移除。ETF 复权行情采集、公司行为证据、自主复权与按需生产归 `src/market_facts/etf_adjusted/`，架构与发布契约见 [ETF_ADJUSTED_ASSET_LIFECYCLE.md](ETF_ADJUSTED_ASSET_LIFECYCLE.md) 与 [ETF_ADJUSTED_PUBLISHING_CONTRACT.md](ETF_ADJUSTED_PUBLISHING_CONTRACT.md)。`src/research/etf_watchlist_archive.py` 仅保留冻结观察池归档验证语义；`src/research/etf_watchlist_daily.py` 对 `scripts.exploration` 的动态看板渲染依赖为已登记的既有例外，不属于本次迁移范围。架构门禁由 `tests/market_facts/test_etf_adjusted_architecture.py` 执行。

`longbridge_pilot.py`中的生产适配能力已提取为`longbridge_source.py`，旧试运行命令与无调用审计脚本删除；不能为历史名称再复制一套生产实现。

## 路径与迁移纪律

## 代码与交付目录

开发工作树用于编辑和隔离验证。生产从运行根的 `releases/<sha>/` 加载代码、配置和解释器，交付根保留 `data/`、`dashboards/`、专题动态来源清单和 `.run_day/runs/`。交付根即使也是 Git 工作树，其 HEAD 也不能证明生产版本。见[运行手册](WATCHLIST_RUNTIME.md)。

正式数据路径统一由`src/common/paths.py`及各来源模块定义；新增跨项目消费不得依赖未版本化的可变目录，来源与价格口径由`config/observation_sources.yaml`等数据契约约束。数据路径整理不得改变正式指标口径或历史快照摘要。

V2.1 的固定入口是 `http://localhost:8765/`（`src/webapp/`，svc agent `local.aksignal.web` 管理）。服务每次请求都从 Registry 重新投影，不读取 `dashboards/index.html`。该文件与 `make dashboards-index` 仍保留为离线快照和观察池 delivery 的回执校验对象，不是 GitHub Pages 或报告托管目录。可见产品、入口、生成方式与数据依赖以 [`config/research_products.yaml`](../config/research_products.yaml) 为唯一权威，`make products-status` / `products-check` 只读查询/校验。宽基指数 updater 在重建 HTML/ZIP 后自动刷新，持仓看板导出后需手动刷新目录。运行手册见 [LOCAL_WEB_SERVICE.md](LOCAL_WEB_SERVICE.md)。

原始快照字节及摘要保留，迁移只重定位分区引用。九个活跃研究产品及其 Basket 等报告按各自入口复核，研究 Hub 单独重钉摘要。原统一日报已于 2026-12-18 退役，历史 outputs、回执与批次只读归档，不作为当前运行指针或入口。

统一日报的退役范围、外部依赖与共享资产保留清单见 [MARKET_FACTS_DAILY_RETIREMENT.md](MARKET_FACTS_DAILY_RETIREMENT.md)。

不要新增“第2版/最终版”重复模块；先明确所属职责。探索逻辑转生产时应删除临时入口，并把可复用能力放入正式模块。历史材料不是当前运行说明。
