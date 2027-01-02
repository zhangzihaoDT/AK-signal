# AKsignal V2.2 P1 · DSH 有条件补跑、按缺口续采与看板进度

> **后续状态（2026-12-31）**：09:45（Asia/Shanghai）用 `schedule_list` 只读核实五条 DSH 投递任务均已 active；`current.json` 指向 `adefbeef7fb63012f45e26effe94f3270786b65a`（2.2.0）。V2.2.1 尚未激活，启用须另行授权切换托管 runtime，无需扩展投递时点或新建/修改 DSH 任务。下文保留当时验收记录，其中“上线前扩展 DSH / 仍为 20:30 单次投递”的步骤已失效；当前操作以[运行手册](../WATCHLIST_RUNTIME.md)为准。只读核验未验证实际投递。

2026-12-30 · 基于 P0（`v2.2/p0-diagnostics-probe`）· 代码就绪，未激活生产

## 交付

1. **确定性时点**：新增 `src/research/etf_watchlist_schedule.py`。一个目标交易日
   固定映射为上海时间 `20:30 / 21:05 / 21:35 / 22:30 / 次日 08:40` 五个槽位
   （周五目标的末次是周六 08:40）。每个槽位有 10 分钟迟到窗口；窗口之外只读退出。
   没有定时器、sleep 或新常驻服务，仍由 DSH 投递触发。
2. **只处理已开始的同一目标**：`etf_watchlist_scheduler.poll` 读取上次回执、
   `scheduler/pending.json`、`scheduler/<目标>/*.json` 槽位回执与
   `runs/<目标>/*.json` 的首轮证据。重试/末次槽位只有在原 20:30 首轮已开始、
   目标未交付、允许重试、冷却已过、`pending.target` 与本次目标一致时才调用 daily。
   目标切换时 `TARGET_MISMATCH` / `NO_INITIAL_ATTEMPT` 退出，不把新一天算旧任务的
   补跑；重复触发同一槽位返回 `ALREADY_ATTEMPTED`；同一目标最多 1 次首轮 +
   4 次补拉。
3. **既有门控保留**：回滚暂停 `ROLLBACK_HOLD`；最新交付 `verify_published` 通过后
   后续投递零行情请求；未决人工复核 `WAITING_REVIEW`；`NON_RETRYABLE` 不重试；
   22:30 先写一次逾期 `alerts/<目标>.json`，再执行符合条件的补拉；状态锁/托管身份
   仍由 `PATHS.check_writer` 与 `lock_state` 检查。回执增加 `slot`（保留五位槽位名）、
   `scheduled_at`、`next_retry_at`、`next_check_at`、`manual_required`。
4. **按缺口续采**：P0 已使合格目标日检查点跳过新浪抽样并只补缺失/过期证据；
   P1 的重试继续复用同一 capture 目录与台账。合格样本/回执不会被重取或原地改写；
   历史原始证据、317/317 质量门、公告与腾讯验收、发布校验均未放宽。
5. **只读进度**：新增 `src/research/etf_watchlist_progress.py`，只读
   `last_run.json`、`progress.json`、scheduler 回执/`pending.json` 与
   `latest/release.json`。投影包含正式数据日、目标日、阶段、新浪抽查
   `ready/total`、腾讯及公告是否已检查、`earliest_retry_at`、`next_check_at`、
   `manual_required`；没有后续 DSH 投递时明确“待人工处理”。
   Web 目录卡片显示摘要，`GET /api/products/etf-volume-watch/progress` 返回 JSON，
   `/api/products/etf-volume-watch` 与目录快照也带 `watchlist_progress`。
   打开页面不采集、不写盘、不切换版本。
6. **Retry-After**：P0 的 `sina_probe/v1` 记录 `retry_after_seconds`，daily 失败结果
   将其带回 `retry_after_seconds`，scheduler 取 30 分钟冷却与 Retry-After 的较大者。

## 验收对照

| 场景 | 观察结果 |
|---|---|
| 20:30 冷启动 6 只均旧 | P0 `SINA_PROBE_WAIT`，`probe.ready=0/6`，`next_check_at=21:05`，腾讯/公告未跑 |
| 重复投递 | 同槽位 `ALREADY_ATTEMPTED`，无第二次 daily 调用 |
| 21:05 触发但首轮未开始 | `NO_INITIAL_ATTEMPT`，不启动、不误推新目标 |
| 21:05 触发且原目标失败可重试 | `slot=2105`，仍为目标日 12-02，下一次 21:35 |
| 22:30 触发 | 写一次逾期告警后补拉；下一检查是次日 08:40 |
| 次晨 08:40 | 处理前一自然日同一目标（周五→周六）；无更多槽位时 `manual_required=true` |
| NON_RETRYABLE | 后续槽位 `RETRY_SKIPPED`，只保留逾期告警，不调用 daily |
| 已交付后触发 | `verify_published` 通过，`WAITING`，零行情请求 |
| 删除/改写 pending 目标 | `TARGET_MISMATCH`，不执行补拉 |
| 保留旧数据 | `latest` 与已发布版本不被改写，失败后仍显示上一正式数据日 |

## 回归

- `tests/research/test_etf_watchlist_retry.py`：五槽位/迟到窗口/周五周六、首轮前提、
  槽位去重、目标切换、pending 绑定、非可重试、已交付零请求、进度投影
  （0/6 等待、下次检查、待人工处理、已交付）。
- `tests/webapp/test_webapp.py`：目录卡片进度与 `/api/products/etf-volume-watch/progress`。
- 更新 `tests/research/test_etf_watchlist_daily.py` 中原“20:30 单次 + 任意时刻 poll”
  的断言为槽位语义；原 `test_runtime_foundation.py` 的路径守卫回归保持通过。

## 激活边界

本 PR 不改托管版本、`current.json`、DSH 自动化任务或生产 `latest`。
`docs/WATCHLIST_RUNTIME.md` 的“V2.2 P1 条件补跑”列明激活顺序：先隔离验证，再激活
托管版本，随后另行授权把 DSH 投递时点扩为 20:30 / 21:05 / 21:35 / 22:30（周一至周五）
与 08:40（周二至周六）。在多时点 DSH 任务生效前，生产仍是 20:30 单次投递。

## 上线前修正（2026-12-30）

- **手动补跑不再受固定槽位限制**：`etf_watchlist_scheduler --manual --date YYYY-MM-DD`
  显式授权一次手动补跑，走同一托管 runtime 与 scheduler 运行锁。目标日必须显式传入、
  在交易日历内且不晚于今天；不要求首轮历史/`pending`/冷却/重试上限，但仍检查回滚暂停、
  未决人工复核、最新交付校验和托管写身份。daily 增加 `--manual`：只解除
  “scheduled target superseded”的活跃日检查，仍保留 `--scheduled` 的回滚保护、
  `--publish` 的版本/复核/摘要验收，成功不会清 rollback.json（因仍为 scheduled）。
- **冷却改为槽位锚定**：30 分钟（`DELIVERY_VERIFY` 2 分钟）从本槽位 `scheduled_at`
  起算，而不是迟到 poll 的实际秒数；21:05 与 21:35 在窗口内可达。超过 30 分钟的
  `Retry-After` 仍延后下一次检查。
- **P0 429 命中即停**：探测中即使已有样本命中，只要出现 HTTP 429 就记
  `THROTTLED`（“新浪抽查 n/6 · 限流等待”），保留检查点并抛 `ProbeWait`；只有
  `status == PROCEED` 才进入全量采集。
- 新增加固测试：`test_scheduler_cooldown_is_anchored_to_slot_time_not_late_seconds`、
  `test_scheduler_retry_after_still_extends_the_slot_cooldown`、
  `test_manual_poll_uses_explicit_target_outside_scheduled_window`、
  `test_manual_poll_rejects_invalid_target_and_keeps_publish_protections`、
  `test_manual_poll_still_refuses_open_price_review`、
  `test_probe_429_after_a_hit_keeps_checkpoint_but_never_proceeds`、
  `test_run_version_throttled_probe_skips_full_collection`。
