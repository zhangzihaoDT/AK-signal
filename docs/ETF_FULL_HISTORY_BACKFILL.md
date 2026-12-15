# ETF Full History Backfill — 按需生产与验收

**状态：生产候选能力，默认不改正式 `latest`。** 输入任意有本地已核验身份与上市日证据的 A 股 ETF 代码，自动完成历史行情采集、官方披露证据核验、自主复权重建、隔离候选验收和覆盖检查。

实现已迁入唯一归属 `src/market_facts/etf_adjusted/`，原 `src/research/etf_full_history/` 已移除。架构与发布边界见 [ETF 复权行情资产与生命周期管理](ETF_ADJUSTED_ASSET_LIFECYCLE.md) 和 [ETF Adjusted Publishing Contract](ETF_ADJUSTED_PUBLISHING_CONTRACT.md)。

## 能力拆分与复用

| 生产能力 | 通用入口 | 说明 |
|---|---|---|
| 历史行情采集 | `sources.tencent.collect_tencent_history()` | 腾讯 raw/qfq 分页采集、字段校验、请求参数与 SHA-256 归档 |
| 复权差异扫描 | `sources.tencent.scan_adjustment_differences()` | 输出差异区间、候选事件边界与 `NO_EVENT_CANDIDATE / EVENT_CANDIDATE / INSUFFICIENT_DATA` |
| CNINFO/SSE 公告采集 | `corporate_actions.disclosures.collect_disclosures()` | 基金身份绑定、完整分页校验、候选公告 PDF/文本归档 |
| 公司行为识别 | `corporate_actions.recognition` / `terms` / `disclosures` | 现金分红、拆分/合并/折算、政策公告排除、年度报告交叉核验 |
| 年度报告核验 | `corporate_actions.annual_reports.verify_annual_reports()` | 自动发现必需年度报告，核验利润分配、份额变动勾稽与 11.8 重大事件 |
| 历史覆盖验证 | `lifecycle.backfill.run_backfill()` | 公告索引完整性 + 候选处置 + 年报核验 + raw/qfq 扫描合并为 coverage |
| 复权资产重建 | `lifecycle.backfill.run_backfill()` | `adjustment.adjust_affine` + `io.write_csv`，输出隔离候选 |
| 历史资产验收 | `lifecycle.backfill.run_backfill()` | 候选读回、旧资产重叠回归、raw/qfq 差异检查、`latest` 前后摘要不变检查 |

Market Facts 与 Financial Operators 保持独立：资产生成与验收不再调用 Risk Profile；研究应用需要风险指标时，从已验收只读资产显式组合调用 `src.common.indicators.risk_profile`。

## 调用

```bash
# 完整回填 + 证据核验 + 复权重建 + 隔离验收（不改 latest）
.venv/bin/python -m src.market_facts.etf_adjusted.lifecycle.cli run --code 159611

# 仅执行全历史 raw/qfq 一致性扫描
.venv/bin/python -m src.market_facts.etf_adjusted.lifecycle.cli scan --code 159611

# 离线重放已归档请求
.venv/bin/python -m src.market_facts.etf_adjusted.lifecycle.cli run --code 159611 --offline

# 指定外部年度报告 URL（可选，YEAR=https://URL，可重复）
.venv/bin/python -m src.market_facts.etf_adjusted.lifecycle.cli run --code 159611 \
  --annual-report 2024=https://example.com/2024_annual_report.pdf

# 公共数据覆盖检查（只读）与按需生产计划
.venv/bin/python -m src.market_facts.etf_adjusted.lifecycle.cli check-coverage \
  --code 159611 --start 2022-01-07 --end 2026-12-14
.venv/bin/python -m src.market_facts.etf_adjusted.lifecycle.cli ensure-coverage \
  --code 159611 --start 2022-01-07 --end 2026-12-14 --plan
```

`ensure-coverage` 不带 `--plan` 时只对声明需求的代码按需生产隔离候选；它不会隐式发布或切换正式 `latest`。读取接口不触发任何生产或发布。

旧入口 `scripts/validation/etf_risk_full_history_159611_pilot.py` 保留为 `159611` 兼容包装，内部调用同一 `run_backfill`。

## 输出

- 审计归档：`data/audits/etf_risk_full_history/<symbol>/<YYYYMMDD>/`
  - `tencent/`：完整 raw/qfq 原始响应、请求参数、摘要、`consistency.json`
  - `cninfo/`：公告索引分页、候选公告 PDF/文本、公告索引回执
  - `annual_reports/`：必要年度报告 PDF/文本、`verification.json`
  - `actions/`：`events.json`、`coverage.json`
  - `regression_against_latest.json`、`acceptance_receipt.json`
- 隔离候选资产：`data/sources/etf_adjusted/v1.1/full_history_candidates/<YYYYMMDD>/<code>/`
  - `manifest.json`、`prices/<provider_symbol>.adjusted.csv`、`sessions.csv`
  - `actions/events.json`、`actions/coverage.json`、`evidence_audit.json`、`acceptance_receipt.json`

## 质量门控

自动验收要求全部满足：

- raw/qfq 日期覆盖完整，目标交易日存在，`unexplained_missing_sessions = 0`；
- 公告索引完整，候选公告全部有处置结论，无 `UNRESOLVED`；
- 年度报告必需年份齐全，份额变动勾稽差异为 0，利润分配披露与公告事件不矛盾；
- actions coverage 起点覆盖至上市日或无法覆盖时 fail closed；
- 自主复权序列经只读 reader 读回校验；
- 复权收盘价与腾讯 qfq 在共同交易日按千分之一报价精度一致（`unexplained_adjustment_differences = 0`）；
- 与正式 `latest` 重叠的已有交易日逐字段回归 0 差异（若该代码已在 `latest` 中）；
- 正式 `latest` Manifest 前后 SHA-256 不变，候选只能停留在隔离目录。

## 当前边界

- 默认交易日历起点为本地已核验日历 `2015-01-05`；上市早于该日期的 ETF 需要补充更早的已核验交易日历后才可自动验收。
- 需要本地存在可核验的上市日期与身份证据；名册与上市证据都缺失时拒绝猜测。
- 同日现金与拆分/折算的联合事件需要人工提供已核验顺序，当前引擎遇到同日多事件会显式拒绝。
- 本能力只生成隔离候选与证据回执，不自动切换正式 `latest` 或发布看板；发布契约见 [ETF Adjusted Publishing Contract](ETF_ADJUSTED_PUBLISHING_CONTRACT.md)。
- 历史缺口清单仅作覆盖审计资料保留；不启动剩余 ETF 的专项全量扫描或采补，后续根据研究需求通过 `check_coverage / ensure_coverage` 按需生产。
