# ETF 复权日线 V1.0 实盘数据验收

批次目标交易日为 2026-11-30。采集时为北京时间 2026-12-01 早间，12 月 1 日尚未收盘。批次保存在 `data/sources/etf_adjusted/v1.0/20261130/`，沿用仓库对本地行情归档的 Git 忽略规则。

## 来源审计

- 长桥通过 `static_info` 返回五个市场限定代码、名称、交易所和 CNY。行情通过 `history_candlesticks_by_date` 请求日线、常规场次及 `forward_adjust=true`。六个月左右一段，完整响应收到即存入 `raw/`。整段请求触发的连接器截断和一次限流响应亦保留。HPR 只读取 manifest 绑定的成功响应派生 CSV。长桥公司行为算法和历史时点版本均未独立核验。[长桥历史 K 线接口](https://open.longbridge.com/docs/quote/pull/history-candlestick)
- AKShare 1.18.62 的 `fund_etf_hist_em` 对东方财富日线分别传 `fqt=1/2/0` 表示前复权、后复权和未复权。在当前运行环境通过 AKShare 直连遇到 DNS 或连接中断。东方财富公开接口直连成功返回 520700 的前复权行情，代码、市场、窗口日期和 484 个收盘价全部与长桥一致。后复权和其他四只的直连对照请求未取得可用响应。[AKShare 东方财富 ETF 适配器源码](https://github.com/akfamily/akshare/blob/main/akshare/fund/fund_etf_em.py)
- 同版本的 `fund_etf_hist_sina` 入口没有复权参数，也未在实现中应用复权因子，因此未用于本次前复权供给。[AKShare 新浪 ETF 适配器源码](https://github.com/akfamily/akshare/blob/main/akshare/fund/fund_etf_sina.py)

## 520700 条数核验

上交所公告确认 520700 于 2024-10-14 上市。长桥首条行情同日，至 2026-11-30 共 519 条，东方财富窗口响应也报告 `dktotal=519`。以 2026-11-27 为目标日，2024-11-27 至 2026-11-27 正好有 486 个交易日，逐日齐全，HPR V1.4 输出 0.7641509434，质量为 `FULL`。先前响应的请求参数未随任务提供，复算证明该计数与这一窗口一致。以 2024-11-29 作短历史验收时，HPR 读入上市后全部 35 条有效记录，输出 1.8181818182，质量为 `PARTIAL`。这两次复算均使用本次采集版本。[520700 上市交易公告书](https://www.sse.com.cn/disclosure/fund/announcement/c/new/2024-10-09/520700_20241009_UOZA.pdf#page=6)

## 复跑和扩展

1. 对新批次先保存原始响应，再写 `capture.json`。以本批为模板逐项记录供应商代码、上市证据、日期范围、复权参数、保存时间和 SHA-256。获取历史时覆盖两年自然日窗口；上市较晚时至少覆盖上市日至目标日。
2. 从仓库根目录运行：

   ```bash
   batch=data/sources/etf_adjusted/v1.0/20261130
   .venv/bin/python -m scripts.validation.build_etf_adjusted_manifest "$batch"
   .venv/bin/python .agents/skills/historical-payoff-ratio/scripts/calculate.py \
     --manifest "$batch/manifest.json" --output "$batch/hpr.json"
   ```

3. 归档包含原始响应、身份回执、逐只前复权收盘价、日历、manifest、HPR 输出和 520700 专项审计。CSV 与日历的摘要记在 manifest。原始 OHLCV 保留在连接器响应中，标准化只验收收盘价。
4. 先扩展到分层样本，覆盖两年内上市、发生分红或份额折算及有停牌的 ETF，并验证限流下的失败重跑、分段覆盖和已落盘文件复用。全市场容量评估需确认账户月度标的额度，并实测东方财富备选源的稳定性和口径对照。批次仍是独立研究输入，未接入日报自动发布。

本批名义窗口从 2024-11-30（周六）起，首个预期交易日是 2024-12-02。五只在该窗口均为 484/484，缺失日期为空。V1.4 另按首条日期晚于名义起点给出 `GAPPED` 与 `MISSING_HISTORY_BEFORE_FIRST_OBSERVATION`，报告保留原引擎状态。
