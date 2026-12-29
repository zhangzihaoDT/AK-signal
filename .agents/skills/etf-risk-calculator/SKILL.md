---
name: etf-risk-calculator
description: Input one A-share ETF code and return ETF Risk Profile V1.3 four core risks (MDD magnitude, DDR frequency, Longest Drawdown Duration / LDD time, fixed HPLR-40D loss frequency) from AKsignal's latest verified adjusted-close asset. Use for ETF风险计算器、输入ETF代码查风险画像、最大回撤、下跌交易日占比、最长回撤持续时间 LDD、40个交易日滚动持有亏损率 HPLR-40D。
---

# ETF Risk Calculator V1.3

## 1. 目标

输入一个六位 ETF 代码（可带 `.SH` / `.SZ` 后缀），读取 AKsignal 已验收的 ETF 复权收盘价资产，返回 [ETF Risk Profile V1.3](../etf-risk-profile/SKILL.md) 的四项核心风险指标：

| 编号 | 风险维度 | 指标 | 输出字段 |
|---|---|---|---|
| R01 | 风险幅度 Magnitude | 最大回撤幅度 MDD | `metrics.max_drawdown` |
| R04 | 风险频率 Frequency | 下跌交易日占比 DDR | `metrics.down_day_ratio` |
| R03 | 风险时间 Duration | 最长回撤持续时间 Longest Drawdown Duration（LDD） | `metrics.longest_drawdown_duration_trading_days` |
| R05 | 持有风险 Loss Frequency | 滚动持有亏损率 HPLR-40D | `metrics.rolling_holding_loss_ratio` |

**R05 固定为 40 个交易日滚动持有亏损率（HPLR-40D），不再暴露持有期限参数。** 原 R02 回撤时间占比（TUW）已移出核心指标体系。只做历史风险描述，不预测收益、不输出买卖或仓位指令。

## 2. 数据来源与边界

- 单只代码查询默认先调用只读 `check_coverage` 检查上市至最新目标日的完整历史：有覆盖需求的已验收候选时使用候选 Manifest（当前为 159611、159545）；否则使用已验收正式 `latest`。批量/全观察池计算仍读取正式 `latest`，不拼接多个隔离候选。
- 通过 `src.market_facts.etf_adjusted.read_watchlist_adjusted_batch` 校验 Manifest、公司行为证据摘要、日历、所选 ETF 价格 CSV 摘要及锚点后，再投影给共享算子 `src.common.indicators.risk_profile.scan`。
- 正式 `latest` 必须有 `release.json`，由 Market Facts 校验 `status=ACCEPTED`、`trade_date` 与 Manifest 一致，以及 `asset/manifest.json` 摘要与发布回执一致；不会因回执缺失而降级放行。
- `--asset-manifest` 不能绕过资产准入：正式版本仍校验 release；隔离候选必须有 `ACCEPTED / COMPLETE` 的 `acceptance_receipt.json`，并绑定 Manifest、价格文件和 evidence audit 摘要。应先使用 `check_coverage` 选出可信来源，再将返回的 Manifest 传入计算器。
- 单代码默认选择以完整上市历史为覆盖声明；若请求 `--full-history` 而没有已验收来源覆盖该范围，则报覆盖不足，不把部分正式资产描述为完整历史。普通 1/2 年窗口在没有全历史候选时仍可使用正式 `latest`，其窗口质量状态会反映可用覆盖。
- **不回退到未复权行情、其他来源或旧日期文件。** 代码不在当前资产内、复权口径不符或完整性校验失败时报错退出，不伪造结果。
- 计算口径沿用共享算子：只接受 `adjusted_etf_close`，不插值、不补价；不包含费用、税费、滑点、流动性或跟踪偏离。

## 3. 参数

| 参数 | 命令行 | 默认值 | 说明 |
|---|---|---|---|
| ETF 代码 | `--code` | 必填 | 六位代码，可带 `.SH`/`.SZ`；带后缀时核对 provider symbol |
| 目标日 | `--as-of` | 最新资产目标日 | ISO 日期；不得晚于最新资产 `completed_through`，可回算该版本资产内的历史交易日 |
| 观察窗口 | `--lookback-years` | `2` | 自然年回溯；`2`=近2年（默认），`1`=近1年 |
| 全部可用历史 | `--full-history` | 关闭 | 要求 Market Facts 验证上市日至目标日均有覆盖；不足时返回覆盖不足，不执行部分历史冒充全历史 |
| 资产 Manifest | `--asset-manifest` | `latest` | 显式指定复权资产 Manifest，用于离线复算或验证 |
| 输出文件 | `--output` | 标准输出 | 写入 JSON 文件；同时不回显 |

不再提供 `--holding-days` 或 manifest `holding_days` 参数；R05 固定 `HPLR-40D`。

默认 `lookback_years=2` 时，若窗口内历史完整，`data_quality_status` 为 `FULL`；窗口内上市的新 ETF 为 `PARTIAL`；资产采集起点晚于应有窗口为 `TRUNCATED`。显式指定 Manifest 时仍可对其最长可用历史计算，但须结合 `effective_window_start` 与实际覆盖天数理解其覆盖限制。

## 4. 调用

在 Skill 根目录执行：

```bash
python scripts/calculate.py --code 510300
python scripts/calculate.py --code 510300.SH --lookback-years 1
python scripts/calculate.py --code 159915 --as-of 2026-12-11 --output outputs/risk_159915.json
python scripts/calculate.py --code 588000 --full-history
.venv/bin/python -m unittest discover -s .agents/skills/etf-risk-calculator/tests -v
.venv/bin/python -m pytest tests/research/test_etf_risk_calculator.py -q
```

Python API：

```python
from src.research.etf_risk_calculator import calculate_etf, calculate_etfs

result = calculate_etf("510300", lookback_years=2)
profile_1y = calculate_etf("510300", lookback_years=1)
profile_listing = calculate_etf("510300", lookback_years=None)
all_2y = calculate_etfs(None, lookback_years=2)
```

页面入口：`http://localhost:8765/products/etf-risk-calculator/` → 「ETF 风险计算器」，支持在浏览器中切换 **近1年 / 近2年（默认）/ 全部可用历史** 三个统计窗口。

## 5. 输出

返回单条 JSON，字段与共享算子单条结果一致：`algorithm_version`、`profile_version`、`symbol`、`requested_as_of`、`as_of`、`window_mode`、`lookback_years`、`holding_period_trading_days`（固定 40）、`window_start/end`、`effective_window_start/end`、`n_observations`、`metrics`、`details`、`undefined_metrics`、`calculation_status`、`data_quality_status`、`data_quality_flags`、`warnings`。

另附 `asset_provenance`，包含 `calculator` / `calculator_version` / `operator_version` / `profile_version`、资产 Manifest 路径与 SHA-256、准入类型/状态/回执路径与摘要、发布版本、ETF 简称、provider symbol、候选质量、公司行为状态和价格文件摘要。

`metrics` 中比率为小数（`0.25` 表示 25%），R03 单位为交易日；`null` 表示未定义，不能当作 0。完整公式、边界和数据覆盖状态见 [ETF Risk Profile V1.3](../etf-risk-profile/SKILL.md) 与 [`docs/FINANCIAL_OPERATORS.md`](../../../docs/FINANCIAL_OPERATORS.md)。

## 6. 错误路径

- 非法代码：提示六位数字并可带 `.SH`/`.SZ`。
- 代码不在当前发布资产：明确报错，不切换到未复权行情或旧资产。
- 后缀与 Manifest provider symbol 不符：报错。
- `latest` 指针、发布回执、Manifest 摘要、公司行为证据、日历或价格文件校验失败：报错。
- `as_of` 晚于资产目标日：报错；目标日无收盘或历史不足时由共享算子返回 `STALE` / `INSUFFICIENT_HISTORY` 等显式状态。
- 传入旧参数 `holding_days`：共享算子显式拒绝。

## 7. 解释约束

所有指标均基于该 ETF 自身复权收盘价的历史样本。窗口长度（近1年 / 近2年 / 全部可用历史）、上市时间、复权方式和数据覆盖状态会改变结果。R03 的回撤事件从峰值日算到首次恢复日；窗口结束时仍未恢复的为右删失已知下限。R05 固定为 40 个交易日滚动持有亏损率（HPLR-40D），滚动窗口重叠，不是独立概率样本。不得仅依据本结果自动生成交易动作。
