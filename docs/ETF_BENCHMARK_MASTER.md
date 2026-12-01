# ETF Benchmark Master 与 FAF V1.3 分类事实

首批为 2026-11-30 的独立候选快照。范围为冻结的 Longbridge 候选和百万手观察样本的证券去重并集。行情日期、产品证据核验日期和指数方法论版本分别记录。

| 资产 | 主键 | 内容 |
|---|---|---|
| ETF Master 关系层 | `symbol` | 单只产品的披露基准、原始指数代码、策略、来源及映射状态 |
| Benchmark Master | `benchmark_id` | 指数机构、官方代码与名称、方法论摘要及定位、底层资产、复核日期 |
| Benchmark FAF V1.3 | `benchmark_id + methodology_revision` | 一级类、二级类、功能标签及理由 |
| ETF Classification Facts | `symbol` | 独立继承结果、分类状态、基准 ID 和分类来源 |

指数身份用机构命名空间及官方代码。首批按指数编制方法族记录，适用于 FAF 分类继承。收益版本、币种和对冲口径不能从方法族推断，无法确定的收益版本保留未知。产品级原始基准名称及代码始终保留，含显式收益口径的原文需先核验证据再登记映射。

## 维护和消费

1. 在 `config/etf_benchmark/benchmark_master.json` 登记已检查的指数公司方法论、证据定位及版本。可登记正式中文、繁体和外文名称，简称及模糊名称留作查证线索。
2. 在 `benchmark_faf_v1.3.json` 对该方法论版本记录一次 FAF 分类。在 `product_overrides.json` 登记已核验的产品策略例外。被动跟踪才自动继承；增强、主动和策略不明的产品须有独立分类依据。增强产品报告的基准可能是业绩参照，事实来源字段区分其分类路径。
3. 用新快照为每只 ETF 导入已核验的跟踪关系。原始证据基准名称须与已登记名称精确匹配，已提供的指数代码须一致。仅凭证券名称或同一 FAF 类别无法证明跟踪关系。来源相互矛盾时，保留两条来源且暂停继承。
4. 重建为独立候选快照。输出清单含输入和四张表的 SHA-256。相同版本、相同内容可重跑，已有候选目录内容发生变化时使用新版本目录。

```bash
.venv/bin/python -m scripts.maintenance.build_etf_benchmark_master \
  --input data/reference/etf_faf/v1.3-candidate/20261130/metadata_snapshot.csv \
  --input data/audits/etf_volume_watch/20261127/etf_faf_input.csv \
  --as-of 2026-11-30 \
  --output data/reference/etf_benchmark/candidates/20261130-v1
```

关系状态 `missing_evidence` 表示没有可用的已核验证据，`missing_benchmark` 表示证据尚未确定基准，`index_not_registered` 表示已有产品披露但方法族还未登记，`conflict` 表示基准、代码、策略或ETF身份冲突。已连接但尚无适用产品策略裁决时，分类状态为 `strategy_review_required`。

首批仅构建独立资产。ETF 行情 Master、现有双维度发布、FAF 看板和 RunDay 继续消费各自已固定的输入。每批使用同一方法论版本，历史适用期需另行核验。

## Expansion V1 候选批次

2026-11-30。保留首批快照并以 `config/etf_benchmark/expansion_v1/` 构建单独批次。扩展配置的 `reverse_product_evidence.csv` 记录反向检索时取得的逐产品披露。扫描范围为首批候选与 2026-11-27 沪深交易所 ETF 名册的并集。按指数检索交易所和基金披露后，用名册校验反查新增产品。名称命中项只进入待核验队列。比如 520860.SH 披露的基准是中证港股通科技指数，不能关联到国证港股通科技指数。其证据见交易所披露的季度报告 <https://www.sse.com.cn/disclosure/fund/announcement/c/new/2026-01-22/520860_20260122_36V2.pdf>。

- **Benchmark Coverage** 以候选证券扣除已确认非目标产品为分母，已连接基准方法族的产品为分子。
- **Methodology Coverage** 以本轮重点方法族为分母，包括首批登记方法族及已有披露的待登记方法族，标普500的未注明收益口径和净总收益口径共用方法族。该指标用于审核已披露的补证范围。
- **Inheritance Rate** 以已关联的产品为分母，按被动跟踪关系继承指数 FAF 事实的产品为分子。
- **Classification Coverage** 与 Benchmark Coverage 使用相同分母，分子为已通过继承或独立策略裁决的产品。

159981.SZ 的招募说明书披露拟合指数代码 000201.ESCI，见申购赎回清单格式与标的指数章节 <https://static.cninfo.com.cn/finalpage/2025-09-25/1224678339.PDF>。现行指数编制正文尚未核验，保留待登记状态。上海期货交易所有色金属期货价格指数原件记录在扩展配置的 `methodology_source`，同时保留原件 SHA-256。

```bash
base=data/reference/etf_benchmark/candidates/20261130-v1
out=data/reference/etf_benchmark/candidates/20261130-expansion-v1
metadata=data/reference/etf_faf/v1.3-candidate/20261130/metadata_snapshot.csv
watch=data/audits/etf_volume_watch/20261127/etf_faf_input.csv
evidence=config/etf_benchmark/expansion_v1/reverse_product_evidence.csv

.venv/bin/python -m scripts.maintenance.build_etf_benchmark_master \
  --input "$metadata" --input "$watch" --input "$evidence" \
  --as-of 2026-11-30 --config-dir config/etf_benchmark/expansion_v1 --output "$out"

.venv/bin/python -m scripts.maintenance.audit_etf_benchmark_expansion \
  --snapshot "$out" --prior "$base" --metadata "$metadata" --evidence "$evidence" \
  --universe data/reference/etf_universe/longbridge_candidate_v1.0/longbridge_etf_candidates_1824.csv \
  --roster data/reference/etf_universe/20261127/roster.csv \
  --output data/reference/etf_benchmark/audits/20261130-expansion-v1
```

## Expansion V2 候选批次

V2 使用中证指数官网的挂钩产品清单、国证指数官网的相关产品分页及个别基金原始披露。接纳关系需要指数代码与公开接口请求一致、产品代码及交易所与冻结名册一致，并明确为普通 ETF 或增强 ETF。官方清单原始名称和收益版本随关系证据保留。增强 ETF 的策略结论逐证券落到 `product_overrides.json`。名称线索只进入任务队列。

公开清单快照保存在本批审计目录的 `provider_snapshots/`。新增指数方法论原件在 `methodology_documents/`，按指数列出来源和文件摘要。始终以已确认有效 ETF 计算主覆盖率，另报候选口径。Methodology Coverage 的分母包括已登记方法族，以及披露中已发现但尚未登记的独立基准。指数级贡献按对 V1 的新增确认证券计算。

```bash
root=data/reference/etf_benchmark
cfg=config/etf_benchmark/expansion_v2
audit_dir="$root/audits/20261130-expansion-v2"
snap="$root/candidates/20261130-expansion-v2"
roster=data/reference/etf_universe/20261127/roster.csv

.venv/bin/python -m scripts.maintenance.prepare_etf_benchmark_provider_evidence \
  --config "$cfg" --roster "$roster" --raw "$audit_dir/provider_snapshots/csi" \
  --cni-raw "$audit_dir/provider_snapshots/cni" --as-of 2026-11-30 --output "$audit_dir"

.venv/bin/python -m scripts.maintenance.build_etf_benchmark_master \
  --input data/reference/etf_faf/v1.3-candidate/20261130/metadata_snapshot.csv \
  --input data/audits/etf_volume_watch/20261127/etf_faf_input.csv \
  --input config/etf_benchmark/expansion_v1/reverse_product_evidence.csv \
  --input "$audit_dir/provider_tracking_evidence.csv" --input "$cfg/direct_product_evidence.csv" \
  --as-of 2026-11-30 --config-dir "$cfg" --output "$snap"

.venv/bin/python -m scripts.maintenance.audit_etf_benchmark_expansion_v2 \
  --snapshot "$snap" --prior "$root/candidates/20261130-expansion-v1" \
  --queue-path "$root/audits/20261130-expansion-v1/index_review_queue.csv" \
  --roster-path "$roster" --universe-path data/reference/etf_universe/longbridge_candidate_v1.0/longbridge_etf_candidates_1824.csv \
  --output "$audit_dir"
```
