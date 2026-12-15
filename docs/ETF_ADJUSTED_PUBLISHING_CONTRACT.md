# ETF Adjusted Data Asset Publishing Contract

**版本：1.0** · 适用资产：`etf_watchlist_adjusted_price`（`adjusted_etf_close` / `qfq` / CNY / close-only）。

本文区分两类发布，避免把行情数据资产发布与研究产品展示混为一层。

## 1. 两类发布

| 类型 | 回答的问题 | 唯一所有者 | 产出 | 不得做什么 |
|---|---|---|---|---|
| **Data Publishing（数据资产发布）** | 哪个经过验收的行情数据版本对下游可见、如何原子切换？ | `src/market_facts/etf_adjusted/`（发布实现目标路径 `publishing` / `lifecycle`） | 不可变资产版本、Manifest、证据摘要、候选验收回执、发布回执、正式 `latest` 指针 | 不渲染看板/报告、不计算产品指标、不允许研究代码修改数据内容 |
| **Product Publishing（产品发布）** | 基于哪个数据版本生成了什么研究/展示产品？ | 上层研究/观察层，如 `src/observation/`、`src/research/`、`dashboards/` | 日报、观察输出、HPR/Risk Profile 结果、看板、产品版本与交付回执 | 不自行复权、不改写数据文件、不切换数据资产 `latest`、不能绕过资产校验 |

依赖方向固定为：

```text
Data Publishing（数据资产版本 + latest 指针）
        │  只读消费（必须绑定 manifest 摘要）
        ▼
Product Publishing（指标 / HPR / Risk Profile / 看板 / 日报）
```

## 2. 数据资产契约

每个可发布/可读取的数据资产必须满足：

- **身份**：`dataset`、`pipeline_version`、`collection_version`、交易日 `as_of/completed_through`、代码/交易所、`listing_date` 与上市证据。
- **口径**：`series_mode=etf`、`price_basis=adjusted_etf_close`、`adjustment_method=qfq`、`anchor_date`、报价精度 `0.001`、舍入 `ROUND_HALF_UP`。
- **完整性**：交易日历与摘要、逐只价格 CSV 与摘要、公司行为事件/覆盖/证据审计摘要、原始行情与披露归档摘要。
- **质量**：显式 `quality_status`、`corporate_action_history_complete`、缺失与未决事项说明；未决证据必须 fail closed。
- **不可变**：每个版本目录一经验收不得原地修改；同一批次/路径重跑只能生成相同内容或明确拒绝；失败保留上一已发布版本。
- **发布回执**：记录目标交易日、数据版本、内容摘要、来源捕获摘要、验收状态与父版本；候选回执不等于发布回执。
- **只读读取**：读取 API 只验证显式路径/批次 Manifest 与文件摘要，不联网、不生产、不修复、不发布。

## 3. 发布门禁

Data Publishing 只有在以下条件全部满足时才可切换正式 `latest`：

1. 候选 Manifest、价格文件、事件、覆盖和证据审计全部通过 `src.market_facts.etf_adjusted` 只读读取器校验。
2. raw/qfq 一致性、公司行为证据、年度报告/份额勾稽、交易日覆盖、旧版本重叠回归均无未解释差异。
3. 版本文件清单与 SHA-256 回执完整；源捕获归档可通过摘要重放。
4. 显式发布动作（人工或受控调度）触发原子符号链接切换；读取、`run_backfill`、`scan`、`check_coverage`、`ensure_coverage` 均不得隐式发布。
5. 切换失败或校验失败时保留上一 `latest`，并记录失败回执。

Product Publishing 消费数据资产时必须：

- 固定具体数据版本路径或 `latest` 解析后的 Manifest 摘要；
- 在产品回执/看板/审计中记录数据 `manifest_sha256`、交易日与价格口径；
- 数据校验失败时产品失败或显式降级，不回退到其他日期/口径或自行修补价格。

## 4. 当前过渡状态（本轮不变更正式 latest）

本轮完成资产生命周期归位，但**不迁移实际观察池发布代码、不切换正式 `latest`**：

| 能力 | 当前实现 | 目标所有者 | 状态 |
|---|---|---|---|
| 资产读取/校验/覆盖/按需生产 | `src/market_facts/etf_adjusted/` | 同左 | 已归位 |
| 隔离候选生成/验收 | `lifecycle/backfill.py`、`ensure_coverage` | 同左 | 已归位，不发布 |
| 观察池版本构建与 `latest` 原子切换 | `src/research/etf_watchlist_daily.py` 中的 `finish_version / validate_release / point_latest` | `src/market_facts/etf_adjusted/` 发布模块 | 过渡保留，后续阶段迁移 |
| 观察池指标/HPR/看板渲染与交付回执 | `src/research/etf_watchlist_daily.py`、`src/research/etf_watchlist_hpr.py`、`dashboards/` | Product Publishing（研究/观察层） | 已属产品层；与数据发布解耦待后续拆分 |

因此当前 `src/research/etf_watchlist_daily.py` 仍同时包含 Data Publishing 与 Product Publishing 的过渡编排；后续拆分时只迁移数据版本/指针/回执部分，不把 HPR、均线、看板渲染等产品逻辑迁入 Market Facts。

## 5. 本轮验证约束

- 正式观察池 `latest` 与既有已验收版本文件摘要保持不变。
- `159611`、`159545` 归档离线重放产生相同候选价格与 Manifest 摘要；验收回执不再包含 Risk Profile 字段（Risk Profile 由上层研究应用按需计算）。
- 观察池归档离线重放业务输出（价格 CSV、事件/覆盖、指标、HPR）与既有验收版本一致。
