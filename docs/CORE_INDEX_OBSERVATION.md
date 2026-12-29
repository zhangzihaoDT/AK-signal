# 核心宽基观察

2026-10-28。固定注册真源 `config/core_indices.yaml`，来源真源 `config/observation_sources.yaml` 的 `indices`。日报「01 市场环境」依次展示核心宽基、衍生品观察、风格参照、ETF 分类概览。ETF 分类概览按产品汇总，不作为独立大类资产基准。全部注册指数固定展示，不受 ETF 产品数量、成交额、活跃筛选、排名或 Top N 影响。

## 范围与身份

8 个宽基：沪深300、中证500、中证1000、创业板指、科创50、中证2000、中证全指、中证A500；风格参照为中证红利低波动指数（简称红利低波，H30269）。每项保留编制方、指数代码、供应商代码及日历路由；代码不与 ETF 或股票代码混为一个身份。

指数按注册逐项指定来源：7个已覆盖宽基使用长桥 OpenAPI / NoAdjust，中证2000（932000）与红利低波 H30269 使用中证指数官方网站价格指数行情，统一 `index_level`。不强制同一供应商，不自动跨来源回退或拼接，也不使用ETF价格替代。长桥在线逐批核验名称、代码和CNIX身份；中证官方逐条核验 indexCode/indexNameCn。静态接口缺失的交易所/币种元数据不追认为已验证，`identity_verified=false`、`price_basis_verified=false`；配置的 exchange 是源接口路由与日历映射，不表示指数编制方。

ashare-cycle 专题另有显式备份路径：操作者传入 `--tencent-fallback` 且已注册长桥宽基取数失败时，专题卡片可用腾讯 `newfqkline` 日线（`index_level`）补齐。腾讯行来源记录为 `tencent`，页面标注「腾讯备份」，原始响应、标准快照和 manifest 独立保存，并与同日中证官方专题行情重叠校验收盘。该路径不改变本页的固定来源注册、不进入日报核心指数链、不自动回退；未显式启用时仍按原来源失败即拒绝。

20261027 验证：7个长桥宽基及中证官方932000、H30269各243条近一年日线可用，指数9/9覆盖。长桥SDK对H30269.SH返回invalid symbol，静态信息为空；红利低波明确注册provider=csindex、provider_symbol=H30269。932000已核验官方代码、中文全称及简称，并固定注册为中证官方来源。详见 [来源测试](validation/CSINDEX_H30269_20261028.md)。

指数身份参考：

- [中证全指编制方案（000985）](https://oss-ch.csindex.com.cn/static/html/csindex/public/uploads/indices/detail/files/zh_CN/20231208175438-000985_Index_Methodology_cn.pdf)
- [中证A500证券编码（000510）](https://www.csisc.cn/zbscbzw/c100267/202409/f1a5ced63209459692b5541c6c278cbc.shtml)
- [中证2000官方单张（932000）](https://csi-web-dev.oss-cn-shanghai-finance-1-pub.aliyuncs.com/static/html/csindex/public/uploads/indices/detail/files/zh_CN/932000factsheet.pdf)
- [中证红利低波动编制方案（H30269）](https://oss-ch.csindex.com.cn/static/html/csindex/public/uploads/indices/detail/files/zh_CN/H30269_Index_Methodology_cn.pdf)

## 事实口径

规则 `core-index-facts-v3`，独立计算当日/5/20/60交易日价格指数收益和 MA20/MA60。收益为 `close[t]/close[t-n]-1`，机器值为小数；需要完整的 n+1 个日历交易日报价。价格指数收益不含分红再投资，不视为 ETF 收益或全收益。指数点位仅用于各自时间序列观察，不直接比较点位高低；不加入 ETF 或行业 RPS 横截面。

中证官方接口曾在 2025-11-23（周日）返回与 2025-11-24 交易日逐字段相同的行情。仅当验收确认原始回执中这两条记录除日期外完全相同，且日历确认前者是唯一非交易日报价、后者是交易日时，计算排除周日副本。原始回执与标准快照保持原样，事实行记录 `excluded_duplicate_source_date` 和 `duplicate_matching_session`。其他非交易日报价仍触发 `NON_SESSION_BARS`。

价格通道卡片读取同一批事实。MA1 展示相对昨收的当日涨跌幅，MA30、MA50、MA200 展示 `收盘价 / 对应均线 - 1`。各均线取对应数量的连续交易日收盘价算术平均，并独立记录窗口状态。

均线状态：收盘在 MA20/MA60 之上且两条均线较5交易日前均上升，为“均线上行”；同时在两条均线之下且均下降，为“均线下行”；其余有效状态为“均线交错”。需要65个连续交易日；数据不足显示“待数据完整”，不映射为弱势。

获取窗口统一为目标日前365个自然日至目标日。A500 的800日探索窗口有无效开盘价，未修复或认证该窗口；近一年窗口通过严格 OHLC 校验。已保存的早期失败批次保留在原始数据目录。这一观察模块不计算360日位置，不宣称近一年快照覆盖更长历史。

## 独立长历史回填

2026-11-23 已将中证500（000905）、中证1000（000852）和科创50（000688）的中证官方历史行情另存为独立数据集，最早可用日分别为：**2007-01-15、2014-10-17、2020-07-23**。数据文件的更早日期包含指数正式发布前的回溯记录；中证500另含 2004-12-31 基点记录（仅收盘价），科创50另含 2019-12-31 基点及发布前回溯数据，这些日期不作为对应指数的可用起点。

回填处理结果位于 `data/sources/csindex/processed/history/{000905,000852,000688}/official-20261123/`，原始分段响应及回执位于 `data/sources/csindex/raw/history/{000905,000852,000688}/official-20261123/`，质量审计位于 `data/sources/csindex/audits/history/{000905,000852,000688}/official-20261123/audit.json`。该长历史数据集独立于日报核心指数事实链；日报仍按本页所述365自然日窗口构建，不因回填而扩大或自动消费此历史数据。

带滚动市盈率的 CSV、Parquet 和质量审计使用 `official-20261123-pe-ttm` 版本，复用 `official-20261123` 的原始响应及请求回执。`pe_ttm` 直接取 `peg`，单位为倍，采用中证官方指数单张的计算用股本口径。沿用原回填的日期与 `pre_launch` 标记，源空值保留为空。中证500自 2011-06-28 开始有值，2012-09-04 起的已验收行情行均有值。中证1000和科创50自正式发布日起的已验收行情行均有值。

使用 `python -m scripts.audits.backfill_csi500 --index-code 000905 --end 2026-11-20 --run-id official-20261123 --include-pe-ttm` 可复建。将 `--index-code` 换为 `000852` 或 `000688` 即可复建对应指数。审计记录源批次、PE-TTM 覆盖和输出摘要。

各收益窗口独立验收；历史不足标记 `INSUFFICIENT_HISTORY`，报价缺口标记 `DATA_GAP`，不前填、不按行数跨缺口计算。目标日缺失、未收盘或源日期未验证时所有数值为空。真实末次源交易日可用于解释缺失，但不显示成目标日报价。交易日历复用有界独立规则模型，非交易所全历史认证。

## 构建、验收与发布

原 `make run-day` / `observation build` 已随统一日报退役；核心指数来源、质量门与快照数据能力保留。当前九产品由 [http://localhost:8765/](http://localhost:8765/) 本地 Web 服务给出入口；ashare-cycle 使用自己的专题快照，不读取日报产物。详见 [日报退役记录](MARKET_FACTS_DAILY_RETIREMENT.md)。

原始数据按供应商分别保存在 `data/sources/{longbridge,csindex}/raw/core_indices/runs/{trade_date}/{run_id}/`，包含逐指数不可变快照与manifest；`partitions/{trade_date}.json` 只指向该日取数批次。每份快照保留内容摘要，并以原始文件 SHA256 将抓取时间一起绑定至 manifest；manifest 绑定注册/来源/窗口签名。消费不依赖后续改变的分区指针。中证官方额外保存原始HTTP JSON及摘要；验收按字段名重新解析原始响应，确认与标准快照一致。成交量/金额单位未认证，保留原响应但不转换为已验证单位。AKShare是相同官方接口的适配器，不是第二个供应商；生产直连官方并按字段名解析，避免依赖JSON键顺序。

历史正式产物：`outputs/observation/core_indices_{date}.json/.parquet/.csv`（已随日报归档为只读证据）。JSON 仍保留输入回执、全部注册行、来源、价格依据、源日期、日历证据、各窗口状态和模块覆盖；历史验收证据不删除。

缺失映射或单指数取数失败只影响对应行，固定清单不会缩短。任一行未达到 AVAILABLE，模块标为 partial/unavailable，日报按现有规则发布 PARTIAL；显式 `--require-complete` 拒绝该批发布。普通调度可交付其他已验收事实，不自动反复补数。
