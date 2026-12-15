# ETF 75 万手观察池切换记录

更新：2026-12-15 · 75 万手样本版

## 正式发布

- 样本基准日：2026-11-20
- 纳入条件：当日成交量不少于 750,000 手
- 样本：317 只 ETF，其中相对原 100 万手池新增 59 只
- 正式状态目录：`data/sources/etf_adjusted/v1.1/watchlist_daily_750k/`
- 当前正式版本：`20261214-90ae599fe5f05de4`
- 当前看板：`latest/etf_volume_watch.html`
- 样本配置：`config/etf_volume_750k_lots_20261120.csv`

原 258 只样本及其历史版本仍保留在 `watchlist_daily/`，不改写或删除。75 万手样本使用独立状态目录，`dashboards/index.html` 指向新发布轨道。

## 发布验收

2026-12-14 收盘版本已通过正式发布和目录读回验收：

| 项目 | 结果 |
| --- | ---: |
| 固定样本 / 当日收盘 | 317 / 317 |
| 新浪收盘与自主复权锚点匹配 | 317 / 317 |
| MA30 / MA50 / MA200 / MA250 | 317 / 316 / 306 / 298 |
| HPR 可计算 | 317 / 317 |
| HPR 质量 | FULL 226、PARTIAL 82、GAPPED 9 |
| FAF 一级分类导航 | 7 类 |
| ashare-cycle 色块 | 45 只关注 ETF 映射 |

HPR 和均线由各自完整的前复权价格窗口计算；覆盖不足仍按数据质量状态展示，不补造价格。色块映射只改变展示，不改变 FAF 分类或核验状态。159680 按 FAF P2.01 保持在“多策略”Tab，同时以中证1000色块标注。

## 三处历史停牌证据更正

复核发现，原解析将“表决结果公告日上午 10:30 复牌”错误理解为停牌日当天 10:30。解析逻辑现在将停牌起始日绑定计票日，并将复牌日绑定发行人索引确认的表决结果公告日；公告正文明确日期时优先使用正文。只有代码身份、发行人索引、起止日期和复牌时间均能交叉对应时，才接受为全天停牌。

| ETF | 停牌区间 | 发行人停牌公告 | 发行人结果公告 |
| --- | --- | --- | --- |
| 159547.SZ | 2025-04-08 开市至 2025-04-09 10:30 | [CNINFO PDF](https://static.cninfo.com.cn/finalpage/2025-04-08/1223018552.PDF) · SHA-256 `ffc95fbe15bff8b4f0fdb2c5a7a854ea77e4abd68d4cc20573a8cd1ca149a94f` | [CNINFO PDF](https://static.cninfo.com.cn/finalpage/2025-04-09/1223029547.PDF) · SHA-256 `a859695921e944c29ebf9808ffdcb4f2397024992044a7753ac562c487c78665` |
| 159547.SZ | 2025-07-24 开市至 2025-07-25 10:30 | [CNINFO PDF](https://static.cninfo.com.cn/finalpage/2025-07-24/1224268210.PDF) · SHA-256 `9cdb3a129fc0e38b193f6c38abd34af19db4e0d66a9b1279474e00bb1f55d581` | [CNINFO PDF](https://static.cninfo.com.cn/finalpage/2025-07-25/1224281600.PDF) · SHA-256 `474cb811ba861679b71a8bf3394d6468d484476b3ade7e3eca65d552469f64c2` |
| 159552.SZ | 2025-04-23 开市至 2025-04-24 10:30 | [CNINFO PDF](https://static.cninfo.com.cn/finalpage/2025-04-23/1223210456.PDF) · SHA-256 `e52e1dc8e83e2310ab908ef5dbc22a8d83afb04229f6518f702daaa784454e86` | [CNINFO PDF](https://static.cninfo.com.cn/finalpage/2025-04-24/1223234316.PDF) · SHA-256 `73067354f1e279e025f9453aa71e521637e1fe99a9248009552d876bee98f0c5` |

以上文件原文、提取文本、来源 URL、SHA-256、交易日/时间及 CNINFO 绑定索引保存在：

`data/audits/etf_watchlist_price_store/v1.0/20261127-750k/actions/suspensions/`

用户提供的 Sohu、华夏基金报告及东方财富镜像也保存在同目录的 `supplemental/`，URL 与摘要登记于 `supplemental_sources.json`；发行人 CNINFO 公告作为停复牌事实的主证据。复核后的 317 只资产中，9 个证券存在由发行人文件确认的全天停牌历史缺口；原始行情文件未改写，缺失交易日未填充，HPR 仍如实标记 `GAPPED`。

## 复核产物与测试

- 317 只影子价格资产及质量回执：`data/sources/etf_adjusted/v1.1/watchlist/20261127-750k/p33a-watchlist-750k/`
- 扩展样本审计：`data/audits/etf_watchlist_price_store/v1.0/20261127-750k/`
- 交付版本：`data/sources/etf_adjusted/v1.1/watchlist_daily_750k/versions/20261214-90ae599fe5f05de4/`
- 停牌跨日解析测试：`tests/market_facts/test_etf_watchlist_evidence.py`

本次相关回归测试：61 passed。75 万手样本的 P2.01 分类规则未更改。
