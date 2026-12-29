# AKsignal V2.1.1 每日生产零 Git 变更验收

日期：2026-12-29（Asia/Shanghai） · 基线：`f5246e4`（v2.1.0） · 平台版本：`2.1.1`

**结论：通过。** 静态 `dashboards/` 目录退役，ETF delivery 改以发布面校验；每日 DSH
生产只写被 Git 忽略的 `data/` 状态，不再产生 Git 变更。未刷新行情、未切换数据资产或
产品 latest、未改 DSH 调度任务。

## 交付物

- 删除：`dashboards/index.html`、`dashboards/update_catalog.py`、`dashboards/README.md`、
  `dashboards/etf_volume_watch.html`；`Makefile` 的 `dashboards-index` 目标；Ruff 的
  `dashboards` 路径参数。
- [`src/research/etf_watchlist_delivery.py`](../../src/research/etf_watchlist_delivery.py)：
  新增 `verify_published(state, version)`（`latest` → `release.json` ACCEPTED →
  `etf_volume_watch.html` SHA-256 → 标题日期）；`complete` 不再取 catalog 锁/刷新首页，
  回执清理旧 `catalog_sha256` / `catalog_synced_at`，新增 `release_sha256`；`health` 以
  `delivery_verified` 取代 `catalog_synced`。
- [`src/research/etf_watchlist_scheduler.py`](../../src/research/etf_watchlist_scheduler.py)、
  [`src/research/etf_watchlist_daily.py`](../../src/research/etf_watchlist_daily.py)：已交付
  判定改用 `verify_published`；失败类 `CATALOG_SYNC` → `DELIVERY_VERIFY`（仍 2 分钟重试）；
  progress 阶段 `catalog` → `delivery`。
- [`src/common/watchlist_runtime.py`](../../src/common/watchlist_runtime.py)：
  `validate_delivery` 不再要求 `dashboards/` 或 `.catalog.lock`。
- `scripts/maintenance/runtime.py`：`EXPORT` 移除 `dashboards/update_catalog.py`；
  `scripts/exploration/a_share_index_technical_analysis/updater.py` 不再调用目录生成；
  `scripts/exploration/etf_volume_watch.py` 的主入口输出移到被忽略的
  `data/audits/etf_volume_watch_750k/<date>/etf_volume_watch.html` 并改用同目录链接；
  `scripts/exploration/az_position_watch.py` 的目录链接指向 `http://localhost:8765/`。
- `config/research_products.yaml`：移除两条 generation command 中的
  `&& make dashboards-index` / 后置目录刷新要求。
- 测试：新增 [`tests/research/test_etf_watchlist_delivery.py`](../../tests/research/test_etf_watchlist_delivery.py)（4 项）；
  删除只测 `update_catalog` 的 `tests/research/test_dashboard_catalog.py`；更新
  `tests/test_runtime_foundation.py`（移除 3 个 catalog 测试、适配 delivery 夹具与
  `verify_published` 的 report/release 数据）、`tests/research/test_product_registry.py`
  （Web 目录投影门禁）与 `tests/market_facts/test_daily_retirement_architecture.py`
  （静态目录已退役）。
- 文档：新增 [V2.1.1 决策记录](../../config/decisions/20261229-aksignal-v2.1.1-zero-git-daily-production.md)；
  V2.1 决策标注被取代；README / AGENTS / ARCHITECTURE / ARCHITECTURE_MAP /
  PROJECT_STRUCTURE / RESEARCH_PRODUCTS / LOCAL_WEB_SERVICE / WATCHLIST_RUNTIME /
  RELEASE 以及 config、scripts README 与 etf-risk-calculator Skill 同步。

## 交付契约变化

旧：`delivery.complete` 在 `dashboards/.catalog.lock` 内校验/刷新 `dashboards/index.html`
（排序、ETF 卡片链接、命令表、首页摘要），并把 `catalog_sha256` 写进回执。

新：`delivery.verify_published(state, version)` 校验 Web 服务实际解析的同一发布面：

| 检查 | 条件 |
|---|---|
| 版本位置 | `version.parent == state / "versions"`，`physical(version)` |
| 当前指针 | `state / "latest"` 是符号链接且 resolve 到该版本 |
| 回执状态 | `release.json` 的 `status == "ACCEPTED"`，`files["etf_volume_watch.html"]` 为字符串 |
| 报告完整性 | `etf_volume_watch.html` 存在，SHA-256 等于 `files` 登记值 |
| 报告日期 | `<title>75万手 ETF 均线观察 · <trade_date></title>` 与 release 一致 |

通过返回 `{report_sha256, release_sha256}`；`complete` 记录 `delivery_status: DELIVERED`、
`delivered_at`、`delivered_late` 等。失败时 daily 的 `failure_class = DELIVERY_VERIFY`。

## 验证结果

| 项 | 结果 |
|---|---|
| `make verify`（`.venv-verify`，含离线 socket 审计钩子） | 通过：lock / pip check / runtime / ruff / **831 passed, 17 subtests passed** |
| `.venv/bin/python -m pytest -q tests` | **831 passed, 17 subtests passed** |
| `ruff check src scripts tests` | All checks passed |
| `python -m scripts.maintenance.check_runtime` | Runtime imports and Parquet round trip OK |
| `python -m src.research.product_registry check` | Registry check OK: 9 products |
| `python -m src.research.etf_watchlist_daily --status`（只读，新代码） | `latest_version=20261228-b289a19aacd45817`, `delivery_verified=true`, `current_delivered=true`, `overdue=false`, quality=PASS, anchor_matches=317 |
| `dashboards/` 存在性 | 不存在；`Makefile` 无 `dashboards-index` 目标 |
| watchlist 三个模块源码 | 不含 `dashboards` 依赖字符串（有测试门禁） |
| `web /api/health` | 200，version 2.1.1，9 products |

### 零 Git 变更证明

- `tests/research/test_etf_watchlist_delivery.py::test_complete_records_release_checks_without_writing_tracked_files`
  在虚构的 delivery 根下放一个 `dashboards/index.html` 哨兵文件，调用 `delivery.complete`
  （`switched=True`）后确认：该文件未被改动，`state` 之外的文件集合与调用前完全相同；回执中
  没有 `catalog_sha256` / `catalog_synced_at`，出现 `release_sha256`。
- 代码写入面：watchlist daily 只写 `data/.../watchlist_daily_750k/`（`.gitignore` 的 `data/*`
  覆盖）下的 `versions/`、`delivery/`、`runs/`、`scheduler/`、`captures/`、`last_run.json`、
  `progress.json` 等；不再有 `dashboards/` 或任何 Git 跟踪路径的写入点。
- `tests/research/test_etf_watchlist_delivery.py::test_watchlist_production_has_no_static_dashboard_dependency`
  断言三个 watchlist 模块无 `dashboards` 字符串、Makefile 无 `dashboards-index`、目录不存在。

## 托管 runtime 切换

旧活动 runtime `7dd9e64` 的 delivery 仍会取 `dashboards/.catalog.lock`，目录删除后会失败，
因此必须把包含 V2.1.1 的 release 激活：

| 项 | 结果 |
|---|---|
| 候选 build | `02f64b14011091bbc6326b4329de74ee4eaf43f7`（`make runtime-build`），manifest `6b3c1c9c…`，built_at `2026-12-29T01:15:38+00:00` |
| `runtime-check` | 通过：`asset_version_at_check=20261228-b289a19aacd45817` |
| 空闲检查 | `scheduler/current.json` 为 `PUBLISHED`（08:44:34 结束，非 `RUNNING`）；无 `rollback.json`、无 open issues；无在途任务 |
| `runtime-activate` | 成功：activated_at `2026-12-29T01:15:58+00:00`，operation=activate，id `a323c4284d1543618ee119e331d502ee`；previous=`7dd9e64…`，保留回退档 |
| `current.json` | sha = `02f64b14011091bbc6326b4329de74ee4eaf43f7`，delivery = `/Users/zihao_/Documents/github/AKsignal` |
| 新 runtime 的只读 `--status` | `delivery_verified=true`, `current_delivered=true`, `overdue=false`, `latest_version=20261228-b289a19aacd45817` |
| 产品 latest | 未变（`20261228-b289a19aacd45817`），未切换资产或产品指针 |

- Web 服务读取 Registry 与 latest 指针，本次不改 `src/webapp` 代码；仍执行了
  `svc restart aksignal`，`/api/health` 返回 200（version 2.1.1，9 products）。
- 下一次 DSH 20:30 触发读取 `current.json`，会使用 `02f64b1` 的 `etf_watchlist_scheduler`。

## 复现

```bash
.venv/bin/python -m pytest -q tests/research/test_etf_watchlist_delivery.py
.venv/bin/python -m pytest -q tests
make verify
.venv/bin/python -m src.research.etf_watchlist_daily --status
git status --porcelain
```
