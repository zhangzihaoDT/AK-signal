# 本地研究看板

**V2.1 起主入口是 [`http://localhost:8765/`](../docs/LOCAL_WEB_SERVICE.md)，不是本目录的 `index.html`。** Web 服务每次请求都从 Research Product Registry 实时投影，不需要重建目录页。`index.html` 与 `make dashboards-index` 降级为离线快照和观察池 delivery 的首页校验对象，仅在无 Web 服务的环境下兜底。

`index.html` 不是 GitHub Pages 站点。它只链接本地已生成的报告，报告及其行情数据仍留在 `data/audits/` 或历史批次 `.run_day/runs/`，不复制到看板目录。卡片按报告的数据截止日降序排列；数据日相同再按页面生成时间排列。

Market Facts 统一日报已于 2026-12-18 退役，不再属于当前研究产品；历史证据见 [日报退役记录](../docs/MARKET_FACTS_DAILY_RETIREMENT.md)。

当前九张卡片、入口、生成命令和数据依赖的唯一权威是 [`config/research_products.yaml`](../config/research_products.yaml)；Agent 发现与状态查询见 [Research Product Registry](../docs/RESEARCH_PRODUCTS.md)。`update_catalog.py` 只从 Registry 与现有产物投影目录，不保存逐产品定义；下方表格是说明性快照，若与 Registry 不一致，以 Registry 为准。

## 打开

推荐：先确认 `svc status` 中 `aksignal` 为 running，然后在浏览器打开 <http://localhost:8765/>。离线兜底：直接打开 `dashboards/index.html`，它使用相对文件链接，无需本地服务器或联网，但数据日期须由 `make dashboards-index` 手动刷新。

## 当前入口

| 卡片 | 链接来源 | 手动更新命令 |
|---|---|---|
| Holdings Dashboard | `data/audits/holdings_dashboard/<最新日期>/holdings_daily.html` | 重建 Data App 并导出 HTML 后执行 `make dashboards-index`（构建步骤见 `data/audits/holdings_dashboard/<日期>/app/AGENTS.md`） |
| AZ 仓位观察 | `data/audits/az_position_watch/<最新日期>/az_position_watch.html` | `.venv/bin/python scripts/exploration/az_position_watch.py --snapshot data/audits/az_position_watch/YYYYMMDD/snapshot.json` |
| ashare-cycle | `data/audits/a_share_index_technical_analysis/csi500_price_channel.html` | `make ashare-cycle-refresh ASHARE_AS_OF=YYYY-MM-DD && make ashare-cycle-build` |
| 75万手 ETF 均线观察 | `data/sources/etf_adjusted/v1.1/watchlist_daily_750k/latest/etf_volume_watch.html`，首页按发布清单固定到对应版本，自动同步并读回验收 | `make watchlist-daily WATCHLIST_FLAGS="--date YYYY-MM-DD --publish"` |
| Basket Compare V2 | 读取 `data/hub/basket_comparison.json` 的已登记指针，并校验报告/Manifest SHA-256 | `make basket-refresh START=YYYY-MM-DD END=YYYY-MM-DD`（或 `make basket` + 快照） |
| IC500 Full Trend | `data/audits/ic500_trend/ic500_trend_full.html`（离线内嵌 Plotly） | `.venv/bin/python scripts/exploration/ic500_trend_full.py --inline --output data/audits/ic500_trend/ic500_trend_full.html` |
| A-Shape V2 | `data/audits/a_shape_v2/official-*/a_shape_v2_report.html` | 重跑扫描后执行 `.venv/bin/python scripts/exploration/a_shape_v2_report.py` |
| 新能源汽车产业观察 | `data/audits/new_energy_industry_watch/new_energy_industry_watch.html` | 仅手动刷新：`.venv/bin/python scripts/exploration/new_energy_industry_watch.py`（按最新已验收交易日获取各 ETF 全历史），再运行 `make dashboards-index`；不自动更新 |
| ETF 风险计算器 | `data/audits/etf_risk_calculator/etf_risk_calculator.html`，内嵌 317 只 ETF 的 ETF Risk Profile V1.3 静态快照（近1年 / 近2年 / 全部可用历史切换，四项核心风险，HPLR-40D）；若 `check_coverage` 选择已验收隔离候选，则该代码覆盖候选结果，其余使用正式 latest | `.venv/bin/python scripts/exploration/etf_risk_calculator_report.py && make dashboards-index`；或直接运行 `.venv/bin/python .agents/skills/etf-risk-calculator/scripts/calculate.py --code 510300` |

静态页面本身不能执行 shell 命令；你直接说“更新某个看板”即可，我会运行对应命令并执行 `make dashboards-index` 刷新目录。

ashare-cycle 的长桥历史 K 线额度不足时，可在数据刷新步骤显式设置 `ASHARE_REFRESH_FLAGS=--tencent-fallback`（`make ashare-cycle-refresh ASHARE_AS_OF=YYYY-MM-DD ASHARE_REFRESH_FLAGS=--tencent-fallback`），用腾讯同日指数补齐专题卡片；页面会标注「腾讯备份」，不影响专题数据源。数据刷新与离线产品构建现已拆为两个命令；旧的 `updater.py --tencent-fallback` 合并入口仍保留兼容。

## 75万手 ETF 均线观察

目录卡片固定到通过交付验收的不可变版本。观察池的实时发布指针见[最新已验收版本](../data/sources/etf_adjusted/v1.1/watchlist_daily_750k/latest/etf_volume_watch.html)，使用基准日 2026-11-20 成交量至少 75 万手的 317 只固定样本，按现价相对 MA200 的偏离率降序展示；表内增加“单日涨幅”及可交互排序。`ashare-cycle` 关注的核心指数 ETF 使用统一色块标注，增强型 ETF 仍按 FAF P2.01 归入“多策略”。“2年赔率”单元格内附有近 7 个交易日的滚动赔率迷你折线。折线基于本次发布的同一自主前复权历史回算，不代表历史发布时的点时值，逐点回执保留在 `hpr_7d.json`。看板主视图聚焦收盘覆盖、可排名数量与分类浏览；数据来源、价格口径、质量统计和审计材料单独放在同批次的 `audit.html`。行情明细 CSV 保留各均线（含 MA250）等字段。历史 MA 与 HPR 使用目标日观察池自主前复权候选，现价继续使用新浪不复权收盘，并校验现价与复权基准日价格一致。目标日缺少候选 Manifest、身份不全或价格缺失时停止更新，不回退到未复权历史行情。

更新入口为 `make watchlist-daily WATCHLIST_FLAGS="--date YYYY-MM-DD --publish"`，发布前复核 317 只腾讯/新浪收盘、候选 Manifest、锚点一致性和 HPR 质量。旧的 258 只发布版本保留在 `watchlist_daily/versions/`，不改写历史；新的 75 万手版本使用独立的 `watchlist_daily_750k/` 状态目录。

## ETF 风险计算器

离线静态页 `data/audits/etf_risk_calculator/etf_risk_calculator.html` 由 `.venv/bin/python scripts/exploration/etf_risk_calculator_report.py` 生成。页面内嵌当前观察池 ETF 在三个统计窗口下的 ETF Risk Profile V1.3 四项核心风险指标：风险幅度 R01 MDD、风险频率 R04 DDR、风险时间 R03 Longest Drawdown Duration（LDD）、持有风险 R05 HPLR-40D；原 R02 TUW 已移出核心指标体系。生成时只检查本地已有的隔离候选目录，通过 `check_coverage` 选择可信来源；仅当已验收隔离候选被选中时覆盖对应代码，其他 ETF 使用已验收正式 latest。页面按 ETF 标明来源 Manifest 与摘要，不触发联网采集或正式发布。支持在 **近1年 / 近2年（默认）/ 全部可用历史** 之间切换，输入六位代码查询、按代码或名称筛选全部样本、点击表格行切换，并展示数据覆盖状态（完整覆盖 / 上市不足 / 历史受限 / 行情缺失 / 尚未核验）、有效窗口、回撤峰谷和来源版本。R05 固定为 40 个交易日滚动持有亏损率（HPLR-40D），不提供持有期限参数。页面是静态快照，不联网也不执行 shell。更新数据后重跑生成脚本并执行 `make dashboards-index`；生成脚本同时写 `etf_risk_calculator_update_receipt.json`，记录输入资产/Manifest、算法版本、三个窗口的覆盖计数、生成时间与 HTML SHA-256。

## 刷新目录

```bash
make dashboards-index
```

该命令从 Registry 与现有产物刷新卡片的报告链接、数据日期和报告更新时间。只读查询用 `make products-status`，Registry 校验用 `make products-check`；两者不刷新数据、不写数据库、不切换资产指针。

缩略图为页面内嵌的示意 SVG，不包含真实持仓或成交信息。目录页不复制报告内容，也不包含任何远程部署配置。

AZ 仓位观察按交易日保存本地估值快照。更新时在新日期目录准备 `snapshot.json`，记录持股数量、长桥不复权收盘价、现金和对账金额，再生成报告并刷新目录。估值输入和报告留在本机忽略目录。未取得券商对账市值时，可按目标日收盘价与人民币中间价折算股票市值，并在 `snapshot.json` 写入 `reported_value_basis`；报告会标注为模型口径，不冒充券商对账。报告在行业拼图上方展示自 2026-11-27 起的股票市值折线，历史点按目标日中间价统一折算。
