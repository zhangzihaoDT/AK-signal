# AKsignal V2.2.0 合并前验收报告（P0 + P1 发布候选）

> **后续状态（2026-12-31）**：09:45（Asia/Shanghai）用 `schedule_list` 只读核实五条 DSH 投递任务均已 active；`current.json` 指向 `adefbeef7fb63012f45e26effe94f3270786b65a`（2.2.0）。V2.2.1 尚未激活，启用须另行授权切换托管 runtime，无需扩展投递时点或新建/修改 DSH 任务。下文保留当时验收记录，其中“上线前扩展 DSH / 仍为 20:30 单次投递”的步骤已失效；当前操作以[运行手册](../WATCHLIST_RUNTIME.md)为准。只读核验未验证实际投递。

2026-12-30 · 候选分支 `v2.2.0-rc` · **只做合并前验收，不合并 main，不激活生产**

## 1. 范围与边界

本候选只包含 V2.2 P0、P1：新浪诊断/6 只抽样探测，DSH 条件补跑与只读进度。
P2 锚定收盘影子校验、第二校验源与双版本影子看板保留在独立
`v2.2/p2-anchor-close-shadow` 分支，**不进入 V2.2.0**，不迁移正式来源，不新增
付费数据源。

候选不改动：

- `main` 分支指针；
- 生产 `data/sources/.../watchlist_daily_750k/latest`、已发布版本、交付回执；
- 托管 runtime / `current.json`；
- DSH 自动化任务及其投递时点。

平台版本元数据 `VERSION`、`pyproject.toml`、`uv.lock` 一致为 `2.2.0`；
CHANGELOG 的 v2.2.0 条目只列 P0/P1 与上线前修正。

## 2. 上线前缺陷修正

### 2.1 P0：命中样本后遇到 HTTP 429 仍进入全量采集

- `probe_sina_ready` 在有任一 `TARGET_PRESENT` 时仍记录 `ready`，但遇到 `HTTP_429`
  时状态为 `THROTTLED`，标签“新浪抽查 n/6 · 限流等待”，并保留已写合格检查点。
- `run_version` 的唯一放行条件是 `probe.status == "PROCEED"`；`WAIT`/`THROTTLED`
  都抛 `ProbeWait`，不会进入 `collect_spot`、腾讯或公告。
- `retry_after_seconds` 仍回传 scheduler，下一次允许检查时间由槽位冷却与
  `Retry-After` 的较大者决定。
- 回归：`test_probe_429_after_a_hit_keeps_checkpoint_but_never_proceeds`、
  `test_run_version_throttled_probe_skips_full_collection`。

### 2.2 P1：手动补跑受固定调度窗口限制

- 新增显式授权入口 `etf_watchlist_scheduler --manual --date YYYY-MM-DD`
  （只有 `--manual` 或只有 `--date` 都被 argparse 拒绝）；`--date` 必须是日历内、
  不晚于今天的交易日。
- 手动 poll 使用 `slot="manual"`，不受固定窗口、`pending.target`、首轮历史、
  冷却或重试上限限制，仍走同一 `daily.lock_state` 运行锁、`PATHS.check_writer`
  托管写身份检查、回滚暂停、人工复核与最新交付校验。
- `run_production(..., manual=True)` 给 daily 传 `--manual`；daily 的 `--manual`
  只解除“scheduled target superseded”的活跃日检查，`--scheduled` 的回滚保护、
  `--publish` 的版本/复核/摘要验收与成功时不清 `rollback.json` 均保留。
- 手动失败回执记录 `manual=true`、`slot=manual`，不自动产生轮询；不覆盖其它目标
  的 `pending`。
- 回归：`test_manual_poll_uses_explicit_target_outside_scheduled_window`、
  `test_manual_poll_rejects_invalid_target_and_keeps_publish_protections`、
  `test_manual_poll_still_refuses_open_price_review`；原有运行锁/路径守卫测试仍通过。

### 2.3 P1：21:05 / 21:35 槽位被 30 分钟冷却与秒级偏差跳过

- 普通冷却从 `slot.scheduled_at`（槽位预定时刻）起算，不从实际迟到的
  `local` 秒数起算。21:05 失败后 `next_retry_at=21:35:00`，21:35 槽位可执行；
  20:30 迟到 9.8 秒也不会把 21:00 门槛推到 21:00:09.8。
- 长 `Retry-After` 仍以 `local + seconds` 延长，避免无视限流。
- 回归：`test_scheduler_cooldown_is_anchored_to_slot_time_not_late_seconds`、
  `test_scheduler_retry_after_still_extends_the_slot_cooldown`。

### 2.4 P2 独立分支（不进入本候选）

已合并 P0/P1 修复到 `v2.2/p2-anchor-close-shadow`，并修正统计：

- 同日状态用阻塞优先的单一 `status`（`CONFLICT` > `INCOMPLETE` >
  `NOT_COMPARABLE` > `PASS`），`pass_days` 与 `conflict_days` 互斥，不再同日双计；
- `by_provider` 按供应商独立统计；混合供应商时顶层不提供汇总 `dates`/`totals`，
  `revised`/摘要/请求数不跨供应商合并；
- 新增 `calendar`、`required_sessions` 连续交易日覆盖校验，缺交易日、非交易日、
  重复日期、无完整记录日全部显式列出；无日历则覆盖未验证（`complete=false`）。
- 回归：`test_study_summary_keeps_providers_separate_and_never_double_counts`、
  `test_study_summary_requires_a_contiguous_calendar_window`。
- P2 仍是影子、未实测 20 日（TuShare token 无 `fund_daily` 权限 40203，
  无合规本地 TDX ETF 包），不迁移来源；重跑真实证据需新授权/新权限。

### 2.5 PR #16 复核回归（d47dcf6 之后，仅 P1）

附件 `test_watchlist_rc16_regressions.py` 与 `AKsignal-PR16-review.patch` 的逐项复核：

- **Web 已交付识别**：`progress.project` 原先把 `state/latest`（符号链接）直接传给
  `delivery.verify_published`；验证器要求版本路径位于 `versions/` 下，导致已交付
  被误判为 `SETTLING`。修正为先 `resolve(strict=True)` 再以真实版本目录调用
  `verify_published`（不绕过摘要校验；报告内容被改后再次变为非 `DELIVERED`）。
- **跨日手动与自动重试隔离**：手动目标日 B 会写共享 `scheduler/current.json`，
  随后目标日 A 的自动重试读到 B 而连续 `TARGET_MISMATCH`。修正为当 current 是
  另一目标日的手动回执、而 `pending.target` 仍绑定 A 时，从 A 自己的
  `_latest_attempt(state, A)` 恢复 prior，再继续原有 pending/冷却/槽位门控；
  A 的 21:05/21:35/22:30/次日 08:40 四个补拉全部恢复。
- **手动不是 20:30 首轮证据**：daily 的 manual 运行也带 `--scheduled`；scheduler
  的 `_initial_started` 重新要求 run 回执 `attempt.scheduled` 且**非**
  `attempt.manual`。仅手动回执不能解锁自动重试：下一次自动槽位返回
  `NO_INITIAL_ATTEMPT`；手动-only 结果 `next_check_at=null`、`manual_required=true`，
  进度相位为 `MANUAL_REQUIRED`（`pending.manual_required` + `attempted_slots={"manual"}`）。
- **正式回归测试**：`tests/research/test_watchlist_rc16_regressions.py` 已纳入正式
  测试集。在未修正的 `d47dcf6` 上实测 **3 failed**，应用补丁后 **3 passed**；
  修正前失败点为 `SETTLING != DELIVERED`、4 个自动槽位全 `TARGET_MISMATCH`、
  手动后 21:35 仍触发了自动 run。修正后全量 `make verify` 通过（见下）。
- 范围：只改 `src/research/etf_watchlist_progress.py` 与
  `src/research/etf_watchlist_scheduler.py` 的上述回归点及正式测试；未修改 P2 分支、
  未新增功能或数据源。

## 3. 验证结果

| 检查 | 结果 |
|---|---|
| `ruff check src scripts tests` | 通过 |
| `PYTHONPATH=scripts/offline .venv-verify/bin/python -m pytest -q tests` | **869 passed, 17 subtests passed** |
| `tests/research/test_watchlist_rc16_regressions.py` | 修正前 3 failed → 修正后 3 passed |
| `python -m scripts.maintenance.check_runtime` | Runtime imports and Parquet round trip OK |
| 版本一致性（`tests/test_release_version.py`） | 通过（VERSION / pyproject / uv.lock = 2.2.0） |
| 远端 GitHub Actions（PR #16 to main） | `Engineering baseline` 完整通过（最终以 PR #16 最新 run 为准） |

完整离线命令（未联网、未触达生产）：

```bash
.venv-verify/bin/python -m ruff check src scripts tests
PYTHONPATH="$PWD/scripts/offline" .venv-verify/bin/python -m pytest -q tests
```

## 4. 发布与激活边界

- 当前只提交/推送候选分支并开 PR，**不合并 main**；
- 合并后仍需按 `docs/WATCHLIST_RUNTIME.md` 另行授权：激活本版本托管 runtime，
  并把 DSH 投递时点扩为 `20:30、21:05、21:35、22:30`（周一至周五）、
  `08:40`（周二至周六）。在这之前，定时 DSH 仍只有 20:30 单次投递；
- 手动补跑仅在用户明确说「重跑 ETF 观察池」后执行一次，并必须显式传
  `--manual --date <目标日>`；不改变生产 `latest`、runtime 或 DSH 任务。

## 5. 合并前结论

**本地候选验证通过，远端完整 CI 通过，暂无阻塞项；建议进入评审。**
2026-12-30 已在 PR #16 的 GitHub Actions `Engineering baseline` 完成全量验证：
run `52685277411`（commit `d34560d`）为 success。本报告随后更新时，同一 PR 的
后续 run（包括本次复核修正提交）会再次执行相同 workflow 检查最终提交；最终结果
以 PR #16 最新 checks 为准。
