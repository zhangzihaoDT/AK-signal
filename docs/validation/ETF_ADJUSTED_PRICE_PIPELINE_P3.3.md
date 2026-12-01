# ETF Adjusted Price Pipeline V1.1 — P3.3 shadow backfill

The backfill denominator is a frozen official SSE/SZSE ETF roster, including
cross-border, bond, money-market and commodity ETFs. The initial run uses the
2026-11-27 local roster snapshot for both the observation target and the roster
cutoff. It covers the two-year HPR window or verified listing-to-target history.
Historical roster delistings before that snapshot are outside this run's scope.

```bash
.venv/bin/python -m scripts.validation.collect_etf_adjusted_backfill prepare \
  --target 2026-11-27 \
  --roster-manifest data/reference/etf_universe/20261127/manifest.json \
  --listing-evidence data/audits/etf_adjusted_pilot/pr2-e2b8029/evidence.csv \
  --plan data/audits/etf_adjusted_backfill/plan_20261127.json

.venv/bin/python -m scripts.validation.collect_etf_adjusted_backfill collect \
  --plan data/audits/etf_adjusted_backfill/plan_20261127.json \
  --run-id p33-roster-01 --max-requests 80
```

The optional listing-evidence CSV uses the P3.1 identity columns. Only verified
exchange or issuer listing dates belong in it. The roster digest and evidence
digest are pinned at plan creation. Missing listing dates remain in the report
as `LISTING_DATE_UNVERIFIED` and use no SDK operations. A revised evidence set
requires a new plan and run ID.

The collector uses the P3.2 checkpoint, serial pacing and retry handling.
Re-running the same command with the same plan and run ID reuses accepted series.
An incomplete run writes a receipt and returns 2. Inspect its SDK stop reason and
coverage before scheduling another bounded invocation.

Candidate data and the coverage receipt are stored under
`data/sources/etf_adjusted/v1.1/backfill/YYYYMMDD/<run-id>/`. The denominator
includes every roster row, including blocked, unavailable and pending entries.
Review both target-close availability and complete session coverage against that
denominator before claiming market-wide acceptance. These files are explicit
candidate inputs. Production routing and the V1.0 archive use their existing
paths. Versioned atomic publication belongs to P3.4.

## Initial local receipt

The 1,719-row roster contains 938 SSE and 781 SZSE ETFs. The first frozen plan
had 784 verified listing dates. An 80-operation SDK slice completed 40 ETF
windows in 81.537 seconds, with zero retries or request failures. The receipt
records 744 eligible rows pending the next budget and 935 rows pending evidence.
HPR V1.4.1 calculated all 40 candidate rows. The batch is PARTIAL.

The [SSE 2025 statistical yearbook, fund listing table](https://www.sse.com.cn/aboutus/publication/yearly/documents/c/10801255/files/02acb566841a48f0b2ca8941c73f4541.pdf#page=205)
provided 571 additional listing dates matched to the same roster. They are
included in the separately frozen local plan `plan_20261127_yearbook.json`.
That plan has 1,355 eligible identities and 364 remaining listing gaps.
