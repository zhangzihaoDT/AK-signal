---
name: etf-portfolio-risk-metrics
description: Calculate nine deterministic return and risk metrics for a weighted ETF portfolio from daily total-return price data, benchmarked against CSI 300 (HS300). Use for ETF组合收益、风险、夏普、索提诺、回撤、Calmar、β及相关系数计算。
---

# ETF Portfolio Risk Metrics V1.1

## 目标
对一篮子 ETF 的组合净值计算九个指标。只负责计算，不负责选股、投资建议、数据下载或自动配置资金。

## 输入契约
- `prices.csv`: 宽表，第一列 `date` (YYYY-MM-DD)，其余列为 ETF 代码和基准代码；价格须为同一计价货币、可比较的日频含分红再投资总回报价格/净值。默认基准 HS300 指沪深300指数（常见行情代码 000300.SH）。若输入价格指数，应明确它不含分红再投资；严格同口径比较应使用沪深300全收益指数序列，并核验供应商定义。
- `weights`: JSON 对象，代码到资金权重（小数），非负且总和为 1；0 权重不参与计算。
- `benchmark`: 默认 `HS300`，可覆盖为供应商对应列名。
- `rebalance`: 默认 `daily`（每日恢复目标权重）；`monthly`（月末观测日收盘恢复权重）；`buy_and_hold`（仅首次按目标权重配置）。忽略费用、税费及滑点。
- `annualization`: 默认 252；`risk_free_rate`、`target_return`: 年有效利率/目标收益率，默认 0。
- `start`, `end`: 可选，闭区间；首个共同价格日建仓为净值 1，不计此前收益。
- `missing`: 默认 `error`，发现显式缺失价格时停止；仅用户明确接受时使用 `intersection` 删除缺失日期，不填充或插值。

数据上游须检查市场交易日历、币种、汇率、复权/分红口径、供应商数据时效，以及跨市场收盘时差。单一交易日历中缺失整行日期无法仅凭价格表识别。交集模式可能产生多日收益，按252年化是近似；跨市场非同步收盘可能扭曲 Beta/相关性。

## 执行流程
1. 收集明确的 ETF 代码、权重及日期；如缺权重，只有用户允许才等权。缺历史数据则请求或从授权数据源获取，不编造数据。
2. 校验数据定义并输出同币种价格表；调用脚本，禁止 LLM 手算或改写结果。
3. 校验退出码、JSON schema、共同样本起止、缺失计数、未定义指标及警告。
4. 按九项指标输出组合结果；百分比字段乘100展示，比例/系数不乘100。`null` 表示未定义，不能当作0。
5. 如需比较多个组合，使用相同样本日历、货币、费用、再平衡、基准与年化参数。

## 计算口径
设组合净值 V0=1，r 为组合简单收益，b 为基准简单收益，N 为年化周期数，D 为实际日历天数，f=(1+rf)^(1/N)-1，m=(1+MAR)^(1/N)-1。

| 字段 | 定义 |
|---|---|
| total_return | VT/V0 - 1 |
| cagr | (VT/V0)^(365.25/D) - 1 |
| annualized_volatility | sample_std(r) × sqrt(N), ddof=1 |
| sharpe_ratio | mean(r-f) × N / annualized_volatility |
| sortino_ratio | mean(r-m) × N / sqrt(mean(min(r-m,0)^2) × N)，下行均方使用全部观测 |
| max_drawdown | min(Vt / cumulative_max(Vt) - 1)，负数或0，包含期初净值 |
| calmar_ratio | CAGR / abs(max_drawdown) |
| beta | sample_cov(r,b) / sample_var(b) |
| correlation | Pearson(r,b) |

每日再平衡 r_t = sum(w_i * r_i,t)。买入持有 V_t = sum(w_i * P_i,t/P_i,0)。月度按月末共同观测日收盘恢复初始目标权重。所有指标使用同一价格样本。最大回撤及两个基准系数不年化。分母为零或近零时返回 null；少于两个收益样本直接报错。

## 调用
在 Skill 根目录执行：

```bash
python scripts/calculate.py --prices examples/prices.csv \
  --weights examples/weights.json --benchmark HS300 \
  --rebalance daily --output result.json
```

实际使用时替换示例数据。示例仅为合成测试，不代表真实行情。依赖：Python 3.10+，pandas>=2.0，numpy>=1.24。

## 输出契约
标准 JSON：`schema_version`、`metrics`（九个固定字段）、`metadata`（权重、基准、再平衡、日期、样本数量、缺失、年化参数、警告、未定义字段）。输入错误非零退出，不产生伪造结果。所有收益率为小数，最大回撤为非正数。
