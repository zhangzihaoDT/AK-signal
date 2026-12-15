# ETF Adjusted Price Store — 公共研究行情资产（P2 初始接入）

> 当前架构更新：`src/market_facts/etf_adjusted` 已由单文件转为包结构并成为 ETF 复权行情公共数据资产与生命周期管理的唯一归属；既有读取 API 通过 `__init__.py` 兼容。采集、公司行为、自主复权、覆盖检查与按需生产见 [ETF 复权行情资产与生命周期管理](ETF_ADJUSTED_ASSET_LIFECYCLE.md)；Data Publishing 与 Product Publishing 边界见 [ETF Adjusted Publishing Contract](ETF_ADJUSTED_PUBLISHING_CONTRACT.md)。

## 定位

复用已验收的 V1.0 长桥前复权批次，不复制价格资产，不另建交易策略系统。
AKsignal 负责采集、数据资产、质量和供给；GridTrading 负责策略、回测、信号与执行。
此阶段只迁移 HPR 看板的默认读取入口。原 ETF 正式东方财富/新浪路由不变，MA 等消费者尚未切换。

## 当前文件契约

- 精确目标交易日：`data/sources/etf_adjusted/v1.0/YYYYMMDD/manifest.json`。
- 复用 `scripts.validation.build_etf_adjusted_manifest` 的原始响应归档、逐只 CSV 和日历。
- 使用 `src.market_facts.etf_adjusted` 的只读接口，拒绝日期错误、无效市场映射、重复代码、不符口径、文件缺失及摘要不一致。
- 本期仅 Longbridge ForwardAdjust / qfq / CNY / close-only，不作为未复权成交价或已独立认证的总回报数据。
- 复权算法和历史时点仍未认证；保留 manifest 原字段，不提高质量认证等级。
- 摘要是同批文件完整性检查，不等于独立签名或公司行为核验。
- 消费者不得自行补价、拼接其他口径或将旧日期数据标为当前日。

```python
from datetime import date
from pathlib import Path
from src.market_facts.etf_adjusted import (
    adjusted_manifest_path, read_adjusted_manifest, read_adjusted_closes,
)

target = date(2026, 11, 30)
path = adjusted_manifest_path(Path("."), target)
manifest = read_adjusted_manifest(path, target, {"520700"})
closes = read_adjusted_closes(path, target, "520700")
# 下游需依据 manifest 另行评估窗口、缺失、时点及复权限制。
```

看板自动使用当日公共资产，按样本投影，不因全市场 manifest 含其他 ETF 而失败。
未找到批次或没有样本交集时赔率不可用；旧研究 manifest 仅通过显式参数读取。
完整性失败不静默回退；显式旧 manifest 不代表通过公共资产完整性验收。

## 后续放行条件

1. 本地原始归档复跑：五只 2026-11-30 样本 HPR 数值不变且 484/484、FULL；保留 11-27 与短历史回归。
2. 分层验证新增上市、分红、折算、停牌以及实际 API 权限、限流、重试和恢复；不将未核验停牌自动排除。
3. 扩展冻结市场母集及逐只失败回执；避免同日重跑无版本地覆盖历史数据。建立快照版本及原子发布机制。
4. MA/Channel/Risk 逐项影子对照并审批来源口径；跨项目供给另行冻结 manifest、文件摘要及复权版本。
5. GridTrading 使用独立未复权执行价与公司行为输入，不以本研究 close-only 序列代替成交价。

当前 P2 只是可复用读取接口与 HPR 首个消费端接入，不宣称生产采集、全市场覆盖、统一 MA 或跨仓库迁移完成。

## P3 候选采集

P3.1/P3.2 使用独立的 V1.1 pilot run 目录；沿用 V1.0 Manifest 消费契约但不改变正式入口。详见 [P3 shadow pilot](validation/ETF_ADJUSTED_PRICE_PIPELINE_V1.1_PILOT.md)。

## 公司行为与自主复权研究

公司行为按标的和生效日独立建档，记录公告原文、每份现金或新旧份额比、覆盖窗口和质量状态。自主复权按明确锚点从未复权收盘价生成候选序列，同时归档计算规则、累计因子及现金偏移。V0.1 研究产物在独立审计批次，通过显式审计入口读取。详见 [Corporate Action Store V0.1](validation/ETF_CORPORATE_ACTION_STORE_V0.1.md) 和 [自主复权概念验证](validation/ETF_ADJUSTMENT_ENGINE_V0.1.md)。

## P3.3-A 观察池候选

P3.3-A 已通过 258 只冻结批次验收。新版本从归档公告分页和 PDF 原件复核公司行为台账，并以实际停复牌时段核验全天缺口。候选和新浪快照保存在本地数据归档，重放步骤见下文的看板口径修复报告。

258 只用户观察池 ETF 已独立完成身份冻结、公司行为取证、腾讯未复权日线回补、自主复权和参考交叉验证。候选 Manifest 位于 `data/sources/etf_adjusted/v1.1/watchlist/20261127/p33a-watchlist-02/`，证据与回执位于 `data/audits/etf_watchlist_price_store/v1.0/20261127/`。该批次只服务影子研究，不改变正式路由、HPR 公式或生产发布。详见 [Watchlist Adjusted Price Store V1.0](validation/ETF_WATCHLIST_PRICE_STORE_V1.0.md)。

百万手 ETF 均线观察看板已作为该候选的影子消费者：历史均线从统一的 watchlist adjusted reader 读取，现价仍来自目标日未复权收盘并核对锚点；缺少目标日资产时拒绝生成，绝不在看板层自行复权或静默降级。差异审计和回归结果见 [Dashboard Price Basis Repair](validation/ETF_WATCHLIST_DASHBOARD_PRICE_BASIS_REPAIR.md)。

## P3.3-B 全市场回补

全市场回补未完成。2026-11-27 冻结名册含 1,719 只 ETF，现有回执记录 76 只具备完整行情窗口。P3.3-A 独立验收，合并评审以观察池代码与数据契约为准。全市场覆盖和配额回执见 [P3.3 shadow backfill](validation/ETF_ADJUSTED_PRICE_PIPELINE_P3.3.md)。

## P3.4-A 观察池每日发布

258 只观察池通过 2026-12-01 的单日续跑与跨两日追赶验收。独立 `latest` 同时绑定复权资产、看板、HPR、指标和证据审计。北京时间 20:30 的确定性调度及两次条件补跑使用同一业务入口。假日、到期日历及质量失败按运行回执区分。跨项目 Data Serving Contract 留待 P4。详见 [观察池每日操作手册](validation/ETF_WATCHLIST_DAILY_V1.0.md)。
