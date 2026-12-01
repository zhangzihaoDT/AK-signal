# ETF Adjusted Price Store — 公共研究行情资产（P2 初始接入）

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
