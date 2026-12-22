# 数据存储架构

业务来源取舍由 `config/decisions/`与`config/observation_sources.yaml`定义；工程模块见 `docs/PROJECT_STRUCTURE.md`。这里说明数据在哪、是什么、由谁读写。

## 资产保留与引用核查

- [产品登记](../config/research_products.yaml)有七个报告入口位于 `audits/`。观察池还读取其中的冻结样本、基准指标及公司行为证据。历史日期不能作为删除依据。
- 观察池的 `sources/etf_adjusted/v1.1/watchlist_daily_750k/latest` 指向已验收版本。保留父版本、来源捕获、回执、复核记录与回放依赖。Basket 的 `hub/basket_comparison.json` 引用交付根 `.run_day/runs/` 下的研究批次。
- 清理前逐项核对 Registry、实际读取代码、Manifest、指针及回退依赖。引用未查清时保留原位，禁止按目录整体归档 `audits/` 或 `.run_day/runs/`。

> 2026-12-18：统一 Market Facts 日报已退役。`outputs/observation` 等日报专用产物是只读历史证据，不再是当前写入目标；九个研究产品的数据入口见 `dashboards/index.html`。归档范围见 [日报退役记录](../docs/MARKET_FACTS_DAILY_RETIREMENT.md)。

```text
data/
├── sources/                         正式来源数据
│   ├── longbridge/
│   │   └── raw/
│   │       ├── daily/               每日原始快照、manifest、精确日期分区引用
│   │       ├── core_indices/        固定指数独立快照、身份取证、manifest与日期引用
│   │       └── baskets/             篮子研究独立close_only快照及manifest
│   ├── cffex/                      中金所官方衍生品来源
│   │   └── raw/daily/               按日期原始日CSV、manifest与日期分区
│   ├── csindex/                     中证官方指数来源
│   │   ├── raw/core_indices/        原始HTTP响应、标准快照、manifest与日期引用
│   │   ├── raw/history/             指数长历史回填原始响应与请求回执
│   │   ├── processed/history/       长历史回填 CSV/Parquet
│   │   └── audits/history/          长历史回填日期、质量与摘要审计
│   ├── tdx/
│   │   ├── raw/day/                 官方.day历史基座（1,318个文件）
│   │   ├── processed/               128行业价格表与独立收益/RPS
│   │   └── audits/                  增量获取、CRC/摘要、HTTP版本记录
│   └── etf_em_sina/                  ETF专用路由数据域
│       ├── raw/                     已有ETF供应商日线缓存，实际来源逐序列记录
│       ├── processed/               master/daily/signals/positions/manifests
│       ├── audits/                  来源诊断与获取审计
│       └── state/                   增量补数检查点
├── hub/                             Hub研究报告引用及摘要，不是行情
├── reference/                       证券参考清单
├── audits/                          活跃研究报告、生产基准与历史审计证据
└── legacy/                          旧股票/申万/研究数据，不是正式备用
    ├── raw/
    ├── processed/
    └── state/
```

长桥原始JSON含源日期、来源、价格依据和摘要，不是CSV加工结果。原统一日报在 `outputs/stock_metrics` 与 `outputs/observation` 的趋势/位置加工产物已随日报退役只读保留，不再写入；篮子加工结果仍在独立批次 outputs 中，data/hub 只保存引用。

ETF历史缓存含不同年代的东财/新浪路由，按单一ETF模块数据域保存，以真实元数据区分来源，不能为凑目录拆分或伪造旧来源。不同来源不得未经口径核对拼接同一序列。ETF raw是供应商日线缓存，并非原始HTTP响应。

TDX官方.day为原始数据基础，仅追加新交易记录；加工价格库与RPS可重建。不能将processed指标反写原始.day。重复历史修订明确报错，目标日不完整不生成正式行业横截面。

raw不可被计算或展示静默修改；processed保留输入版本/日期/来源。数据缺失应报错或标记不可用，不能从legacy目录偷偷补齐。旧审计与已发布研究可追溯，但其结论不代表当前业务规则。

中证500（000905）、中证1000（000852）和科创50（000688）的独立历史回填，最早可用日分别为 **2007-01-15**、**2014-10-17**、**2020-07-23**；文件中更早的回溯/基点记录不代表指数在该日期前已可用。该回填未接入原统一日报核心指数事实链，作为独立研究数据保留。详见 [核心指数观察](../docs/CORE_INDEX_OBSERVATION.md#独立长历史回填)。

新来源须增加独立来源目录及schema说明；不要新增含糊的temp/final/new2等目录。原始事实只留一份，派生物放processed或正式批次outputs；大体积试验结果按清理回执移出工作树。

## 宽基指数研究行情

`audits/index_history/<asset_version>/manifest.json` 登记研究窗口内各指数的价格文件、供应商、交易日历、覆盖质量和 SHA-256。文件引用相对于仓库根目录。已归档的 2026-12-03 宽基两年行情（交付根下的 `data/audits/index_history/broad-index-20261203-hpr-v1/manifest.json`，不随 Git 分发） 引用 5 份已有中证长历史，并登记 4 份补采行情。补采的原始响应在 `sources/{csindex,tencent}/raw/history/<指数代码>/<asset_version>/`，标准化收盘序列在对应的 `processed/history/`。CSV 的 `trade_date` 为交易日，`close` 为指数收盘点位，口径为价格指数。批次同时保存与专题卡片快照的重叠校验和 HPR 复算结果，供独立研究使用。

## ETF 分类维护数据

`reference/etf_classification/candidates/<run_id>/` 保存 Skill 候选、证据快照、输入摘要与审计；`publications/<version>.json` 保存发布回执。RunDay 不从候选生成分类，只读 `config/etf_classification_facts.json` 并锁定批次副本。不可变正式版本位于 `config/etf_classification_versions/`。证据不随每日行情重建，清理前检查 config 与历史批次引用。完整接口见 [ETF_CLASSIFICATION.md](../docs/ETF_CLASSIFICATION.md)。
