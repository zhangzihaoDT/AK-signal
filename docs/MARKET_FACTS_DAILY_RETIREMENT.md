# Market Facts 统一日报退役记录

日期：2026-12-18（Asia/Shanghai） · 基线：`7b19687dd3a9e72ead49db292139a2ac9a8d9b23` · 分支：`codex/p2.1-market-facts-retirement`

**状态：已从活跃产品移除并退役。** 依用户确认，统一 Market Facts 日报不再恢复定时生产，也不再作为每日驱动模式。九个研究产品及其现有产物保留；当前入口为 [http://localhost:8765/](http://localhost:8765/)（V2.1.1 起 `dashboards/` 静态首页已退役；本文列出的 `dashboards/` 路径是当时历史状态）。

## 退役范围

- `dashboards/index.html`：移除 `market-facts-daily` 卡片和手动命令，保留九张研究产品卡片。
- `dashboards/update_catalog.py`：移除 `daily_entry()`、日报缩略图和文案，目录仍由 `make dashboards-index` 刷新。
- `Makefile`：移除 `run-day*`、`daily-scheduler-*`、`run-day-check`、`run-day-summary`、`stock-metrics` / `stock-metrics-online` 目标及 `RUN_DATE` / `RUN_FLAGS`。
- `src/main.py`：移除 `run-day`、`observation`、`final-check`、`run-day-check`、`run-summary` 路由；旧命令以非零退出码明确提示已退役。
- 退役模块：`src/daily_run.py`、`src/daily_scheduler.py`、`src/daily_schedule.py`、`src/daily_hub.py`、`src/hub/daily.py`、`src/market_snapshot.py`、`src/common/sleep_guard.py`、`src/common/warnings.py`、`src/observation/**`。
- 退役测试：`tests/daily_run/**`、`tests/observation/**`；位置 helper 的 4 个单元测试迁到 `tests/market_facts/test_position.py`。
- 归档配置：`config/observation_snapshots.json`、`config/observation_identity_issues.json` 移至 [归档配置](archive/market_facts_daily_retirement_20261218/config/)。
- 归档文档：`DAILY_INFORMATION_ARCHITECTURE.md`、`DAILY_GROUP_ATTENTION.md`、`DAILY_SCHEDULER.md`、`MASHANG_DAILY_HUB.md`、`MASHANG_DAILY_P0.md`、`MASHANG_DAILY_INTEGRATION_AUDIT.md`、`runday-review/` 和退役前的 `ARCHITECTURE_MAP` 副本移至 [归档文档](archive/market_facts_daily_retirement_20261218/documents/)。
- 历史运行证据：保留在 `.run_day`，由 [ARCHIVE_MANIFEST.json](archive/market_facts_daily_retirement_20261218/ARCHIVE_MANIFEST.json) 登记为只读归档；没有移动或删除文件。日报专用部分为 62 个 run 目录、35 个 checkpoint、70 个 scheduler 状态/日志文件；**17 个含 `outputs/research` 的 run 目录已排除，保留给 Basket Compare 等研究资产**。未整体处理 `.run_day/runs/**`。

## 公共 helper 迁移

原 `src/observation/cli.py` 的 `position_snapshot()`、`position_change()` 被 `src/market_facts/consume.py` 使用，已迁至 [src/market_facts/position.py](../src/market_facts/position.py)，原调用方改为共享导入。位置测试随之迁入 `tests/market_facts/test_position.py`。Market Facts 的质量规则与数据口径未改。

## ashare-cycle 解耦

- `updater.py` 的 `update_core_cards()` 不再寻找 `outputs/observation/core_indices_*.json`，始终按专题来源/规则生成独立专题快照。
- `update_dual_innovation_card()` 不再从最后日报猜测目标日期；仅由专题调用方显式传入目标日。
- `generate.py` 不再扫描 `outputs/`；缺少 `sources.json` 的 `core_cards` 时只用专题包内事实或留空，不回退日报产物。
- 当前 `sources.json` 仍锁定其 2026-12-04 专题快照；本次未刷新数据、未改产物日期或内容。九个研究产品链接及文件均保留有效。

## 外部依赖登记

已核查工作区外 `mashang-hub` 的代码级注册（非本分支实现范围）：

- `mashang-hub/worker/runtime/registry.mjs` 仍定义 `aksignal-scheduler`（调用 `src.daily_scheduler install/stop`）和 `aksignal-daily`（probe: `python -m src.daily_hub`；run: `python -m src.daily_schedule --manual-run`）。
- `mashang-hub/docs/aksignal-business-entry.md` 和 worker 测试仍描述 Daily 工作区/接口。
- 本机检查未发现运行中的 `mashang-hub` worker 进程、对应 LaunchAgent 或监听端口；**已部署 Hub 的实际状态仍为 UNVERIFIED**。
- **登记状态：retired（外部调用方待撤下）。** 本阶段不修改工作区外项目，也不为已退役入口新增兼容/代理。Hub 侧应单独发布移除这些操作、scheduler 控件和旧测试；保留 `aksignal-comparison-update` / `src.research.baskets.hub_update`。

## 共享资产保留清单（未删）

| 范围 | 保留项 | 原因 |
|---|---|---|
| 数据契约与来源适配 | `src/market_facts/{contract,calendar,core_indices,derivatives,longbridge_source,csindex_source,tencent_source,policy,consume,stock_daily,stock_universe,etf_observation,industry_observation,industry_quality,group_activity}.py`、`src/market_facts/etf_adjusted/**`、`src/etf_signal/{data_source,fetch_policy,etf_provenance,...}.py` | 九个产品共享，或属于 Market Facts 公共能力/独立研究价值；不因日报退役删除 |
| 公共算子 | `src/common/indicators/**`（HPR 1.4.1、Risk Profile 1.3.0；MA/RPS/Portfolio Risk 仍 candidate） | 保留既有算法、契约与版本治理 |
| 共享基础设施 | `src/common/paths.py`、`src/common/batch_release.py`（`atomic_json`/`fingerprint`/`now` 等）、`src/common/trading_calendar.py` | 被 `src/research/**`、`src/market_facts/**`、脚本与测试使用；不因日报退役删除 |
| 研究产品实现 | `src/research/etf_watchlist*`、`src/research/etf_watchlist_scheduler.py`、`src/research/etf_risk_calculator.py`、`src/research/baskets/**`、`src/research/etf_bottom/**`、`src/trend_engine/**`、`src/selection/**`、`src/hub/baskets.py` | 活跃产品或其保留的研究依赖；ETF 观察池调度和发布不变 |
| 数据资产与历史 | `data/sources/**`、`data/reference/**`、`data/audits/**`、`data/legacy/**`、`data/hub/basket_comparison.json`、258/317 只 ETF adjusted 版本与 `latest` | 现有产物、来源证据、历史数据；本阶段未刷新或切换 |
| 配置真源 | `config/observation_sources.yaml`、`core_indices.yaml`、`derivatives.yaml`、`market_calendars/**`、`a_share_calendar.json`、`research_*`、`selection_universe.yaml`、`etf_classification*`、`etf_volume_750k_lots_20261120.csv` 等 | 共享来源、身份、日历、研究定义；未删 |
| 目录/展示基础设施 | `dashboards/update_catalog.py`（已移除日报入口）、`dashboards/README.md`、九产品产物 | 服务当前研究产品入口 |

`data/legacy` 历史研究数据不删除、不充当正式回退。`src/market_facts`、公共算子及历史证据不因日报退役删除。

## 运行与调度现状

- `make run-day` 等旧入口已移除；不恢复 `com.aksignal.daily-scheduler`。
- 保留的 `make watchlist-daily` / `src/research/etf_watchlist_daily.py` 的日调度不变；本次未改观察池生产、`latest`、Manifest 或报告。
- 没有执行真实行情刷新、调度启动或生产资产发布。

## 验证

在本隔离工作树中运行：

- `pytest tests --collect-only`：686 项收集（原 876；日报和展示专属测试退休，位置测试迁移）。
- `pytest tests -q`：**686 passed, 17 subtests passed**。
- 架构门禁：`tests/common/test_indicators_architecture.py`、`tests/market_facts/test_etf_adjusted_architecture.py` 等保留测试通过；新增日报退役门禁测试检查无退役模块导入、无 `outputs/observation` 依赖、无日报目录入口。
- `dashboards/index.html` 的九张产品卡片链接全部有效；`market-facts-daily` 不再存在。
- 未改 ETF adjusted `latest` 及已有发布产物；未刷新数据。
