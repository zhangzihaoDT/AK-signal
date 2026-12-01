# 本地研究看板

`index.html` 是本机看板入口页，不是 GitHub Pages 站点。它只链接本地已生成的报告，报告及其行情数据仍留在 `data/audits/` 或历史批次 `.run_day/runs/`，不复制到看板目录。卡片按报告的数据截止日降序排列；数据日相同再按页面生成时间排列。

## 打开

在浏览器中打开 `dashboards/index.html`，然后点击看板卡片。目录页使用相对文件链接，无需启动本地服务器或联网。

## 当前入口

| 卡片 | 链接来源 | 手动更新命令 |
|---|---|---|
| Market Facts 日报 | `outputs/observation/observation_<date>.html`，日期读取 `outputs/run_day/publication.json` | `make run-day`（日报当前暂停发布；显示最后一期） |
| Holdings Dashboard | `data/audits/holdings_dashboard/<最新日期>/holdings_daily.html` | 重建 Data App 并导出 HTML 后执行 `make dashboards-index`（构建步骤见 `data/audits/holdings_dashboard/<日期>/app/AGENTS.md`） |
| AZ 仓位观察 | `data/audits/az_position_watch/<最新日期>/az_position_watch.html` | `.venv/bin/python scripts/exploration/az_position_watch.py --snapshot data/audits/az_position_watch/YYYYMMDD/snapshot.json` |
| ashare-cycle | `data/audits/a_share_index_technical_analysis/csi500_price_channel.html` | `.venv/bin/python scripts/exploration/a_share_index_technical_analysis/updater.py` |
| 百万手 ETF 均线观察 | `dashboards/etf_volume_watch.html`，日期读取报告标题 | `.venv/bin/python -m scripts.exploration.etf_volume_watch --date YYYY-MM-DD` |
| Basket Compare V2 | 读取 `data/hub/basket_comparison.json` 的已登记指针，并校验报告/Manifest SHA-256 | `make basket-refresh START=YYYY-MM-DD END=YYYY-MM-DD`（或 `make basket` + 快照） |
| IC500 Full Trend | `data/audits/ic500_trend/ic500_trend_full.html`（离线内嵌 Plotly） | `.venv/bin/python scripts/exploration/ic500_trend_full.py --inline --output data/audits/ic500_trend/ic500_trend_full.html` |
| A-Shape V2 | `data/audits/a_shape_v2/official-*/a_shape_v2_report.html` | 重跑扫描后执行 `.venv/bin/python scripts/exploration/a_shape_v2_report.py` |

静态页面本身不能执行 shell 命令；你直接说“更新某个看板”即可，我会运行对应命令并执行 `make dashboards-index` 刷新目录。日报暂停发布期间，手动运行 `make run-day` 仍会发布新批次。

## 百万手 ETF 均线观察

[独立报告](etf_volume_watch.html) 使用固定的 258 只样本，按现价相对 MA200 的偏离率降序展示。表格仅展示代码、简称、现价、相对 MA30/50/200 的偏离值、2 年赔率和分类子类；审计字段保留在行情明细 CSV。HPR V1.4 使用 ETF 自身复权收盘价，历史不足两年的标的按可用区间计算并保留数据质量状态，不依赖 Benchmark Master 或 FAF 分类。缺少当日 V1.4 manifest 时显示不可用，不回退到看板使用的未复权行情；可用 `--hpr-manifest <manifest.json>` 指定 manifest，默认读取 `data/audits/historical_payoff_ratio/v1.4/<YYYYMMDD>/manifest.json`。追加 `--offline` 可用该日已保存的 ETF 行情快照重建。各交易日输入、明细和来源摘要保存在 `data/audits/etf_volume_watch/`。

## 刷新目录

```bash
make dashboards-index
```

该命令从现有产物刷新卡片的报告链接、数据日期和报告更新时间。日报发布暂停期间，目录仍可打开最后一期日报，但不会自动生成新批次。

缩略图为页面内嵌的示意 SVG，不包含真实持仓或成交信息。目录页不复制报告内容，也不包含任何远程部署配置。

AZ 仓位观察按交易日保存本地估值快照。更新时在新日期目录准备 `snapshot.json`，记录持股数量、长桥不复权收盘价、现金和对账金额，再生成报告并刷新目录。估值输入和报告留在本机忽略目录。
