# AKsignal V2.2 P0 · 新浪原始响应诊断与 6 只抽样探测

2026-12-30 · 基线 `e5e1e3c`（V2.1.1）· 只读证据，不刷新生产

## 只读复查结果

用附件提供的只读脚本复查本机 `data/sources/etf_adjusted/v1.1/watchlist_daily_750k`
的 `runs/` 与 `captures/`，解码器为 akshare 1.18.62 / pandas 3.0.3。完整输出保存在
[`AKSIGNAL_V2_2_SINA_AUDIT_20261228_29.json`](AKSIGNAL_V2_2_SINA_AUDIT_20261228_29.json)；
脚本固化在 [`scripts/audits/etf_watchlist_sina_audit.py`](../../scripts/audits/etf_watchlist_sina_audit.py)。
`warnings` 为空，没有无法归属或失败的记录。

| 目标日 | 运行（上海时间） | 结果 | 全部来源请求 | 新浪记录 / 代码 | 新浪末次响应 | 解码后最大日期 |
|---|---|---|---:|---:|---|---|
| 2026-12-28 | 20:30:07 – 20:35:44，`9159a90b…` | FAILED / SOURCE_NOT_READY | 741 | 317 / 317，HTTP 200 全部 | 317 × `OLDER_THAN_TARGET` | 2026-12-25 |
| 2026-12-28 | 12-29 08:39:35 – 08:44:33，`29f4e247…` | PUBLISHED | 547 | 317 / 317，HTTP 200 全部 | 317 × `TARGET_PRESENT` | 2026-12-28 |
| 2026-12-29 | 20:30:09 – 20:35:52，`7426903d…` | FAILED / SOURCE_NOT_READY | 952 | 317 / 317，HTTP 200 全部 | 317 × `OLDER_THAN_TARGET` | 2026-12-28 |

- 12-28 首轮另有 `159530.SZ` 公告索引临时不可用；12-29 早间复验和 12-29 首轮均不再报告该临时错误。
- 12-28 晚与 12-29 早同一代码可比 317 只：`changed_body=317`、`old_to_target=317`；
  说明次晨同接口拿到了目标日，首轮确实只到上一交易日，不是运行版本或日期转换丢失。
- 12-28 首轮与 12-29 首轮都在新浪阶段就收到“HTTP 200、标识正确、结构可解码、仅到上一交易日”。
  按两晚证据，若冷启动改为 6 只抽样且全部命中“只到上一交易日”，首轮新浪请求量从
  317 降至 6（-98.1%，这是两晚样本上的预期收益，不外推为所有交易日承诺）。
  腾讯、公告在冷启动等待阶段也不应发生。
- 本次只对附件指定的 12-28、12-29 两个目标日做结论；更早目标日不在本报告范围内。

## P0 实现

- **分类**：`classify_sina_response` 输出 `TARGET_PRESENT`、`OLDER_THAN_TARGET`、
  `TARGET_GAP`、`EMPTY_ROWS`、`ENVELOPE_MISMATCH`、`DUPLICATE_TARGET`、
  `INVALID_CLOSE`、`INVALID_ROW`、`DECODE_OR_SCHEMA_*` 等独立原因；HTTP 429 / 5xx /
  连接异常与“只到上一交易日”不混用同一出口。
- **原始证据**：每次 Sina 请求仍写 `sina/raw/<code>-<sha>.js` 与逐次回执；回执新增
  `outcome`、`last_decoded_date`、`target_rows`、`response_bytes`、`http_headers`
  （ETag / Age / Last-Modified / Retry-After / Cache-Control / Date）与
  `retry_after_seconds`。HTTP 429 尊重数字 `Retry-After`；5xx 与网络错误可退避重试，
  但探测每只最多一次请求。
- **冷启动抽样**：`run_version` 在进入三源循环前，若没有任何合格目标日检查点，则
  `probe_sina_ready` 先探测 6 只（510300、588000、513330、159915、159530、159941）。
  每只最多请求一次，统一按 `--interval` 节流。6 只均为旧日期时记录
  `新浪抽查 0/6 · 等待`、抛 `ProbeWait`，不启动其余 311 只、腾讯或公告。
  连续等待按 `sina_probe/v1` 记录轮换一只沪市与一只深市样本，固定样本保留。
- **命中后续跑与缺口续采**：任一样本命中目标日即保留合格 parquet+回执，按原逻辑补齐
  其余 317 只；下一次触发发现已有合格目标日检查点时跳过探测，只补缺失/过期证据。
  离线回放、`--reuse-capture`、`--spot-capture` 不触发探测；原 317/317 质量门、
  腾讯、公告、自定义复权与发布检查未改。
- **429 中断优先**：探测中若出现 HTTP 429，即使此前已有样本命中，也记为
  `THROTTLED`（“新浪抽查 n/6 · 限流等待”），保留已命中的合格检查点并整体退出；
  `run_version` 只在 `PROCEED` 时进入全量采集，30 秒/后续 `Retry-After` 由调度门控处理。
- **可观测**：探测阶段写入 `progress.json` 的 `sina_probe` 阶段与 `probe` 摘要
  （panel / requested / ready / results）。失败结果附带 `failure_reason`（例如
  `SINA_PROBE_WAIT`）和逐来源 `diagnostics`，仍沿用既有 `SOURCE_NOT_READY` 重试分类。
- **只读审计脚本**：附件原件固化为 `scripts/audits/etf_watchlist_sina_audit.py`，
  继续只读 JSON 输出；本次未执行生产刷新、未联网补取、未改 DSH 或 `latest`。

## 回归

`tests/research/test_etf_watchlist_probe.py` 覆盖：

- 六只首轮面板与连续等待轮换；
- 旧日期、空行、目标缺口、重复行、坏收盘、结构异常、网络异常的独立分类；
- HTTP 429 的原始回执/响应头/`Retry-After` 保留，5xx 重试后成功；
- 0/6 等待不发全量采集，任一样本命中保留检查点并继续；
- 已有合格目标日检查点直接续采；`run_version` 探测等待时不调用腾讯/公告。

## 不在本 PR

调度槽位、DSH 条件补跑和看板进度属于 P1；按日批量行情、第二校验源与双版本看板属于 P2。
生产 `latest`、DSH 自动化任务、托管 runtime 均未修改。
