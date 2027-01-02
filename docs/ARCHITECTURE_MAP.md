# AKsignal Canonical Architecture Map

更新：2026-12-29 · **V2.1 本地 Web 服务：Market Facts 统一日报已退役，研究产品为中心。**

## 定位与边界

AKsignal = **Financial Data Assets & Research Platform**：Collection → Data Assets → Market Facts → Financial Operators → Research Products。

**统一 Market Facts 日报已于 2026-12-18 退役**，不再有 `make run-day` 每日总入口，不再恢复其 Runner、Scheduler、Hub 入口或 `outputs` 总发布模式。九个研究产品及数据资产仍在：

`AZ 仓位观察`、`75万手 ETF 均线观察`、`ETF 风险计算器`、`新能源汽车产业观察`、`ashare-cycle`、`Holdings Dashboard`、`IC500 Full Trend`、`A-Shape V2`、`Basket Compare V2`。

固定本地入口为 [`http://localhost:8765/`](http://localhost:8765/)：svc 管理的只读 Web 服务，按请求实时投影 Registry 与当前产物。V2.1.1 起静态 `dashboards/` 首页已退役删除。退役范围、共享资产与历史归档见 [MARKET_FACTS_DAILY_RETIREMENT.md](MARKET_FACTS_DAILY_RETIREMENT.md)。

九个活跃产品的稳定定义唯一归 [`config/research_products.yaml`](../config/research_products.yaml)；`src/research/product_registry.py` 只读校验并派生新鲜度。`src/webapp/` 的 Web 首页与 JSON API 在每次请求时由该 Registry 实时投影（`/`、`/api/products`、`/products/<id>/`）。实时数据日期和质量结果不写入 YAML，产品发现先读 [Research Product Registry](RESEARCH_PRODUCTS.md)，不要全仓扫描。

GridTrading 独立承担策略开发、回测、交易信号、账本与自动化；AKsignal 不生成交易动作，不将 GridTrading 策略运行体系重新引入。

## 数据资产与来源

先用 `make assets-list` 查询资产职责及直接消费者。用 `make assets-check` 离线检查定义，交付路径核对见[数据资产发现](DATA_ASSETS.md)。

| 数据族 | 来源 / 归属 | 当前边界 |
|---|---|---|
| ETF 复权行情 | Longbridge/Tencent raw → 公司行为证据（CNINFO/SSE/PDF）→ 自主前复权 | `src/market_facts/etf_adjusted/` 唯一归属；不可变版本、Manifest、验收回执、`latest`；当前正式观察池 317 只，见 `data/sources/etf_adjusted/v1.1/watchlist_daily_750k/` |
| ETF 旧行情 | 东方财富 / 新浪，经 AKShare 适配 | 保留该来源的记录和旧价格口径；`series_basis_status=legacy_unknown` 不追认 |
| 股票日线 | 长桥 OpenAPI / ForwardAdjust | `data/sources/longbridge/raw/daily/`、`src/market_facts/stock_daily.py`；供应商公司行为算法未独立认证，`price_basis_verified=false` |
| 核心指数 | 长桥 NoAdjust + 中证官方；研究长历史来自 CSIndex | `config/core_indices.yaml`、`data/sources/longbridge/raw/core_indices/`、`data/sources/csindex/` |
| 股指期货 | 中金所官方日行情 | `config/derivatives.yaml`、`data/sources/cffex/`；具体到期合约，不拼连续合约 |
| 行业 | 通达信官方 `.day`，128 个 TDX Research Industry | `data/sources/tdx/` 历史基座与 processed；SW2021 仅历史，不作为回退 |
| 参考/分类 | ETF 分类事实、FAF、研究篮子、观察池 cohort、交易日历 | `config/` 与 `data/reference/`；均显式版本化或带摘要 |
| 研究产物及证据 | `data/audits/`、`.run_day/runs/` | 活跃报告、生产基准及历史证据并存，按[引用与用途](../data/README.md)保留 |
| 历史/归档 | `data/legacy/`、已退役日报批次 | 只读保留，禁止用作新交易日结果 |

`/data` 大文件多数不入 Git；通过 Manifest、SHA-256、批次回执和本地状态保留可追溯性。来源契约真源仍为 [`config/observation_sources.yaml`](../config/observation_sources.yaml)。

## 计算层

- **Financial Operators**：`src/common/indicators/`，正式 stable 为 HPR V1.4.1 与 ETF Risk Profile V1.3（算法 1.3.0）；MA、RPS、Portfolio Risk 仍是 candidate，不冒充稳定公共 API。
- 数据质量、身份、日期、来源隔离、原子写与摘要校验仍属于 Market Facts 公共能力，不因日报退役删除。
- ETF adjusted 的 `check_coverage` / `ensure_coverage` 只读检查与隔离候选生产保留；候选不自动切换正式 `latest`。
- 公共 Stock position helpers 已从已退役的 `src/observation/cli.py` 迁到 `src/market_facts/position.py`，供 `market_facts.consume` 与数据层复用。

## 运行模型

- 数据资产按需刷新，各资产有自己的来源、Manifest 与版本指针；研究产品按需生成。**没有统一日报驱动**，产品不默认触发采集或修改数据资产。
- **V2.1 三方职责**：DSH 负责数据生产调度，svc 负责服务生命周期（`svc up/restart/logs aksignal`），AKsignal Web（`src/webapp/`）只读展示研究产品与数据资产。固定地址 `http://localhost:8765/`；服务每次请求重读 Registry，不写盘、不缓存、不采集、不切指针。见 [LOCAL_WEB_SERVICE.md](LOCAL_WEB_SERVICE.md)。
- 唯一按日定时生产的产品是 ETF 观察池：2026-12-31 用 `schedule_list` 只读核实五条 DSH 投递任务已 active，上海时间周一至周五 20:30、21:05、21:35、22:30，周二至周六 08:40。它们向同一会话投递，从 `current.json` 动态读取托管 SHA；有效窗口内每次真实投递只运行一次 `etf_watchlist_scheduler`，由 scheduler 判断交易日及执行条件，再按需调用同版本 daily。当前 runtime 为 2.2.0（`adefbeef`），错过 20:30 后后续槽位仍无法首次补跑；V2.2.1 候选等待另行授权激活，无需新建或修改 DSH 任务。原 LaunchAgent 已停用移除；非交易日不生产，迟到/窗口外不运行，不在任意唤醒时补跑，全槽位错过仍需人工。只读核验未验证实际投递。实际路径与权限见[运行手册](WATCHLIST_RUNTIME.md)。
- 观察池数据版本与产品目前由 daily 共同编排，`point_latest` 仍在研究层。资产归属及过渡实现见[发布契约](ETF_ADJUSTED_PUBLISHING_CONTRACT.md)。
- 其余产品：`ashare-cycle`、Basket Compare、ETF 风险计算器、新能源汽车观察、AZ、Holdings、IC500、A-Shape 均通过各自入口按需生成。
- 不再使用 `outputs` 作为九产品总入口。`outputs` 只作为最后日报批次的只读历史证据；Basket Compare 等其他产品仍有自己的指针/版本路径。
- V2.1.1：`dashboards/` 与 `make dashboards-index` 已删除；ETF delivery 改由 `delivery.verify_published` 校验 `latest` → release → `report_sha256`，回执只写被 Git 忽略的 `data/` 状态，每日生产零 Git 变更。
- 原日报的 `.run_day/runs/**` 不得整体归档：其中包含 Basket Compare 等研究资产；日报归档清单已显式排除这些目录。

## 当前位置

| 角色 | 保留 / 退役 |
|---|---|
| `src/market_facts/` 数据契约、来源适配、日历、核心指数、衍生品、ETF adjusted | 保留 |
| `src/common/indicators/` | 保留 |
| `src/etf_signal/` 数据源适配、主表、分类输入、历史回补 | 保留（具体旧行情口径不变） |
| `src/research/baskets/`、`src/research/etf_watchlist*`、`src/hub/baskets.py` | 保留 |
| `src/webapp/`（V2.1 只读本地 Web 服务）、`scripts/maintenance/aksignal_web_service.py`（svc 登记） | 新增 |
| `src/research/etf_bottom/`、`src/trend_engine/`、`src/selection/`、`src/etf_signal/indicators.py`、`src/market_facts/{stock_daily,group_activity,industry_observation,etf_observation}.py` | 保留代码/数据，是否有后续研究消费待确认；不再因日报自动刷新 |
| `src/observation/`、`src/daily_run.py`、`src/daily_scheduler.py`、`src/daily_schedule.py`、`src/daily_hub.py`、`src/hub/daily.py`、`src/market_snapshot.py`、`src/common/sleep_guard.py`、`src/common/warnings.py` | 已随日报退役；由归档清单和 Git 历史保留证据 |
| `dashboards/` 静态首页与 update_catalog | V2.1.1 退役删除（V2.1 时仍为离线快照） |

## 外部关系

- AKsignal watchlist 的每日触发由 DSH 自动化任务负责；原 watchlist LaunchAgent 与原主日报 LaunchAgent 均已停用移除，不重新启用。
- `mashang-hub` 代码中仍有 `aksignal-daily` / `aksignal-scheduler` 注册，见退役文档的跨仓清单；本阶段未修改工作区外项目，也未创建兼容入口。后续需由 Hub 侧按退役状态撤下。
- GridTrading 数据消费仍应走版本化 Data Serving Contract；当前现实是有限的研究脚本引用与文件路径耦合，不能据此新增产品级耦合。

## 规范入口

- [目录与职责](PROJECT_STRUCTURE.md)
- [数据存储架构](../data/README.md)
- [Financial Operators](FINANCIAL_OPERATORS.md)
- [Market Facts 日报退役记录](MARKET_FACTS_DAILY_RETIREMENT.md)
- [ETF 复权资产与发布契约](ETF_ADJUSTED_PUBLISHING_CONTRACT.md)
- [研究篮子](RESEARCH_BASKETS.md)
