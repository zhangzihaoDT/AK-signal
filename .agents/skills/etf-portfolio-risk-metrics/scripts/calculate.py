#!/usr/bin/env python3
"""Deterministic, offline ETF portfolio metrics from aligned daily total-return prices."""
import argparse
import json
from pathlib import Path
import numpy as np
import pandas as pd


def calculate(prices, weights, benchmark='HS300', rebalance='daily', annualization=252,
              risk_free_rate=0.0, target_return=0.0, missing='error', start=None, end=None):
    if not isinstance(weights, dict) or not weights:
        raise ValueError('weights must be a nonempty object')
    if any(isinstance(x, bool) or not isinstance(x, (int, float)) for x in weights.values()):
        raise ValueError('weights must be numeric fractions')
    w = pd.Series(weights, dtype=float)
    if not np.isfinite(w).all() or (w < 0).any() or not np.isclose(w.sum(), 1, atol=1e-9, rtol=0):
        raise ValueError('long-only weights must sum to 1')
    w = w[w > 0] / w[w > 0].sum()
    if annualization <= 0 or not np.isfinite(annualization):
        raise ValueError('annualization must be positive')
    if any(not np.isfinite(x) or x <= -1 for x in (risk_free_rate, target_return)):
        raise ValueError('annual effective rates must be finite and > -1')
    if rebalance not in ('daily', 'monthly', 'buy_and_hold') or missing not in ('error', 'intersection'):
        raise ValueError('invalid rebalance or missing policy')
    if prices.columns.duplicated().any():
        raise ValueError('duplicate columns')
    p = prices.copy()
    p.index = pd.to_datetime(p.index, errors='raise')
    if p.index.hasnans or p.index.has_duplicates or p.index.tz is not None or not (p.index == p.index.normalize()).all():
        raise ValueError('dates must be unique, nonmissing, timezone-naive session dates')
    cols = list(dict.fromkeys([*w.index, benchmark]))
    absent = set(cols) - set(p.columns)
    if absent:
        raise ValueError(f'missing symbols: {sorted(absent)}')
    p = p.sort_index().loc[:, cols]
    if start is not None:
        p = p.loc[p.index >= pd.Timestamp(start)]
    if end is not None:
        p = p.loc[p.index <= pd.Timestamp(end)]
    p = p.apply(pd.to_numeric, errors='raise')
    a = p.to_numpy(dtype=float)
    if np.isinf(a).any() or ((p <= 0) & p.notna()).any().any():
        raise ValueError('prices must be finite and positive')
    n_input = len(p)
    missing_counts = {k: int(v) for k, v in p.isna().sum().items()}
    if any(missing_counts.values()) and missing == 'error':
        raise ValueError(f'missing prices: {missing_counts}; use intersection explicitly if appropriate')
    p = p.dropna()
    if len(p) < 3:
        raise ValueError('need >=3 aligned prices (>=2 returns)')
    r = p.pct_change(fill_method=None).iloc[1:]
    if not np.isfinite(r.to_numpy()).all():
        raise ValueError('nonfinite returns')
    asset_r = r.loc[:, w.index]
    if rebalance == 'daily':
        nav = pd.Series(np.r_[1., (1 + asset_r.dot(w)).cumprod().to_numpy()], index=p.index)
    elif rebalance == 'buy_and_hold':
        nav = (p.loc[:, w.index] / p.loc[:, w.index].iloc[0]).dot(w)
    else:
        # Rebalance at the close of the last observed session in each completed month;
        # next session's return uses the reset target weights, without look-ahead prices.
        holdings = w.to_numpy(copy=True)
        values = [1.0]
        for i, (_, row) in enumerate(asset_r.iterrows(), start=1):
            if i >= 2 and p.index[i-1].to_period('M') != p.index[i].to_period('M'):
                holdings = holdings.sum() * w.to_numpy()
            holdings = holdings * (1 + row.to_numpy())
            values.append(float(holdings.sum()))
        nav = pd.Series(values, index=p.index)
    if not np.isfinite(nav).all() or (nav <= 0).any():
        raise ValueError('invalid portfolio NAV')
    pr = nav.pct_change(fill_method=None).iloc[1:]
    br = r[benchmark]
    n = len(pr)
    days = (nav.index[-1] - nav.index[0]).days
    rf = np.expm1(np.log1p(risk_free_rate) / annualization)
    mar = np.expm1(np.log1p(target_return) / annualization)
    vol = float(pr.std(ddof=1) * np.sqrt(annualization))
    down = float(np.sqrt(np.mean(np.minimum(pr - mar, 0)**2)) * np.sqrt(annualization))
    cagr = float(np.expm1(np.log(nav.iloc[-1] / nav.iloc[0]) * 365.25 / days))
    mdd = float((nav / nav.cummax() - 1).min())
    bv = float(br.var(ddof=1))
    # Treat numerical residue from constant series as zero risk.
    eps = 1e-12
    def ratio(a, b):
        return float(a / b) if np.isfinite(a) and np.isfinite(b) and abs(b) > eps else None
    metrics = {
        'total_return': float(nav.iloc[-1] / nav.iloc[0] - 1),
        'cagr': cagr,
        'annualized_volatility': vol,
        'sharpe_ratio': ratio((pr-rf).mean()*annualization, vol),
        'sortino_ratio': ratio((pr-mar).mean()*annualization, down),
        'max_drawdown': mdd,
        'calmar_ratio': ratio(cagr, abs(mdd)),
        'beta': float(pr.cov(br) / bv) if br.std(ddof=1) > eps and bv > 0 else None,
        'correlation': float(np.clip(pr.corr(br), -1, 1)) if pr.std(ddof=1) > eps and br.std(ddof=1) > eps else None,
    }
    for k, v in metrics.items():
        if v is not None and not np.isfinite(v):
            metrics[k] = None
    warnings = []
    if n < annualization:
        warnings.append('Less than one trading year; annualized metrics are extrapolations.')
    if n_input != len(p):
        warnings.append('Intersection removed sessions; returns may span multiple days; annualization and cross-market correlation can be distorted.')
    warnings.append('No calendar completeness, FX, distribution or session-close timing validation; verify inputs upstream.')
    return {'schema_version':'1.0', 'metrics':metrics, 'metadata':{
        'benchmark':benchmark, 'weights':{k:float(v) for k,v in w.items()}, 'rebalance':rebalance,
        'requested_start':start, 'requested_end':end, 'start':str(p.index[0].date()), 'end':str(p.index[-1].date()),
        'calendar_days':days, 'observations':n, 'input_price_rows':n_input,
        'aligned_price_rows':len(p), 'dropped_price_rows':n_input-len(p), 'missing_counts':missing_counts,
        'missing_policy':missing, 'periods_per_year':annualization, 'risk_free_rate':risk_free_rate,
        'target_return':target_return, 'cagr_day_basis':365.25, 'costs_included':False,
        'warnings':warnings, 'undefined_metrics':[k for k,v in metrics.items() if v is None]}}


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--prices', required=True, help='wide CSV: date,ETF columns,benchmark')
    ap.add_argument('--weights', required=True, help='JSON object or path to JSON file')
    ap.add_argument('--benchmark', default='HS300')
    ap.add_argument('--rebalance', choices=['daily','monthly','buy_and_hold'], default='daily')
    ap.add_argument('--annualization', type=int, default=252)
    ap.add_argument('--risk-free-rate', type=float, default=0.)
    ap.add_argument('--target-return', type=float, default=0.)
    ap.add_argument('--missing', choices=['error','intersection'], default='error')
    ap.add_argument('--start'); ap.add_argument('--end'); ap.add_argument('--output')
    args = ap.parse_args()
    try:
        ws = args.weights.strip()
        weights = json.loads(ws if ws.startswith('{') else Path(ws).read_text(encoding='utf-8'))
        # Detect duplicate CSV headers before pandas silently renames them.
        import csv
        with open(args.prices, encoding='utf-8-sig', newline='') as f:
            header = next(csv.reader(f))
        if len(header) != len(set(header)):
            raise ValueError('duplicate CSV headers')
        p = pd.read_csv(args.prices, index_col='date', encoding='utf-8-sig')
        result = calculate(p, weights, args.benchmark, args.rebalance, args.annualization,
                           args.risk_free_rate, args.target_return, args.missing, args.start, args.end)
        out = json.dumps(result, indent=2, ensure_ascii=False, allow_nan=False)
        if args.output:
            Path(args.output).write_text(out+'\n', encoding='utf-8')
        print(out)
    except (ValueError, TypeError, KeyError, OSError, StopIteration) as e:
        ap.exit(2, f'ERROR: {e}\n')

if __name__ == '__main__':
    main()
