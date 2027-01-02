# AKsignal 平台发布与恢复

`VERSION` 表示当前源码的目标版本。合并、激活生产版本、创建 Tag 和发布 GitHub Release 是独立操作。未创建正式 Release 前，目标版本仍为候选。平台版本与公共算子、资产契约、分类及 Schema 分别管理。

## 候选检查

1. 从远端 main 建立独立工作树。更新 `VERSION`、`pyproject.toml`、操作手册及 [CHANGELOG](../CHANGELOG.md)。按 [README](../README.md) 同步锁文件。纯版本变更只允许项目自身版本变化。
2. 在隔离工作树执行 `make verify`。确认 PR 最新提交的 Engineering baseline 成功，记录 SHA、Run URL、测试计数与复核结论。版本 PR 不切换生产。
3. 使用候选配置核对三份日历、资产目录和九产品登记。交付根与代码根分离时，用 `make assets-check PYTHON=.venv-verify/bin/python ASSET_DELIVERY_ROOT="$DELIVERY_ROOT"` 检查交付路径。产品定义来自候选，证据从正式交付根读取。按各自更新策略检查，不能为发布强制刷新按需产品。

## V2.2.1 候选检查（Scheduler Catch-up）

- 五槽位首次执行、条件重试和 Web 进度回归见
  [V2.2.1 验收记录](validation/AKSIGNAL_V2_2_1_SCHEDULER_CATCH_UP_20261231.md)。
- 平台版本 2.2.1；保留 P0/P1 与原 317/317 验收，不包含 P2，不迁移来源。
- 本候选只提交代码，不合并、不部署、不改 latest、不真实采集。2026-12-31 用
  `schedule_list` 只读核实，五条 DSH 投递任务均已 active：上海时间周一至周五
  20:30、21:05、21:35、22:30，周二至周六 08:40；启用 V2.2.1 无需新建或修改任务。
  `current.json` 仍指向 `adefbeef7fb63012f45e26effe94f3270786b65a`（2.2.0），
  错过 20:30 后后续槽位仍无法首次补跑；V2.2.1 托管 runtime 激活须另行授权。
  五条任务均动态读取 `current.json`；激活后复核运行身份及真实投递回执，
  只读核验不等于 live delivery 验收。规则见 [运行手册](WATCHLIST_RUNTIME.md)。

## V2.1 候选检查（本地 Web 服务）

- 新增源码：`src/webapp/`、`tests/webapp/`、`scripts/maintenance/aksignal_web_service.py`。平台版本为 `2.1.0`。
- 在隔离工作树执行 `make verify`；另起 `.venv/bin/python -m src.webapp --port <空闲端口>` 后核对 `/api/health`、`/api/products`、`/` 与 `/products/<id>/`（含附属文件与目录穿越 404）。
- 主机接入由 `aksignal_web_service.py --apply` 写入 svc 清单与 LaunchAgent plist，再由 `svc enable aksignal` 启动；这些是本机运行配置，不属于 Git 发布物。升级 `src/webapp` 后需 `svc restart aksignal`。
- Web 服务只读，不改变数据资产、`latest`、Registry 或 DSH 任务；发布候选不要求刷新任何产品数据。
- V2.1.1：`dashboards/` 静态目录与 `make dashboards-index` 已删除；delivery 用 `verify_published` 校验 `latest` / release / 报告摘要，回执只写被 Git 忽略的 `data/`。验收时可比较发布前后 `git status --porcelain` 应为空（除候选源码改动外）。
- 固定地址 `http://localhost:8765/` 默认仅回环监听；不得以隧道、反向代理或 `--host 0.0.0.0` 对外暴露。

## V2.0 发布前实机验收

- [ ] 核验 `958d576` 首次完整自然定时交付。首个目标为 2026-12-25，上海时间 20:30 开放，21:45 截止，建议 21:50 核验，22:30 为告警点。上午对 12 月 24 日的 `ALREADY_PUBLISHED` 只证明已有交付复验。
- [ ] 按[运行手册](WATCHLIST_RUNTIME.md)读取调度日期目录、对应的 `runs/<交易日>/<attempt.id>.json` 及版本交付回执。核对 scheduled、目标日、运行 SHA、解释器、环境摘要及真实采集证据。若当前回执已被后续尝试覆盖，追溯同日正式发布成功的尝试。
- [ ] 检查新交易日 PUBLISHED、版本 ACCEPTED、317 个唯一代码与冻结名单一致、锚点及价格质量通过。核对 latest、source_version、文件摘要与前版可读性。确认按时 DELIVERED、首页及报告摘要一致、九个链接可打开、命令表无手工发布入口，无待重试、未结复核或回滚暂停。
- [ ] 对照首次完整验收 SHA 与最终候选。仅版本及文档变化可复用业务证据，仍须核对最终部署身份和兼容性。运行逻辑、依赖或数据定义改变时，重新验证受影响链路。
- [ ] 记录下列两项风险的处置证据或明确的风险接受决定。未取得结论时保留待验收状态。

### 旧工作树与应急回退

历史交付树 `b750492` 可直接运行旧发布代码。禁止用该树发布、切换或回滚正式产品。优先使用受管 previous 回退。同步交付树前，核对祖先关系、未提交及未跟踪文件、同名新增文件、首页摘要、正式资产和旧解释器。确认替代恢复路径并保留原始配置后，另行授权仅快进同步。若会覆盖本地变化，停止并单独处理。不得强制重置。更新旧树后，不能沿用首版应急演练结论。

### 资产备份与恢复

优先保护不可再生的人工输入、原始采集与公司行为证据、冻结名单、审计记录及被引用版本。记录独立副本的位置、覆盖日期、摘要、访问权限和最近恢复结果。私有持仓由来源方保管，禁止将私有内容或凭证提交到仓库或 Release。多个同盘版本只能证明有本地回退来源。

在隔离目录从副本恢复抽样版本，核对 Manifest、文件清单、摘要、交易日、标的覆盖及来源链。证据不全时标记 UNVERIFIED，禁止用旧数据冒充新交易日。

## 正式发布与回退

1. 获得 GO 后合并，核对 main CI、最终提交与已评审文件树。按[托管版本变更](WATCHLIST_RUNTIME.md#托管版本变更)执行空闲检查、构建、校验及激活。保留 previous 及部署清单。
2. 核实 current.json 的激活 SHA、解释器、运行回执及交付完整性。确认 main 未漂移，目标标签与 Release 不存在。获发布授权后，在已验收的完整 SHA 上创建 annotated tag `v2.0.0`，核对标签解析的提交，再创建同名正式 GitHub Release。不得覆盖或移动历史标签。
3. 归档版本、最终 SHA、PR、CI、部署与恢复证据索引、Tag 及 Release 链接。核对标签、发布目标、main 与生产激活版本一致。
4. 激活失败时停止发布，按运行手册恢复已验证的前版，复核 current.json 与运行身份。产品资产回滚需单独授权并复核 latest、暂停状态、首页与交付回执。已发布版本出现缺陷时记录影响并发布修订版本，保留原标签。
