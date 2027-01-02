# Changelog

## v2.2.1 — 2026-12-31 · Scheduler Catch-up（代码候选）

- 五个固定槽位 20:30、21:05、21:35、22:30、次自然日 08:40 均可首次执行从未开始的目标；
  周五错过后可在周六早晨补齐，已有失败仍走条件 Retry，已验收交付零行情退出。
- 自动首轮证据扩为全部槽位，新增回执 `attempt_kind=INITIAL/RETRY/MANUAL`；
  首次 Catch-up 失败写入真实状态并绑定 pending，后续保留冷却、Retry-After、重试上限与去重。
  保留 `NO_INITIAL_ATTEMPT` 阻断手动-only/残缺上下文，不绕过目标日、日历、锁、
  托管身份、回滚、复核或原 317/317 质量验收链。
- Web 只读进度在仍有有效槽位（含当前迟到窗口）时等待首次执行或重试；
  scheduler-only 失败也可展示下一检查时间。源码、锁文件及平台版本同步为 2.2.1。
- **首次执行门控修正（2027-01-02）**：五槽位统一检查同目标历史，20:30 不再绕过
  手动-only 失败、冷却/`Retry-After`、不可重试失败及仅存 current/last_run/无 slot 回执的
  残缺记录；只读进度共用证据判断。保留旧 pending 不阻挡新目标 20:30 与跨年次晨首次 Catch-up。
- 新增离线 Catch-up 回归，保留 PR #16 手动隔离回归；同步操作手册、运行手册与 Web 文档。
- **验证（2027-01-02 门控修正后）**：相关回归 182 passed（含新增 10 项）；
  完整 `make verify` 911 passed, 17 subtests passed，
  runtime 检查与 Ruff 通过；见 [V2.2.1 验收记录](docs/validation/AKSIGNAL_V2_2_1_SCHEDULER_CATCH_UP_20261231.md)。
- **调度事实修正（2026-12-31）**：`schedule_list` 只读核实五条定时投递任务均已存在且 active，
  上海时间周一至周五 20:30、21:05、21:35、22:30，周二至周六 08:40，均动态读取
  `current.json`；启用 V2.2.1 无需新建、修改或手动触发 DSH 任务。2027-01-02 只读复核
  当前托管 runtime 仍为 2.2.0（`adefbeef7fb63012f45e26effe94f3270786b65a`），
  错过 20:30 后后续槽位仍无法首次补跑；V2.2.1 未激活，切换须另行授权，实际投递未验证。
- 本候选不含 P2，不新增或修改 DSH 任务，不新增常驻服务，不合并 main、不部署、不切正式 latest、不真实采集。

## v2.2.0 — 2026-12-30 · 发布候选（P0 + P1）

本候选只包含 P0 与 P1，不含 P2 影子锚定校验/数据源迁移（P2 在独立分支，另行评审）。
本版合并代码不激活生产运行：`latest`、托管 runtime 与 DSH 任务未改动。

- **P0 原始响应诊断与 6 只抽样探测**：只读复查 12-28、12-29 两晚：首轮新浪 317 次
  HTTP 200 全部 `OLDER_THAN_TARGET`（最大日期分别 12-25、12-28）；次晨 317 次全部
  命中目标日。12-28 首轮 741 请求、12-29 首轮 952 请求。新增
  `classify_sina_response`（旧日期/目标缺口/空行/重复/身份/结构/收盘/HTTP/网络
  分类）、逐次回执响应头与日期诊断，以及 6 只（510300、588000、513330、159915、
  159530、159941）冷启动探测；0/6 只旧日期等待、不启动其余 311 只/腾讯/公告；
  有命中/已有合格检查点按缺口续采；连续等待轮换样本。**上线前修正**：探测中即使
  已有样本命中，只要遇到 HTTP 429 也记 `THROTTLED`、保留检查点并等待，只有
  `PROCEED` 才进入全量采集。
- **P1 DSH 有条件补跑**：`etf_watchlist_schedule` 固定 20:30、21:05、21:35、22:30、
  次自然日 08:40 槽位（10 分钟迟到窗口，周五→周六末次）；scheduler 以
  `pending.target`、首轮已开始、上次回执、槽位去重、冷却/`Retry-After`、重试上限、
  人工复核、回滚暂停与最新交付校验门控每次投递。**上线前修正**：30 分钟冷却锚定槽位
  `scheduled_at`，消除 21:05/21:35 的秒级跳过；新增显式授权
  `etf_watchlist_scheduler --manual --date <目标日>`，手动补跑不受固定窗口/冷却限制，
  仍保留目标日、运行锁、托管身份、回滚/复核与发布保护。
- **只读进度**：新增 `etf_watchlist_progress`，Web 目录摘要与
  `/api/products/etf-volume-watch/progress` 展示正式数据日、目标、抽查、下次检查/
  待人工处理；不采集、不写盘、不切版本。
- **PR #16 复核回归修正**：Web 进度用解析后的真实版本路径调用
  `delivery.verify_published`（保留摘要/标题校验）；跨日手动补跑后用该目标自己的
  回执恢复自动重试上下文；`_initial_started` 排除 `attempt.manual`，手动任务不能
  充当 20:30 自动首轮证据。将三个附件回归测试纳入正式测试集
  `tests/research/test_watchlist_rc16_regressions.py`（修正前 3 failed、修正后 3 passed）。
- **P2 不在本候选**：锚定收盘影子校验、TuShare/TDX/东财预览及双版本影子看板保留在
  独立分支，不随 V2.2.0 发布，也不进行数据源迁移。
- **验证**：`ruff check src scripts tests` 通过；离线全量 869 passed, 17 subtests passed。
  最终发布候选由 `V2.2.0` 发布候选分支的 PR 触发完整远端 CI，验收见
  `docs/validation/AKSIGNAL_V2_2_0_PRERELEASE_ACCEPTANCE_20261230.md`。

## v2.1.1 — 2026-12-29 · 每日生产零 Git 变更

V2.1.1 退役静态 `dashboards/` 目录，并解除 ETF delivery 对首页的校验依赖：每日数据生产只写被 Git 忽略的 `data/` 状态，不再产生 Git 变更。

- **退役静态目录**：删除 `dashboards/index.html`、`dashboards/update_catalog.py`、`dashboards/README.md`、`dashboards/etf_volume_watch.html` 与 `make dashboards-index`。固定入口只有 `http://localhost:8765/`，Registry 实时投影继续提供九产品目录。
- **delivery 校验发布面而非首页**：新增 `delivery.verify_published(state, version)`，检查 `latest` 指向该版本、`release.json` 为 `ACCEPTED`、`etf_volume_watch.html` 摘要等于 `release.files` 登记值且标题日期一致，返回 `report_sha256` / `release_sha256`。`delivery.complete` 不再取 catalog 锁或刷新 index；回执清理旧 `catalog_sha256` / `catalog_synced_at`。`health` 的 `catalog_synced` 改为 `delivery_verified`。
- **scheduler / daily**：已交付判定改用 `delivery.verify_published`；失败类 `CATALOG_SYNC` 改名 `DELIVERY_VERIFY`（仍 2 分钟重试）；progress 阶段 `catalog` → `delivery`。
- **运行时与周边**：`validate_delivery` 不再要求 `dashboards/` 或 `.catalog.lock`；runtime `EXPORT` 移除 update_catalog.py；ashare updater 不再调用目录生成；legacy `etf_volume_watch` 脚本的输出移到被忽略的 `data/audits/etf_volume_watch_750k/<date>/` 并改用同目录链接；Registry 中涉及 `make dashboards-index` 的 generation command 同步清理。
- **文档**：新增[决策记录](config/decisions/20261229-aksignal-v2.1.1-zero-git-daily-production.md)与[验收](docs/validation/AKSIGNAL_V2_1_1_ZERO_GIT_DAILY_20261229.md)，V2.1 决议中“保留静态首页”的条目标记为被 V2.1.1 取代；同步 README / AGENTS / ARCHITECTURE* / PROJECT_STRUCTURE / RESEARCH_PRODUCTS / LOCAL_WEB_SERVICE / WATCHLIST_RUNTIME / RELEASE 及相关 README、Skill。
- **验证**：新增 `tests/research/test_etf_watchlist_delivery.py`（verify_published 的 latest/摘要/标题校验、complete 不写 tracked 文件、health 的 `delivery_verified`），更新 runtime foundation 测试；`make verify` 通过（831 passed, 17 subtests passed）。平台版本 `2.1.1`。

## v2.1.0 — 2026-12-29 · 本地 Web 服务

AKsignal 从“每日重建静态 index.html”升级为固定地址的只读本地 Web 服务。数据生产调度仍归 DSH，服务生命周期归 svc，AKsignal 负责研究产品与数据资产。

- **固定入口**：<http://localhost:8765/>。`src/webapp/` 每次请求都从 `config/research_products.yaml` 读取稳定定义，并调用 `src.research.product_registry` 从真实证据派生新鲜度；DSH 切换 `latest` 后下一次刷新即可见，不需要 `make dashboards-index`，也不需要重启服务。
- **只读 Web 层**：标准库 `ThreadingHTTPServer`。`/` 目录；`/api/health`、`/api/products`、`/api/products/<id>`；`/products/<id>/` 提供 Registry 当前解析到的产物，并允许读取该产物同目录的附属文件（`audit.html`、CSV、PNG 等）。默认只绑定 `127.0.0.1`，校验 `Host`，只接受 `GET`/`HEAD`，拒绝目录穿越，全部 `Cache-Control: no-store`。不采集、不写盘、不切换指针。
- **服务生命周期归 svc**：新增 `scripts/maintenance/aksignal_web_service.py`，写入 `~/.config/svc/services.toml` 的 `[services.aksignal]`（agent，label `local.aksignal.web`，port 8765，health `/api/health`，groups `["work"]`）及 LaunchAgent plist；plist 经 `aksignal_web_runner.sh` 用交付根 `.venv` 解释器启动（避免 launchd 解析 symlink 丢失 venv）。已在本机 `svc enable aksignal` 并验证 `svc restart` / `down` / `up` 后 `/api/health` 返回 200。没有新增调度器。
- **DSH 调度不变**：ETF 观察池仍由原 DSH 自动化任务每交易日 20:30 触发一次同版本 `etf_watchlist_scheduler`；采集、验收、发布及 `latest` 语义均未改。
- **旧静态目录保留**（已在 v2.1.1 退役）：`dashboards/index.html` 与 `make dashboards-index` 曾是离线快照和观察池 delivery 的首页校验对象；Web 首页不读取它，不再是浏览最新状态的必经步骤。
- **文档**：新增 [本地 Web 服务](docs/LOCAL_WEB_SERVICE.md) 与[决策记录](config/decisions/20261229-aksignal-v2.1-local-web-service.md)；README、AGENTS、ARCHITECTURE、ARCHITECTURE_MAP、PROJECT_STRUCTURE、RESEARCH_PRODUCTS、dashboards/README 同步入口表述。平台版本 `2.1.0`（`VERSION` / `pyproject.toml` / `uv.lock`）。
- **验证**：`tests/webapp/test_webapp.py` 覆盖 Registry 投影、产物变化后无需重启即可见、产物与附属文件、Host/方法/目录穿越门禁、健康检查与 HTML 转义；`svc` 托管下 `/api/health`=200、`/` 与 `/products/etf-volume-watch/` 返回 200。

## v2.0.1 — 2026-12-26

ETF 观察池的每日触发从 macOS LaunchAgent 改由 DSH 自动化任务承担。

- **定时触发**：DSH 自动化任务「AKsignal ETF 观察池每日更新」在 Asia/Shanghai 的周一至周五 20:30 投递到创建它的会话。只有交易日且按时（计划时刻后 10 分钟内）的投递才通过当前托管 runtime 运行一次 `etf_watchlist_scheduler` 单次 poll，再由同版本 `etf_watchlist_daily` 完成采集、验收、发布与首页同步。不再每 30 秒轮询，也不再唤醒后自动补跑。
- **错过窗口**：合盖休眠等导致迟到的投递只提示未更新成功并列出当前 latest 与数据日，不采集、不发布、不重试；用户在本会话明确说「重跑 ETF 观察池」后才人工复跑一次。
- **停用 LaunchAgent**：`com.aksignal.etf-watchlist-daily` 已 bootout + disable，plist 已删除，svc 清单的 `aksignal-etf` 条目已移除；托管 runtime 的激活版本与产品 latest 未变，历史调度回执保留。
- **文档**：[运行手册](docs/WATCHLIST_RUNTIME.md)、[架构图](docs/ARCHITECTURE_MAP.md)、README、AGENTS 及 Registry 的 `update_policy` 说明同步为 DSH 调度口径。
- **验证**：`make products-check` 通过；托管的单次 poll 命令以已交付状态复验（WAITING，无新尝试、状态未变）；按时、迟到、非交易日的判定分支已核对。

## v2.0.0 — Financial Data Assets & Research Platform

相对 v1.0.0（`794fa6d`），平台将行情资产、公共计算、研究产品和定时交付分开治理。正式发布日期以 GitHub Release 为准。发布检查与恢复步骤见[发布手册](docs/RELEASE.md)。

### 使用与迁移

- 统一 Market Facts 日报及其调度、Runner、Hub 入口退役。原用户从 `make products-list` 查找九个研究产品，使用 `make products-status` 区分真实新鲜度、待人工输入和固定快照。仅 75 万手 ETF 观察池定时交付。
- 从 `make assets-list` 查询 24 项资产的定义、存储与直接消费者。ETF 自主复权资产支持历史覆盖检查、显式补齐、版本化发布及证据追溯。研究产品构建不得隐式切换正式行情版本。
- 公共计算层登记 HPR 1.4.1 与 ETF Risk Profile 1.3.0。平台升版保留各算子、数据契约及 Schema 的独立版本，无需迁移历史资产。GridTrading 继续独立负责策略与交易。

### 工程与运行

- 以 Python 3.13.5、`pyproject.toml` 和 `uv.lock` 复建隔离环境。本地与 GitHub Actions 统一执行 `make verify`，涵盖依赖、运行时、Ruff、架构门禁及离线回归。
- 沪深与香港交易日历覆盖至 2027 年末，增加官方来源复核、跨年检查和到期提醒。超出覆盖期时拒绝推断交易日。
- 生产观察池使用独立部署目录、版本专属解释器和激活记录。正式写入核验受管身份与实际写入路径。首页校验覆盖观察池链接和命令表。历史工作树的旧代码不会因升版自动取得保护。

### 早期变更记录

下列日期与测试计数属于各次变更当时的验收记录。

#### 2026-12-18 · ashare-cycle independent data refresh and build

- 新增 `scripts/exploration/a_share_index_technical_analysis/pipeline.py` 及 `make ashare-cycle-refresh` / `ashare-cycle-build`；Data Refresh 只更新本专题的实际输入并写验收回执，Product Build 只读已验收数据离线重建 HTML/ZIP，二者不再互相调用。
- 使用既有来源与 `--tencent-fallback` 将对 ashare-cycle 可见的 5 个中证官方指数、2 个新浪未复权 ETF overlay、9 行核心宽基卡片和双创50卡片刷新到 2026-12-17；`products-status` 从 `STALE_DATA_ASSET` 转为 `FRESH`。专属验收、构建回执与 `generate.py --manifest` 记录输入/输出摘要；隔离候选不切换 main 资产或产品。
- 新增数据刷新/生成失败保留旧资产或旧产物、拒绝未接受 Manifest 等回归；`core_indices` 支持相对回执路径并消除隔离工作树的绝对路径。
- 验证：全量 710 passed、17 subtests passed；`products-check` 通过；离线（socket blocked）Product Build 成功且 HTML 与上轮一致。

#### 2026-12-18 · ETF Risk Calculator independent update validation

- 使用正式 `watchlist_daily_750k/latest` 的 `20261217-3a22a39869fe86f1`（317 只、trade_date 2026-12-17）离线重算 ETF 风险计算器候选产物；数据日由 2026-12-14 更新为 2026-12-17，`products-status` 由 `STALE_PRODUCT` 变为 `FRESH`。
- 核验两只已验收全历史候选（159611、159545）：其 2026-12-14 日历不能覆盖当前 2026-12-17 目标日，`check_coverage` 判定不覆盖，未进入本次计算；317 只全部使用正式 latest。
- `scripts/exploration/etf_risk_calculator_report.py` 新增候选选择决策与 `etf_risk_calculator_update_receipt.json`（输入资产版本、算法/产品版本、三窗口覆盖计数、生成时间、HTML SHA-256）；风险计算器标准生成入口已登记在 Product Registry。
- 未改 Risk Profile V1.3/算子/计算口径，未联网刷新行情，未切换正式资产指针；候选产物只在隔离工作树中验证，等待正式发布确认。
- 验证：隔离工作树全量 705 passed、17 subtests passed；`products-check` 通过，`etf-risk-calculator` 为 `FRESH`；九卡目录刷新，其他八产品及调度状态无变化。

#### 2026-12-18 · Research Product Registry V1.0

- 新增 `config/research_products.yaml` 及最小 `research_products.schema.json`：登记九个活跃研究产品的稳定 ID、名称、状态、业务用途、看板展示、产物入口、生成方式/限制、数据依赖、算子依赖、更新策略和新鲜度策略；不保存实时数据日或质量状态。
- 新增 `src/research/product_registry.py`：确定性 Registry 校验器、命名真实证据 probe、只读 `products-list` / `products-status` / `products-check` CLI；区分 `FRESH`、`FIXED_SNAPSHOT`、`MANUAL_INPUT_PENDING`、`STALE_PRODUCT`、`STALE_DATA_ASSET` 与 `UNKNOWN`。
- `dashboards/update_catalog.py` 改为由 Registry 投影看板定义；移除九个逐产品硬编码入口，九产品目录仍可在现有产物上确定性重建。三处非标准生成入口（AZ、Holdings、A-Shape）如实登记限制。
- 新增 `make products-list`、`products-status`、`products-check` 和 [Agent 产品发现指引](docs/RESEARCH_PRODUCTS.md)；不新增调度、服务或编排，不刷新行情、不切换资产/产品指针。
- 验证：全量 702 passed、17 subtests passed；当前真数据证据下 `make products-check` 通过（FRESH=2、FIXED_SNAPSHOT=2、MANUAL_INPUT_PENDING=1、STALE_DATA_ASSET=2、STALE_PRODUCT=2），目录九链接有效且无 Market Facts 卡片。

#### 2026-12-18 · Market Facts Daily retirement

- 统一 Market Facts 日报退役；从活跃看板目录移除 `market-facts-daily`，保留九个研究产品及现有产物。
- 移除 `src/observation/**`、`src/daily_run.py`、`src/daily_scheduler.py`、`src/daily_schedule.py`、`src/daily_hub.py`、`src/hub/daily.py`、`src/market_snapshot.py`、`src/common/sleep_guard.py`、`src/common/warnings.py` 及对应 Makefile、路由、配置和测试。
- 将 `position_snapshot` / `position_change` 从 observation 迁至 `src/market_facts/position.py`；Market Facts 数据能力、来源适配器、公共算子、质量门和历史数据保留。
- ashare-cycle 移除对 `outputs/observation` 的条件依赖，独立使用自己的专题快照；75万手 ETF 观察池调度与 `latest` 不变。
- 日报专用文档、配置和运行证据登记归档；`.run_day/runs` 中 17 个含研究产物的目录明确排除，不整体归档。白皮书见 `docs/MARKET_FACTS_DAILY_RETIREMENT.md`。
- 验证：隔离工作树全量回归 686 passed、17 subtests passed；新增日报退役架构门禁。未执行真实行情刷新、调度启动或生产资产发布。

## v1.0.0 Financial Data Assets & Research Platform — 2026-11-25

项目正式定位为金融数据资产与专题研究平台：Collection → Data Assets → Serving → Research。GridTrading 独立承担策略、回测、交易信号、账本与自动化；AKsignal 不再维护独立交易策略运行体系。

- ETF：保留采集、主表、来源策略、历史回补、分类与事实指标；退役 Rotation 报告、Watchlist、账户映射、候选卡、BUY_CANDIDATE、独立 backtest 及策略 CLI。
- SW 行业：正式来源固定为 TDX Research Industry；退役旧 SW RPS 更新/计算/确认/结构/THS 报告链。SW 原始行情、加工数据、来源证据和 Manifest 保留。
- Basket：删除 legacy 多源计算/抓取/报告；正式 Basket Compare V2 保留。
- 策略配置：删除 `strategy_spec.yaml`、`execution.yaml`、`portfolio.yaml`、账户黑名单及 Strategy/Execution/Portfolio 模型；`indicator_spec.yaml` 只保留事实指标与质量配置。
- 研究：保留 Market Facts 日报、Holdings Dashboard、CSI500 Price Channel、Basket Compare V2、IC500 专题与 A-Shape V2；A-Shape V2 仅做历史形态研究。
- 交付：新增本地看板目录、跨项目数据供给契约、退役审计与文件级删除清单。
- 验收：677 项测试通过；`make run-day-offline RUN_DATE=20261123 RUN_FLAGS=--restart` 正常发布，治理前后同日事实 parquet、日报 summary 与 final_check 一致。
- 标签：`financial-data-assets-research-platform`。

## ETF Classification v1.2.0 归档 — 2026-10-29

AKsignal 项目版本保持 `0.7.3`，本次功能里程碑标签为 `etf-classification-v1.2.0`。按用户确认归档当前完整运行版本，包括下述日报信息架构、核心指数、衍生品及行业快照发布修复。

- 分类维护独立于每日行情：Skill 生产候选，维护脚本调用证据校验器并原子发布 `config/etf_classification_facts.json`；来源和审计留在 data，不可变版本留在 config。
- RunDay 固定分类版本与摘要，恢复沿用原输入；按基金代码关联行情，不执行名称分类，不升级核验状态。缺失分类保留行情，方向未知不进入 RPS，完整性检查保留 PARTIAL。
- 正式分类版本 `20261029-v1` 覆盖 1548 只：市场推断 790 / 待核实 758，方向推断 1497 / 待核实 51，均无已核验记录。本次仅发布既有推断，不扩大分类能力。
- 20261028 缓存经正式离线 RunDay 重建并原子发布，状态 PARTIAL；分类覆盖限制和 4 只 ETF 行情未对齐已明确记录。
- 配套 Skill 首次独立归档到私有仓库 `zhangzihaoDT/etf-classification`，标签 `v1.2.0`。版本对应关系和数据边界见 `docs/validation/ETF_CLASSIFICATION_V120_20261029.md`。

## 未发布修复 — 2026-10-29

20261028 两次失败（定时与手动 `--restart`）均为 `行业变化观察验收失败：历史快照缺失：20261028（已排除）`，批次未发布。

- 根因：登记表 `config/observation_snapshots.json` 中的本交易日条目指向未发布批次的暂存路径（随批次失效）。解析把它报成“历史快照缺失”，验收对任何登记表问题硬失败；而该批次缺失 20261027 登记，当日变化观察本就无可对照项。
- 分级：仅早于本交易日的登记缺失保持硬失败；本交易日条目 stale、或历史不可对照，只把变化观察降级为“无法判定”并写入验收提示，不阻止事实发布。验收改为要求本交易日已登记、回执与本批 parquet 摘要一致、公布目录规范名，不再要求 build 阶段解析公布副本。
- 解析只认摘要一致的文件（公布副本须与登记摘要相同），避免暂存残留冒充已验收快照；resume 时本批已登记且摘要与暂存副本一致的条目不作为“历史”。
- 实现签名不再包含登记表（`SELF_WRITTEN`）：build 重写本日摘要会让签名在批次中途变化，第 6 步拒绝发布。

### 写入权收敛：Build 计算 / Validate 校验 / Publish 提交（同日）

- Build 只写批次候选 `run_day/industry_snapshot.json`（交易日、公布目录规范名、facts 摘要），不再修改 `config/observation_snapshots.json`；批次失败不会留下任何登记痕迹。
- Validate 只校验候选：版本/日期、规范名、摘要与本批 `industry_rotation_{date}.parquet` 逐字节一致、候选回执一致。历史登记不可解析只降级变化观察，不阻断事实发布。
- Publish 是登记表唯一写入方：指针切换后从公布目录读回事实、复核摘要再提交；写入幂等且原子。若在指针切换与登记之间中断，下一次运行按已发布批次的候选与回执补登（`reconcile_published`）。
- 解析与提交都以 owning root 为准（`root/config`），批次评估不会读写另一根目录的历史；`observation build` 透传 `AKSIGNAL_RUN_ID` 供候选追溯。
- 验证：全量 861 项测试通过；新增“build 不写登记表、发布才提交、提交幂等、中断后补登、候选拒绝非公布文件”用例。
- 验证：全量 854 项测试通过；20261028 在线批次数值重跑并发布 `CONFIRMED`（行业 128/128，核心指数 9/9，IC 4/4，分组 9/9）。变化观察为“无本交易日之前已登记且可对照的行业快照，无法判定跨日变化”：20261027 发布时尚未登记该日快照，不补登历史。

## v0.7.3 Patch — 2026-10-28

确定性修复，不修改指标定义、不调整信号规则。

- 统计缺失：日报渲染早于模块回执构造，05 覆盖率读不到 `modules`，四项全部显示“—”。改为先构造一份模块回执，同一份对象同时供覆盖率与 JSON `modules` 使用；ETF 趋势样本取实际样本数，不再取位置样本数。
- 分类口径：分类器把“无分类”写成 NaN 或空白字符串，而日报只认 NaN，空白桶会被算作已分类。展示层统一判定：空白、NaN 与 `unclassified` 均为未分类；已分类总数只取确有分类的产品数（全样本减未分类），不再把全部 ETF 当作已分类。摘要中“其他”池不再参与“强势类别”读数，并新增“ETF 范围”一行说明覆盖。
- ETF 排序：排序键为字符串时按字典序（`99.9` 排在 `100.0` 之前），整数代码会丢失前导零。`ordered()` 统一规范化：排名键转数值、代码键转文本，仍为稳定排序、并列时按代码。分类优先分组改用同一判定，未分类排在末尾。
- 摘要重复：删除与研究主线条目重复的“当前解读”句；风格参照卡片标注与“当日”区分；行业变化合并为一行并附前三个名称；ETF 分类与范围各自成行。
- 行业变化“无法判定”根因：登记表记录的是构建暂存目录 `.run_day/runs/{run_id}/outputs/...` 的路径，发布后暂存目录被丢弃或替换，登记路径随即失效；因此即使此前有已发布快照也永远无法对照。登记与解析改为以公布目录的规范名 `observation/industry_rotation_{date}.parquet` 为准，每次发布自动重写登记；无已登记快照、样本不一致、源交易日不唯一或阶段无法复现时仍明确输出“无法判定”。`observation check` 改为以本批事实与登记摘要比对，并校验登记路径为规范名。
- 验证：全量 846 项测试通过；20261027 以新布局离线重建并通过验收。用 20261026 已发布行业快照做登记与对照回归：可比、首次进入前20 5 个、首次转入已形成趋势 8 个、趋势退潮 4 个。
- ETF 分类概览剔除分类器的“其他”兜底行：它不是类别而是未分类池，保留会让类别合计（1,339）大于已分类样本（773）。现在只列已分类类别，合计与已分类样本一致；未分类 566 只仍在样本说明与趋势、位置表中逐个保留，不隐藏事实。`observation check` 新增“类别合计=已分类样本”且不含“其他”行的校验。

## v0.7.3 — 2026-10-28

日报信息架构重整：只改 Report 的渲染与信息架构，不修改行情管道、指标计算和研究信号规则。展示契约见 `docs/DAILY_INFORMATION_ARCHITECTURE.md`。

- 新增 Summary 层“今日市场速览”：代表指数当日涨跌、优先观察主线条数、各层计数与方向，由已验收事实按固定模板生成并标注为展示摘要；其后为 01 市场环境 → 02 行业轮动 → 03 ETF 观察 → 04 研究主线 → 05 数据质量。
- 固定默认字段（`src/observation/contract.py`，随日报写入 `display_contract`）：核心指数 6 列、IC 三列、行业 15 行四列、ETF 分类三项、ETF 趋势四列、ETF 位置四项、研究主线五列。其余字段进入各面板 `<details>`，正常来源与审计摘要进入技术详情；展开区显示剩余数量而非总数。
- ETF 分类概览移回 ETF 模块，并标注已分类/未分类样本；趋势活跃不再重复 MA20/MA60 数值；ETF 位置默认 120 日位置，但底部标签继续沿用原 120/360 日规则并在页面注明；同主题产品标为名称推断分组，底层逐产品计算。
- “个股观察”更名“研究主线”：主线条目区分趋势阶段与相对上一观察日的变化；证据区拆成当前结构、相对强弱、上涨范围、较上一观察日、触发与证据、规则状态；“已有机会/新增机会”展示层改为“已有观察线索/新增观察线索”；NO_SETUP 不再显示为“无启动候选”事件。
- 行业新增变化观察：首次进入 RPS15 前20、首次转入已形成趋势、趋势退潮，由两份已验收快照派生。前一日快照来自 `config/observation_snapshots.json` 登记表（每次 build 登记当日已验收 parquet 的仓库相对路径与摘要）；无登记、样本不一致、源交易日不唯一或阶段无法复现时输出“无法判定”，不补造。
- 数据质量改为异常驱动：覆盖率四项 + 需关注限制；技术详情保留完整来源清单、价格口径与审计摘要。`observation check` 新增契约结构、默认/详情字段、逐行数值、事件边界与快照登记一致性校验；Markdown 镜像同一契约。
- 验证：全量 838 项测试通过；20261027 以新布局离线重建并通过验收。本版首次运行尚无历史行业快照登记，变化观察显示“无法判定”，次日起可对照。

## 未发布 — 2026-10-28

- 核验并接入中证官方932000行情，固定指数9/9覆盖；宽基下新增IC衍生品观察，展示中金所官方四个具体合约的收盘、前收盘涨跌、结算、量仓及同批现货基差。禁止主连拼接，新增源日期/摘要/前结算与持仓变化一致性验收。

- 实测长桥不识别H30269后，将红利低波固定接入中证官方历史行情接口；AKShare同接口对照一致。指数按供应商独立存储、逐行标注来源，原始官方响应与标准快照双向验收，覆盖升为8/9。

- 日报01及导航更名为“市场环境”，原ETF汇总面板更名为“ETF分类概览”，明确按产品数量汇总的口径。

- 建立独立核心指数注册与长桥NoAdjust行情批次，日报01固定展示8个宽基及红利低波风格参照，补齐HTML/Markdown/JSON/CSV/parquet与Hub摘要。
- 指数收益与均线状态按独立交易日历计算；映射未核验、缺日、历史不足均明确保留，缺失进入PARTIAL。逐批原始文件摘要、配置签名及重算验收防止日期或身份混用；ETF产品筛选和RPS口径保持独立。

## v0.7.2 — 2026-10-25

- 日报 04 改为“今日观察结论 → 9 个分组速览 → 折叠详细证据”，以研究注意力分配组织信息。保留全部分组、原锚点及 Hub Artifact 兼容性，支持移动端单栏阅读。
- 新增确定性展示解释 `group_attention_v2`：趋势阶段、V2 规则状态与阅读优先级独立；新增机会与已有机会分别标识，已有优先组显示“优先跟踪”，首次 WATCH 不自动压过已有的完整证据。
- 结论使用可追溯的自然语言模板；每日变化优先展示首次触发、状态转换与回落，最多呈现两项非零指标变化。显示精度下为零的变化省略，完整数值及成员线索仍保留在详情和事实 JSON。
- 共性限制集中展示，分组特有异常与历史限制单独保留；明确区分较5日前与上一有效观察日的变化，维持 `UNVALIDATED` 与 `price_basis_verified=false`。
- 日报布局更新为 `daily_observation_modules_v10`；摘要 JSON 增补独立 `group_attention` 及字段追溯，验收核对展示解释与原始事实。未修改 V2 判断规则、状态机、研究篮子、指标计算或历史评估。
- 验证：102 项相关测试通过；20261023 正式日报已通过离线入口重新发布并从 Hub 在线核验，V2 分组事实逐字节一致，事实模块与4项既有警告未变；桌面与390px/320px移动端布局、锚点及展开交互通过。

## v0.7.1 — 2026-10-24

- 日报 04 增加分组趋势启动观察（`stock_group_trend_start_v2`）：9 个研究分组复用本批长桥股票/沪深300快照与 Compare 子组权重，按 QR 结构指数、RS20Δ、参与度与成员线索给出 WATCH / EMERGING / CONFIRMED / NO_SETUP 或无法判定，不输出交易动作。
- 状态、事件来源、路径、触发通道、事件活动与终止状态分字段保存；组级首次提示与已有趋势跟踪分离，单股领先线索独立展示、不升级组级趋势。20 日 8% 为主事件标签，4% 为敏感性口径。
- 冻结 V1 规则与可执行源作为独立对照，同批输入逐条复现既有验收。新增等预算复核：捕获率随提示数量单调上升，V2 在 V1 的提示预算下覆盖不高于 V1，88.31% 只描述该预算下不漏更多，不作为预测能力更强的证据。
- 日报布局升为 `daily_observation_modules_v9`；`observation build` 生成 `stock_group_activity_{date}.json` 并写入摘要回执，`check` 校验规则版本、产物摘要与渲染锚点，旧布局拒绝通过。favicon 改为红底白色 AK 字形。
- 全部历史结果为样本内探索，保留 `UNVALIDATED`。发布表示进入日常使用，不表示规则的投资有效性已验证。
- 验证：全量测试 758 项通过；20261023 快照重新发布，发布的分组事实与验收产物 `v2_facts.json` 逐字节一致，事实模块与警告未变。

## v0.7.0 — 2026-10-23

- Basket Compare v2：8 个研究篮子 + 高现金流参照；默认改为组间/组内等权 + 季度再平衡结构指数，买入持有保留为对照。
- 季度再平衡只在 HS300 日历确认的自然季度最后交易日收盘执行；数据末日不是季度末时不重置。QR/BH 共用名单、起点、价格快照、上市前现金规则和交易日历，并记录 `comparison_control` 哈希。
- 新增 RS、RS20Δ、区间/20日参与度、集中度与跨篮子重叠诊断；参与度按股票数量等权，集中度按股票目标权重剔除现金袖套后归一化。
- 报告改为 8 条主线 + 高现金流参照，支持季度再平衡/买入持有切换、主线强弱表、四象限定位、结构与重叠区；新增 `basket_metrics.csv`、`basket_participation.csv`、`basket_overlap.csv`、`basket_shared_stocks.csv`。
- 修正主线定位散点图左上/右下象限文字与颜色标注：左上=弱但广，右下=强但窄；数据口径不变。
- 日报大类资产新增 RPS15/RPS5/当日 RPS 三列；个股分组文案统一为“8 个研究篮子 + 高现金流参照”，政策排除标的不再计入配置成分分母。
- 验证：全量测试 710 项通过；20261020 长桥快照完成 QR/BH 对账与 9 次季度再平衡校验。

## v0.6.0 — 2026-10-16

AKsignal 定位更新为 **Investment Decision System**，正式采用 Data Foundation → Market Facts → Strategy → Portfolio / Position 四层架构。本版本完成重点为 Data Foundation 与 Market Facts 稳定化；Strategy 和 Portfolio / Position 留待后续阶段重新设计。

- 建立标准化 Market Facts 数据契约，显式记录证券身份、供应商、价格依据、分类版本、源交易日、快照摘要与质量状态。
- 正式来源定界：个股长桥 ForwardAdjust，ETF 东方财富/新浪模块路由，行业 TDX Research Industry 128 个二级行业；模块间不交叉备用或拼接不同口径。
- 按来源重组历史数据、增量更新、审计与状态存储；更新失败、目标日缺失、历史不足和不完整行业横截面分别显式处理。
- 日报生产链路统一 trade_date、数据质量门控、模块级 PARTIAL/UNAVAILABLE 与原子发布。
- Basket Compare 独立使用长桥同源收盘价与沪深300基准，固定初始权重后买入持有，不作为真实组合收益或策略建议。
- Strategy 信号与 Position 仓位决策职责分离；不恢复旧 Selection、Timing、三 Lane 或旧回测作为新策略实现。

## v0.5.0 — 2026-10-13

当时的正式基线为 Market Facts 观察系统，项目定位与四层职责在 v0.6.0 中更新为 Investment Decision System。

- 每日主链收敛为数据获取、ETF/行业/固定池个股趋势、ETF与股票底部位置、验收和统一发布；移除旧自动推荐与研究步骤。
- 日报固定为市场方向、趋势活跃、底部位置及独立数据质量区。
- UI v3：1120px紧凑布局、无内部纵向滚动、稳定排序、每对象每面板仅出现一次、单层展开与搜索。
- 新批次不再复制旧输出与研究归档；继续保留互斥、恢复、日期对齐与原子发布。
- 58条配置股票代码复权审计：2条收盘价相容、43条局部差异、13条持续差异，全池尚未通过；原始缓存不改。
- HK02510配置名“禾赛”实际为德翔海运，正确禾赛代码为02525。错配保护持久化到config，跨日生效；暂不修改原股票配置或缓存。
- 审计摘要、重放脚本与notebook纳入版本；原始行情、参考快照和每日生成输出按现有忽略规则保留本地。

验证：179项相关测试；20261012完整离线每日链发布成功。UI视觉预览受浏览器本地file访问策略限制，未完成浏览器视觉验收。
