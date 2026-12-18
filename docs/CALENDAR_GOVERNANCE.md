# 有界交易日历的核验和续期

在仓库根目录运行 `make calendar-check`。独立工作树先执行 `make install`，再用
`make calendar-check PYTHON=.venv-verify/bin/python`。命令只读本地文件，不请求行情、不写指针。
默认取上海本地日期，传 `AS_OF=2027-01-01` 可演练跨年，不改变实际时钟或生产目标日。

| 标识 | 文件与用途 |
|---|---|
| SSE_A | `config/a_share_calendar.json`，按上交所公告维护，供 Registry 判断最近完整交易日 |
| XSHG | `config/market_calendars/XSHG.json`，沪深交易时段、观察池和 IC 日历代理 |
| XHKG | `config/market_calendars/XHKG.json`，香港证券市场，独立于沪深日历及互联互通安排 |

检查按市场输出覆盖起止、摘要和剩余自然日。到期前 30 天至截止日显示 EXPIRING，仍可使用。
越界 EXPIRED / NOT_STARTED、文件或证据 INVALID、沪深两表截止日或重叠交易日不一致均返回非零。
其他市场继续输出自身状态。提醒随检查输出，未增加调度、外部推送或自动续期。
每年 12 月和发布前检查一次，出现提醒后跟踪至验收通过。

## 香港年度复核

2027 年参照 [港交所 CT/077/26 通告](https://www.hkex.com.hk/-/media/HKEX-Market/Services/Circulars-and-Notices/Participant-and-Members-Circulars/SEHK/2026/cc_SEHK_CT_077_2026.pdf) 两页。
[复核输入](../config/calendar_reviews/XHKG-2027.json) 包含公告原件 SHA-256、前版日历内容摘要、13 个工作日假期及 3 个半日市。
248 个交易日中，2 月 5 日、12 月 24 日及 12 月 31 日为半日市。延用独立规则模型的香港本地时间
12:00 / 16:00 收市标记，不据此认证收市竞价实际结束时刻、临时停市或行情到达时间。

1. 取得下一年港交所证券市场通告，独立复核日期及原件摘要。在 `config/calendar_reviews/XHKG-年份.json` 登记来源和前一版内容摘要。
2. 从上一年度正式基线运行以下命令。已续期的年度不能重复追加。命令仅生成独立候选，输出须为仓库外独立目录，禁止空路径、当前目录、仓库及其父目录、覆盖旧候选或跳年。

```sh
make calendar-stage-hk PYTHON=.venv-verify/bin/python CALENDAR_YEAR=2027 CALENDAR_OUT=/tmp/aksignal-hk-2027-review
```

3. 对照公告逐日检查候选，与锁定的 exchange_calendars 规则模型核对每一交易日和收市时刻。两者不一致时停止，排查公告修订或模型版本。
4. 在隔离分支评审候选，确认历史交易日、收市时刻及旧版本摘要不变。仅纳入香港文件及复核输入。执行 `make calendar-check` 和 `make verify` 后按 Git 变更流程批准合入。回退时成对恢复前版日历和复核输入，不能把失效年度当作可用。

## 沪深 P5.1B

等待正式交易所公告。届时核对沪深安排，使用已有 `make watchlist-calendar-stage` 和已复核年度时段输入在隔离目录准备 XSHG 候选，另行维护 SSE_A 的公告、覆盖和摘要。核对历史不变、年度完整性、首个交易日及重叠区间一致后一起验收。不得用香港日历、普通工作日或上一年安排替代。
