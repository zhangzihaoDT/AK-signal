# ETF Adjusted Price Pipeline V1.1 — P3.1/P3.2 shadow pilot

Scope: 30-slot engineering cohort and resumable SDK collection. Not a change to
the official ETF data source or production HPR route; no full-market backfill,
incremental adjustment-version certification, strategy execution or publication.

## P3.1: evidence-backed cohort

| Primary stratum | Slots | Required evidence |
|---|---:|---|
| baseline | 5 | prior validated local archive: 513290.SH, 159502.SZ, 159509.SZ, 517380.SH, 520700.SH |
| recent_listing | 5 | verified listing inside the 2Y window |
| dividend | 4 | dividend event date and issuer/exchange notice |
| split | 3 | unit conversion/split date and issuer/exchange notice |
| suspension | 3 | suspension date and exchange/issuer notice |
| domestic_equity | 2 | verified product type |
| cross_border | 2 | verified product type |
| bond | 2 | verified product type |
| money | 2 | verified product type |
| commodity | 2 | verified product type |
| Total | 30 | 30 unique exchange-identified ETFs |

Each ETF has exactly one primary stratum (other traits may overlap). The selection
is deterministic by symbol within each stratum, not a statistical market sample.
Use the dated official listing roster and issuer/exchange notices to fill
`config/etf_adjusted_pilot_evidence.template.csv`. The local operator must confirm
identity/listing/stratum and supply the actual evidence URL. A URL is recorded as
an assertion, not independently authenticated by the code. Do not infer events
from ETF names or the 1,824 unverified Longbridge candidate universe. Keep input
evidence CSV and original notices locally. Baseline rows can be imported from the
existing V1.0 manifest with price/calendar hashes checked; don't duplicate them
in the CSV.

```bash
mkdir -p data/audits/etf_adjusted_pilot
# Populate evidence.csv with the 25 additional verified records; header template:
cp config/etf_adjusted_pilot_evidence.template.csv data/audits/etf_adjusted_pilot/evidence.csv
# Freeze the plan after adding evidence:
.venv/bin/python -m scripts.validation.collect_etf_adjusted_pilot prepare \
  --target 2026-11-30 \
  --evidence data/audits/etf_adjusted_pilot/evidence.csv \
  --baseline-manifest data/sources/etf_adjusted/v1.0/20261130/manifest.json \
  --plan data/audits/etf_adjusted_pilot/plan_20261130.json
```

A short plan is written with explicit missing slots and exit code 2. A normal run
requires all 30 slots. An explicitly authorized partial pilot is possible with
`--allow-incomplete-plan`; it never reports COMPLETE. Changes to the evidence
require a new plan filename and run ID.

## P3.2: bounded SDK collection

```bash
.venv/bin/python -m scripts.validation.collect_etf_adjusted_pilot collect \
  --plan data/audits/etf_adjusted_pilot/plan_20261130.json \
  --run-id pilot-01 --max-requests 80 --interval 1 --attempts 3 --backoff 2 --failure-limit 3
```

- Reuse project Longbridge quote_context and pinned SDK; read-only static_info and
  history_candlesticks_by_date, explicit Day / ForwardAdjust / Intraday.
- One whole 2Y window (or listing-to-target) per symbol: avoids concatenating
  separate adjustment versions within a series. SDK fields are serialized as
  strings to retain decimal precision; not claimed to be HTTP wire bytes.
- Serial requests, configurable minimum interval, bounded exponential backoff
  for SDK exceptions, consecutive-error circuit breaker and per-invocation
  SDK-operation budget (including static_info; SDK internal requests not counted).
  Defaults are conservative engineering choices, not provider limit guarantees.
  Exception class only in receipts; no credential or exception message logging.
- Raw response files are unique and saved before validation. Checkpoint records
  all attempts with request parameters and hashes; a valid identity or completed
  history is reused on resume. A checksum-recorded archived response can recover
  after interruption; uncommitted orphan files stay as evidence and may be
  re-requested. A mismatched saved hash stops reuse, never auto-overwrites.
- Incomplete or invalid results stay in the coverage receipt. Target-close
  missing is unavailable; interior gaps remain GAPPED, with no fill and no
  inferred suspension. Confirmed short listing is PARTIAL_LISTING. GAPPED
  successful series is retained for inspection, not called complete.
- Same run ID locks concurrent execution and pins plan and calendar hashes.
  Re-run the same command to resume after a budget/circuit stop. To re-fetch
  accepted histories or test a different provider revision, use a new run ID.
  No automatic fallback, no official directory mutation.

Candidate output:
`data/sources/etf_adjusted/v1.1/pilot/YYYYMMDD/<run-id>/`.
Includes frozen plan/calendar, raw SDK field archives, checkpoint, aggregate
identity response, capture.json, candidate manifest/CSV and collection_report.json.
Manifest retains V1.0 reader schema with collection_version=1.1; no new canonical
daily pointer or auto-discovery. On partial success, only valid target-date
series enter the candidate manifest; all selected symbols appear in the report.
Use the report status and manifest SHA-256 together; a failed rebuild is not a
new candidate. A run folder is a working checkpoint, not an immutable release.

## Acceptance (required locally before merge)

```bash
.venv/bin/python -m pytest -q tests/market_facts/test_etf_adjusted_plan.py \
  tests/market_facts/test_etf_adjusted_collect.py tests/market_facts/test_etf_adjusted.py \
  tests/exploration/test_etf_volume_watch_hpr.py
.venv/bin/python -m unittest discover -s .agents/skills/historical-payoff-ratio/tests
```

1. Freeze 30 evidenced unique identities. Run live SDK pilot with an authorized
   quota; verify exact target/session calendar, response hashes and count all
   30 rows including failures. Compare the baseline five on the same captured
   version; if prices changed, retain both versions and explain rather than
   assert historical equality across different adjustment anchors.
2. For dividends/splits, retain announcement evidence and compare adjustment
   behavior around events with independently sourced unadjusted/adjusted
   references. For suspension, compare missing dates with actual suspension
   notice, without removing expected sessions automatically. Record event
   case outcomes and unresolved differences separately.
3. Stop by request budget, resume the same run; confirm completed symbols make
   zero new SDK operations and all attempts/failed rows remain auditable.
   Measure actual elapsed time, SDK attempts, retry/error counts, effective
   account quota, throughput and real provider rate-limit behavior. A synthetic
   retry/circuit test does not certify provider throughput or permissions.
4. Run HPR explicitly against candidate manifest; verify no formula change,
   no automatic production switch, no mutation of V1.0 archive.

P3.3 full-market and P3.4 increment/revision/versioned atomic publication are
separate gates. P3.1 sample evidence gathering and P3.2 live validation still
require local source access; code or offline tests alone are not real acceptance.

SDK documentation: https://longbridge.github.io/openapi/python/reference_all/
