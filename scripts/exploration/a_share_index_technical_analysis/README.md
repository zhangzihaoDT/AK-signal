# ashare-cycle

市场周期与价格空间研究。通过核心指数的均线偏离、价格轨道和 ETF 对照，判断市场处于什么位置。

用同一张离线 Plotly 页面查看中证500和中证1000的历史收盘走势、人工选定的价格轨道和关键时点，以及科创50、双创50自正式发布以来的收盘价走势。四张图默认都展示最新一年，可在各图内切换近1/3/5年或全历史。四张图的纵轴均为对数坐标，等长的纵向距离对应相同的百分比涨跌，便于跨年份比较；价格轨道仍按线性价格计算，在对数轴上会呈现轻微弯曲。悬停查看读数，完整工具栏保留缩放、平移、重置和下载等操作。为避免误触，默认关闭滚轮缩放、拖拽操作及双击复位。

## 独立 Data Refresh / Product Build（标准入口）

数据刷新与产品构建是两个独立命令，不再互相调用：

```bash
make ashare-cycle-refresh ASHARE_AS_OF=2026-12-18
make ashare-cycle-build
```

- **Data Refresh** 只刷新本专题 `sources.json` 覆盖的实际资产：5 个中证官方指数、2 个新浪未复权 ETF overlay、9 行核心宽基卡片和双创50专题卡片；不构建 HTML/ZIP、不刷新看板。需要延续既有显式腾讯备用时追加 `ASHARE_REFRESH_FLAGS=--tencent-fallback`。成功后才原子更新 `sources.json`，并写 `data/audits/a_share_index_technical_analysis/ashare_cycle_data_refresh_receipt.json`（最后一份验收回执）；任一步失败时旧 `sources.json` 和其引用的旧资产保留。
- **Product Build** 只读取已经验收的 `sources.json` 及其 `ashare_cycle_data_refresh_receipt.json`，校验 Manifest/回执哈希和每个输入摘要后，离线调用 `generate.py --manifest ... --package`；不访问外部行情源，也不调用 updater。输出 HTML、`ashare-cycle.zip` 与 `ashare_cycle_product_build_receipt.json` 先写到临时目录，成功后整体替换，失败时保留上一有效产物。
- 两个入口的稳定命令已登记在 [`config/research_products.yaml`](../../../config/research_products.yaml) 的 `csi500-price-channel` 记录中（`data_refresh`、`product_build`、`generation`）。`updater.py` 旧的合并命令仍保留兼容，但标准流程使用上面的两个独立入口。

## 打开图表

科创50图叠加华夏科创50ETF（588000.SH），双创50图叠加易方达科创创业ETF（159781.SZ）。左轴为指数点位，右轴为新浪未复权日收盘价（元），两侧纵轴均为对数坐标。ETF 使用 `sources.json` 中带 SHA-256 的独立专题快照，图下标明实际覆盖日期。

页首的「核心宽基观察」展示八个宽基指数，以及排在科创50之后的专题补充双创50（中证科创创业50指数，931643）。MA1 显示收盘价相对昨收的涨跌幅，MA20、MA40、MA120 显示收盘价相对对应均线的偏离百分比。MA30 / MA50 / MA200 由 `payoff.py` 在生成页面时用与赔率相同的、按摘要核对的收盘序列现算，结果随赔率写入专题包；任一日均线不足 120 个交易日时该格显示「—」。趋势状态基于 MA20 / MA60。页面标明卡片来源与交易日，各张图分别标明历史范围。重新生成时使用 `sources.json` 锁定的事实，解压专题包后重建则使用随包保存的事实快照。

各卡片显示 1 年赔率（HPR-1Y）和 2 年赔率（HPR-2Y），由共享 HPR 算子在页面生成时按卡片交易日计算。计算使用价格指数收盘点位，优先使用专题中证长历史，其余使用资产库与卡片行情。同源历史通过重叠日逐日核对后可续接，目标日收盘须与卡片一致。窗口覆盖不完整时显示「—」，悬停可查看可用值的来源和覆盖范围。专题 ZIP 随附与卡片快照绑定的赔率结果。

解压专题包后，在浏览器打开包内的 `csi500_price_channel.html`。在 AKsignal 中，图表及专题压缩包存放于 `data/audits/a_share_index_technical_analysis/`。

| 指数 | 收盘数据范围 | 上轨锚点 | 下轨锚点 |
| --- | --- | --- | --- |
| 中证500（000905） | 2007-01-15 起，截止日见 `sources.json` | 2010-11-10、2025-09-28 | 2010-07-05、2025-06-23 |
| 中证1000（000852） | 2014-10-17 起，截止日见 `sources.json` | 2019-04-04、2025-09-28 | 2018-10-18、2025-04-07 |

每条轨道按日期轴连接两个收盘点位，并用同一斜率延长至最后一个交易日；纵轴改为对数坐标不改变这一线性价格算法，只改变纵向投影。两张图的灰色中轨取当日上下轨的中点，延长线末端按整数点位标注。2025-09-28 是非交易日，两张图都使用本指数 2025-09-26 的收盘值作为该日期的上轨锚点。图中事件文字保留研究时的标注。

## 复现与继续研究

### 手动增量更新（旧合并入口，兼容保留）

在 AKsignal 根目录执行一次 updater，即可补齐至 T-1 并重建 HTML 和专题 ZIP。

```bash
.venv/bin/python scripts/exploration/a_share_index_technical_analysis/updater.py
```

T-1 按上海时间今天之前最近的交易日确定，使用项目 `XSHG` 有界交易日历。周末和节假日回溯至前一交易日，超出日历覆盖范围时报错。`--as-of YYYY-MM-DD` 可指定参考日期，目标为该日期之前最近的交易日。`--data-only` 只更新数据。

更新时按相同来源和规则生成独立专题快照，不读取 `outputs/` 或统一日报产物。专题快照保留来源回执，不切换任何发布指针。双创50使用同日中证官方价格指数，并保存原始行情及摘要。`--cards-only` 可单独补采当前专题日期的双创50卡片并重建 HTML 和 ZIP。

### 腾讯备用源补齐

长桥历史 K 线按自然月限制可查询标的数量。额度不足时，可显式启用专题备用源：

```bash
.venv/bin/python scripts/exploration/a_share_index_technical_analysis/updater.py --tencent-fallback
```

该参数只影响 ashare-cycle 页首核心宽基卡片：取数失败的 7 个长桥宽基改用腾讯 `newfqkline` 日线（`index_level`），中证2000和红利低波仍用中证官方。腾讯行在页面标注「腾讯备份」，`sources.json` 的 `core_cards.provenance` 记录「腾讯备份补齐」。原始响应、标准快照和 manifest 保存在 `data/sources/tencent/raw/core_indices/runs/{trade_date}/{run_id}/`，并与同日中证官方专题行情重叠校验收盘（当前覆盖 000300、000905、000852、000688）。该路径为专题内显式备用源，不自动回退；未加参数时仍按原来源失败即拒绝。MA200、交易日历或重叠校验不通过同样拒绝。

首次从 2026-11-20 行情及 `official-20261123-pe-ttm` 补充版本启动，此后从 `sources.json` 的最新截止日增量获取。每只指数请求新增区间并重叠一个已验收交易日，长期未更新时按最多365自然日拆分请求。最新范围已齐全时跳过取数。CSV 和 Parquet 同时包含行情和 `pe_ttm`，官方 `peg` 空值保留为空。

每次建立独立 `research-<目标日>-<批次标识>` 数据版本，原始响应、请求回执和质量审计仍位于 `data/sources/csindex/{raw,processed,audits}/history/<代码>/`。两只 ETF 用同一新浪未复权口径追加，验收交易日和重叠日收盘价。指数、ETF 和卡片数据通过验收后，原子更新 `sources.json` 中的路径、摘要、截止日和行数。目标日行情尚未到齐、交易日缺失或重叠历史变动均报错，失败候选保留用于排查。并发启动会报错提示已有 updater 运行。

数据发布后调用 `generate.py --package`。如果绘图阶段失败，数据已提交，可再次执行 updater 重建图表。更新范围由本目录 `sources.json` 确定，包含中证500、中证1000、沪深300、科创50和双创50。沪深300以 `official-20261124-pe-ttm` 为历史基座，自 2005-04-08 起纳入专题数据。双创50以 `official-20261126-pe-ttm` 为历史基座，图表从正式发布日 2021-06-01 开始。

### 历史基座与绘图

专题的取数入口是 AKsignal 的共享工具 `scripts/audits/backfill_csi500.py`。它按指数分批保存中证官方原始响应、请求回执、CSV、Parquet 和质量审计。已有匹配快照时，直接运行下方绘图命令即可。

需要重放本专题的取数批次时，从 AKsignal 根目录执行：

```bash
for code in 000905 000852; do
  .venv/bin/python -m scripts.audits.backfill_csi500 --index-code "$code" --end 2026-11-20 --run-id official-20261123 || break
done
```

回填工具复用已保存的请求回执，缺少回执时访问官方接口。上述命令重放初始基座批次；日后增量使用 updater。核对当前研究输入时以 `sources.json` 锁定的 SHA-256 为准。

在 AKsignal 根目录运行，使用已有的 Python 环境和中证官方长历史回填。

```bash
.venv/bin/python scripts/exploration/a_share_index_technical_analysis/generate.py --package
```

`generate.py` 保存锚点、连线规则和标注。若只需更新 HTML，可省略 `--package`。`sources.json` 记录各指数输入 CSV 的路径、范围、SHA-256 和来源审计路径。再生成图表时需要 AKsignal 内的绘图 CSV，离线查看图表只需 HTML。

从解压目录运行脚本时，可用 `--repo-root` 指定 AKsignal 根目录，用 `--output` 指定生成文件。该专题作为独立探索维护，使用独立回填快照。
