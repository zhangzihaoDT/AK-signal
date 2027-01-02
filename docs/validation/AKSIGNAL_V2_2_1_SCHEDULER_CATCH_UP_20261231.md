# AKsignal V2.2.1 Scheduler Catch-up 验收

2026-12-31 · 分支 `v2.2.1-scheduler-catch-up` · 代码候选，不激活生产。
基线为已通过 GitHub 只读接口核对的远端 main：
`adefbeef7fb63012f45e26effe94f3270786b65a`。

## 后续调度事实核验（2027-01-02 补记）

- 主 Agent 于 **2026-12-31 09:45（Asia/Shanghai）** 使用 `schedule_list` 只读核实：
  五条 DSH 投递任务均已 active，周一至周五 20:30、21:05、21:35、22:30，
  周二至周六 08:40；完整任务 ID 见[运行手册](../WATCHLIST_RUNTIME.md)。
  五条均投递到 `session-4a61c231-5d5d-4d4f-92a4-a6a93fab913f`，从 `current.json`
  动态读取托管 SHA，运行该版本 scheduler 一次。提示词只做时钟/窗口前置校验，
  交易日、首轮、pending、冷却、重试上限、人工复核和已交付等判断均交给 scheduler。
- **2027-01-02 再次只读核对本机 runtime**：`current.json.sha` 仍为
  `adefbeef7fb63012f45e26effe94f3270786b65a`，对应 `releases/<sha>/VERSION` 为 **2.2.0**。
  当前版本错过 20:30 后，后续槽位仍无法为从未执行的目标首次补跑；已有自动失败仍按条件重试。
- **V2.2.1 仍是未激活候选**。启用只需另行授权切换托管 runtime，
  无需新建、修改或手动触发五条 DSH 任务。下文“未新增或修改 DSH 任务”记录本次代码交付的边界，
  不表示任务尚未配置；旧记录中“待扩展 DSH 投递时点”的步骤已失效。
- `schedule_list` 只证明当时的配置状态，**未做 live delivery 验收**；
  本次 runtime 复核也不构成实际投递证据。只有有效窗口内的真实投递才 poll 一次，
  非交易日不生产，迟到/窗口外不运行，不在任意唤醒时补跑；08:40 只对应前一自然日的交易日目标，
  全槽位错过仍需人工处理。五条任务 active 不等于 V2.2.1 已激活。

下文保留原实现、测试与交付记录，并补记后续修正；后续操作以[运行手册](../WATCHLIST_RUNTIME.md)为准。

### 文档收尾验证（2027-01-02）

- `git diff --check`：通过。
- `make products-check PYTHON=.venv-verify/bin/python`：通过，9 个产品定义及证据校验完成。
  Registry 的结构化差异仅为 ETF 观察池的 `update_policy.note` 说明字段。
- `UV_CACHE_DIR=/private/tmp/aksignal-v221-uv-cache UV_OFFLINE=1 make verify`：
  锁文件、隔离环境同步、依赖兼容性、runtime 导入与 Parquet 往返、Ruff 均通过；
  pytest 为 **900 passed, 17 subtests passed, 1 failed（25.38s）**，整体命令退出码 2。
  失败项为 `tests/exploration/test_etf_risk_calculator_report.py` 中的
  `test_build_payload_with_three_windows_and_render_page`：第 93 行要求 `generatedAtIso`
  以 `2026-` 开头，实际生成时间为 `2027-01-02T11:18:16+08:00`。
  当次仅修改文档和配置说明，未修改代码、测试或系统时间；此结果不替换下文原验收结果。
- **同日日期稳定化修正后复验**：上述测试曾因当前年份从 2026 变为 2027 而失败。
  现通过已有 `build_payload(..., now=...)` 注入固定时间 `2026-12-14 15:04:05`
  （附本地时区），将年份前缀断言改为完整秒精度 ISO 字符串相等断言，覆盖日期、时间和时区偏移；
  不再依赖真实系统年份，未修改生产代码或系统时间。上方失败记录保留供追溯。
  定向命令
  `PYTHONPATH=scripts/offline .venv-verify/bin/python -m pytest -q tests/exploration/test_etf_risk_calculator_report.py::test_build_payload_with_three_windows_and_render_page`
  为 **1 passed（0.30s）**，退出码 0。
  完整 `UV_CACHE_DIR=/private/tmp/aksignal-v221-uv-cache UV_OFFLINE=1 make verify`
  为 **901 passed, 17 subtests passed（24.87s）**，退出码 0；锁文件、隔离环境同步、
  依赖兼容性、runtime 导入与 Parquet 往返、Ruff 均通过。
  修正后的测试与本段记录经 `git diff --check` 检查通过。

### 五槽位统一首次执行资格门控（2027-01-02）

- 修改前核对分支 `v2.2.1-scheduler-catch-up`、HEAD
  `a4cefa67a23656963550fad29147836fe485ccb6`、main
  `adefbeef7fb63012f45e26effe94f3270786b65a`，工作树干净。
- 先完整读取两份只读附件。`aksignal-v221-guard.patch` 完整应用于 schedule、scheduler、
  progress 三个模块，无额外生产代码调整；反向 `git apply --reverse --check` 通过。
  `has_target_evidence` 统一检查同目标 pending/current/last_run，以及目标目录下的
  scheduler/runs JSON 文件；无 slot 的残缺回执也算已有证据。
  五槽位共用首次执行门控，20:30 不再绕过手动失败、冷却、Retry-After、不可重试失败或残缺记录；
  只读进度使用相同判断。旧 pending 仍不阻挡新目标 20:30，未执行目标仍可在次晨（含跨年）首次 Catch-up。
- 附件的 10 项测试纳入 `tests/research/test_watchlist_v221_acceptance.py`。
  首次专项为 **172 passed, 10 failed（4.49s）**，退出码 1：macOS 的 `/var` 是
  `/private/var` 别名，`TemporaryDirectory` 返回的路径触发既有 `physical` 安全检查，
  10 项均未进入门控判断。仅将仓库测试夹具 `Path(tmp.name)` 改为
  `Path(tmp.name).resolve()`；与附件逐字比对确认除此一行外完全一致，未删改测试或断言，
  未改附件、生产路径安全检查或系统环境。
- 本次在交付工作树执行离线验证，命令如下；全部状态和测试发布均使用临时合成数据，
  不调用真实行情生产，不接触 DSH，不部署、不切正式 latest，不执行 git add/commit。

```sh
PYTHONPATH=scripts/offline .venv-verify/bin/python -m pytest -q \
  tests/research/test_watchlist_v221_acceptance.py \
  tests/research/test_etf_watchlist_catch_up.py \
  tests/research/test_etf_watchlist_retry.py \
  tests/research/test_watchlist_rc16_regressions.py \
  tests/research/test_etf_watchlist_daily.py \
  tests/research/test_etf_watchlist_delivery.py \
  tests/research/test_etf_watchlist_probe.py \
  tests/webapp/test_webapp.py tests/test_release_version.py \
  tests/test_runtime_foundation.py tests/market_facts/test_calendar_governance.py

UV_CACHE_DIR=/private/tmp/aksignal-v221-uv-cache UV_OFFLINE=1 make verify
git diff --check
```

专项复验：**182 passed（3.74s）**，退出码 0，包含全部 10 项新增验收。
完整 `make verify`：**911 passed, 17 subtests passed（24.52s）**，退出码 0；
锁文件、隔离环境同步、依赖兼容性、runtime 导入与 Parquet 往返、Ruff 均通过。
最终 `git diff --check` 通过。V2.2.1 仍为未激活候选，未验证 live delivery。
首次失败日志为 `/private/tmp/aksignal-v221-guard-targeted.log`，
修正后专项日志为 `/private/tmp/aksignal-v221-guard-targeted-resolved.log`，
全量日志为 `/private/tmp/aksignal-v221-guard-verify.log`。

## 实现

- scheduler 将自动首轮证据扩展到五个固定槽位。五槽位统一要求目标无历史、无残缺上下文，
  后续槽位另要求无冲突 pending；先写 RUNNING，再调用原 daily。新增 `attempt_kind`
  区分 INITIAL / RETRY / MANUAL；首次 Catch-up 不消耗重试计数，也不增加槽位。
- 首次失败正常落盘，后续使用同目标 pending、回执和冷却继续条件重试。
  保留 NO_INITIAL_ATTEMPT，手动-only 与残缺上下文仍不获得自动重试许可。
- 保留 V2.2.0 的 20:30 新交易日开轮语义，后续槽位遇到异目标 pending 阻断。
  不修改 daily、delivery、数据源、317/317 验收、生产命令或发布实现。
- schedule 仍使用既有五槽位与 10 分钟窗口；Web 可投影当前尚未过期的窗口，
  不再因错过 20:30 就提示人工处理。子进程启动失败也可从 scheduler 回执投影重试。
- 新启用状态若始于次晨自动 Catch-up，enabled.from 使用原目标日；不改已有启用记录。
- VERSION、pyproject.toml、uv.lock 的项目版本统一 2.2.1，依赖版本未变。

## 回归映射

| 场景 | 证据 |
|---|---|
| 错过 20:30 后 21:05 首次交付 | `test_every_slot_can_deliver_a_never_started_target`，同时覆盖其余四槽位 |
| 晚间全错过后次晨首轮；周六补周五 | 同一参数化回归，真实报告摘要/日期交付验证，全部产物仅在 tmp_path |
| 21:05 首次失败后 21:35 重试 | `test_catch_up_probe_failure_writes_daily_state_then_retries`，真实 daily.execute 与 runs/last_run/pending 回执 |
| 重复投递、已交付零行情 | 首次交付参数化回归对同槽位及全部后续槽位注入禁止执行的 runner |
| 目标冲突、非交易日、迟到、回滚、人工复核、锁 | catch-up guards / outside windows / active target 回归与既有 runtime、日历回归 |
| 冷却、Retry-After、DELIVERY_VERIFY、非重试类、上限 | catch-up 专项回归及原 retry 测试 |
| 手动/自动隔离 | 原 `test_watchlist_rc16_regressions.py` 三项回归原样保留 |
| Web 不提前人工处理 | 全晚间/次晨窗口及 08:50:00/08:50:01 边界；目录与真实 HTTP handler 的 API 响应 |
| V2.2.0 保护语义 | 原全量回归与 `test_next_day_open_retains_v220_rollover_semantics` |

只移除“从未执行在 21:05 必须拒绝”的旧断言；异目标 pending 的两处旧断言改为更明确的
TARGET_MISMATCH，仍要求零生产。Web 原断言不变；夹具原本用 socketpair 请求真实 handler，
移除未参与请求的 TCP 监听/serve_forever，并把旧进度用例 API 时钟固定为其已有样本时间，
避免本地端口权限及运行日期导致无关失败。这不修改生产 Web 服务。

## 原验收命令与结果（2026-12-31）

在独立副本根运行，UV_CACHE_DIR 指向复制的本地缓存，UV_OFFLINE=1 禁止依赖联网；
make verify 自带 scripts/offline 网络审计钩子，包含 Python 子进程。

```sh
PYTHONPATH=scripts/offline .venv-verify/bin/python -m pytest -q \
  tests/research/test_etf_watchlist_catch_up.py \
  tests/research/test_etf_watchlist_retry.py \
  tests/research/test_watchlist_rc16_regressions.py \
  tests/research/test_etf_watchlist_daily.py \
  tests/research/test_etf_watchlist_delivery.py \
  tests/research/test_etf_watchlist_probe.py \
  tests/webapp/test_webapp.py tests/test_release_version.py \
  tests/test_runtime_foundation.py tests/market_facts/test_calendar_governance.py

UV_CACHE_DIR=/private/tmp/aksignal-v221-uv-cache UV_OFFLINE=1 make verify
git diff --check
```

相关回归：**172 passed（6.76s）**。
完整 `make verify`：**901 passed, 17 subtests passed（44.93s）**；
锁校验、隔离环境同步、依赖兼容性、纯 runtime 导入与 Parquet 往返、Ruff 均通过。
`git diff --check` 通过。最终日志位于 `/private/tmp/aksignal-v221-targeted.log`
与 `/private/tmp/aksignal-v221-verify.log`。

## 原代码交付边界与剩余风险（2026-12-31）

原目录 `/Users/zihao_/Documents/github/AKsignal/.git` 被会话沙箱设为只读，
fetch 写入 FETCH_HEAD 被拒绝；因此在允许写入的独立本地副本
`/private/tmp/aksignal-v2.2.1-catch-up` 建立分支并提交，原仓库保持干净 main。
未使用权限绕行，未在远端写入分支。网络 DNS 受限，远端 main 的基线通过 GitHub 只读接口核对。

未合并 main、未部署、未切正式 latest、未真实采集、未改 P2、未新增或修改 DSH 任务、
未新增常驻服务。测试发布的版本与符号链接均为临时合成数据，不是正式资产。
真实市场源准备情况、托管环境激活与 DSH 实际投递未验证；候选槽位不保证投递，
睡眠错过全部窗口或状态冲突仍需人工处理。生产启用须按运行手册另行授权。
