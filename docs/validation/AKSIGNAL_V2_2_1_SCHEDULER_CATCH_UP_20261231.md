# AKsignal V2.2.1 Scheduler Catch-up 验收

2026-12-31 · 分支 `v2.2.1-scheduler-catch-up` · 代码候选，不激活生产。
基线为已通过 GitHub 只读接口核对的远端 main：
`adefbeef7fb63012f45e26effe94f3270786b65a`。

## 实现

- scheduler 将自动首轮证据扩展到五个固定槽位。后续槽位只对无历史、无残缺上下文、
  无冲突 pending 的目标首次执行；先写 RUNNING，再调用原 daily。新增 `attempt_kind`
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

## 验证命令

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

## 交付边界与剩余风险

原目录 `/Users/zihao_/Documents/github/AKsignal/.git` 被会话沙箱设为只读，
fetch 写入 FETCH_HEAD 被拒绝；因此在允许写入的独立本地副本
`/private/tmp/aksignal-v2.2.1-catch-up` 建立分支并提交，原仓库保持干净 main。
未使用权限绕行，未在远端写入分支。网络 DNS 受限，远端 main 的基线通过 GitHub 只读接口核对。

未合并 main、未部署、未切正式 latest、未真实采集、未改 P2、未新增或修改 DSH 任务、
未新增常驻服务。测试发布的版本与符号链接均为临时合成数据，不是正式资产。
真实市场源准备情况、托管环境激活与 DSH 实际投递未验证；候选槽位不保证投递，
睡眠错过全部窗口或状态冲突仍需人工处理。生产启用须按运行手册另行授权。
