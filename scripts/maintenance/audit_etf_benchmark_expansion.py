"""Audit frozen-market reverse discovery, coverage, and evidence queues."""
import argparse
import csv
import json
import re
from collections import Counter, defaultdict
from pathlib import Path

from scripts.maintenance.build_etf_benchmark_master import exact_key, keyed, read_csv
from src.common.batch_release import atomic_json, fingerprint


def write_csv(path, fields, rows):
    with path.open('w', encoding='utf-8-sig', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def audit(snapshot, prior, universe, metadata, roster, evidence, output):
    master_file = 'etf_master.json'
    facts_file = 'etf_classification_facts.json'
    original = keyed(read_csv(universe), 'symbol')
    profiles = keyed(read_csv(metadata), 'symbol')
    exchange = {'SSE': 'SH', 'SZSE': 'SZ'}
    listed = keyed([{**r, 'symbol': f"{r['fund_code']}.{exchange[r['exchange']]}"}
                    for r in read_csv(roster)], 'symbol')
    old = keyed(json.loads((prior / master_file).read_text()), 'symbol')
    links = keyed(json.loads((snapshot / master_file).read_text()), 'symbol')
    facts = keyed(json.loads((snapshot / facts_file).read_text()), 'symbol')
    indexes = keyed(json.loads((snapshot / 'benchmark_master.json').read_text()), 'benchmark_id')
    index_facts = keyed(json.loads((snapshot / 'benchmark_faf_v1.3.json').read_text()), 'benchmark_id')
    additions = keyed(read_csv(evidence), 'symbol')
    assert links.keys() == facts.keys() == old.keys() | additions.keys()
    assert indexes.keys() == index_facts.keys()
    for symbol, fact in facts.items():
        link = links[symbol]
        if fact['classification_status'] == 'classified':
            assert link['relationship_sources'] and link['benchmark_id'] in indexes
            if fact['fact_source'] == 'benchmark':
                assert link['strategy'] == '被动跟踪'
                source = index_facts[link['benchmark_id']]
                assert all(fact[k] == source[k] for k in ('functional_category', 'functional_subcategory',
                                                           'functional_tags', 'methodology_revision'))
            else:
                assert fact['fact_source'] == 'product_override' and fact['classification_evidence_source']
    output.mkdir(parents=True, exist_ok=True)
    membership = []
    for symbol in sorted(original.keys() | old.keys()):
        before, after = original.get(symbol), old.get(symbol)
        if before and after:
            comparison = {k: profiles[symbol].get(k) for k in before}
            change = 'unchanged' if before == comparison else 'changed'
        else:
            change = 'added' if after else 'removed'
            comparison = None
        membership.append(dict(symbol=symbol, change=change,
                               old_raw=json.dumps(before, ensure_ascii=False, sort_keys=True),
                               compared_raw=json.dumps(comparison, ensure_ascii=False, sort_keys=True),
                               roster_member=symbol in listed,
                               evidence_sources=' | '.join(after['relationship_sources']) if after else '',
                               reason='watch_cohort_only' if after and not before else ''))
    write_csv(output / 'universe_diff_1824_to_1829.csv', list(membership[0]), membership)
    relation_changes = [
        dict(symbol=k, previous_benchmark_id=old.get(k, {}).get('benchmark_id', ''),
             benchmark_id=r['benchmark_id'], previous_status=old.get(k, {}).get('link_status', ''),
             status=r['link_status'], reported_benchmark=r['reported_benchmark'],
             reported_return_variants=' | '.join(r['reported_return_variants']),
             strategy=r['strategy'], evidence=' | '.join(r['relationship_sources']))
        for k, r in sorted(links.items())
        if (old.get(k, {}).get('link_status'), old.get(k, {}).get('benchmark_id')) !=
           (r['link_status'], r['benchmark_id'])
    ]
    write_csv(output / 'relationship_changes.csv', list(relation_changes[0]), relation_changes)

    search_scope = links.keys() | listed.keys()
    groups = defaultdict(set)
    candidates_by_index = defaultdict(set)
    verified_by_index = defaultdict(set)
    strategy_references = defaultdict(set)
    benchmark_terms = {
        key: {exact_key(name.removesuffix('指数')) for name in r['documented_names']}
        for key, r in indexes.items()
    }
    benchmark_terms['HSIL:HSI'] = {'恒生指数', '恒生etf', '恒生(qdii'}
    for symbol in sorted(search_scope):
        row = links.get(symbol, {})
        if row.get('benchmark_id'):
            if row['relationship_role'] == 'tracking_index':
                verified_by_index[row['benchmark_id']].add(symbol)
            else:
                strategy_references[row['benchmark_id']].add(symbol)
            if facts[symbol]['classification_status'] == 'classified':
                continue
            groups[('strategy_review_required', row['benchmark_id'])].add(symbol)
            continue
        if row.get('link_status') == 'out_of_scope':
            continue
        if row.get('reported_benchmark'):
            groups[(row['link_status'], row['reported_benchmark'])].add(symbol)
            continue
        names = [profiles.get(symbol, {}).get('name_cn', ''),
                 profiles.get(symbol, {}).get('name_en', ''), listed.get(symbol, {}).get('fund_name', '')]
        hits = set()
        for key, terms in benchmark_terms.items():
            for term in terms:
                if any(re.search(re.escape(term) + (r'(?![0-9])' if term[-1:].isdigit() else ''),
                                 exact_key(name)) for name in names):
                    candidates_by_index[key].add(symbol)
                    hits.add(key)
        if len(hits) == 1:
            group = ('verify_tracking_relationship', next(iter(hits)))
        elif hits:
            group = ('disambiguate_index_family', ' | '.join(sorted(hits)))
        else:
            # A complete index-like string can group research leads, never create an identity.
            stems = {m.group(0).rstrip() for name in names
                     for m in re.finditer(r'(?:中证|国证|上证|深证|恒生|标普|创业板|科创板)[^()（）]{1,28}?(?=ETF|指数|交易型)',
                                          name, re.I)}
            group = ('name_lead', next(iter(stems))) if len(stems) == 1 else ('no_index_hint', '')
        groups[group].add(symbol)
    queue = [dict(task_type=kind, index_hint=hint, etf_count=len(symbols), symbols=' | '.join(sorted(symbols)))
             for (kind, hint), symbols in sorted(groups.items(), key=lambda item: (-len(item[1]), item[0]))]
    write_csv(output / 'index_review_queue.csv', list(queue[0]), queue)
    reverse = [dict(benchmark_id=k, index_name=r['index_name'], method_source=r['methodology_source'],
                    verified_products=len(verified_by_index[k]), verified_symbols=' | '.join(sorted(verified_by_index[k])),
                    strategy_reference_symbols=' | '.join(sorted(strategy_references[k])),
                    pending_name_leads=len(candidates_by_index[k]),
                    pending_symbols=' | '.join(sorted(candidates_by_index[k])))
               for k, r in indexes.items()]
    write_csv(output / 'reverse_index_coverage.csv', list(reverse[0]), reverse)

    eligible = sum(r['link_status'] != 'out_of_scope' for r in links.values())
    linked = sum(bool(r['benchmark_id']) for r in links.values())
    inherited = sum(r['fact_source'] == 'benchmark' for r in facts.values())
    classified = sum(r['classification_status'] == 'classified' for r in facts.values())
    backlog = [r for r in old.values() if r['link_status'] == 'index_not_registered']
    outstanding = [r for r in backlog if links[r['symbol']]['link_status'] != 'linked']
    registry_scope = len(indexes) + len({r['reported_benchmark'] for r in outstanding})
    def ratio(n, d):
        return {'numerator': n, 'denominator': d, 'rate': n / d if d else None}
    result = dict(
        input_symbols=len(original), previous_snapshot_symbols=len(old), current_snapshot_symbols=len(links),
        universe_changes=dict(Counter(r['change'] for r in membership)), exchange_roster_symbols=len(listed),
        reverse_scan_symbols=len(search_scope), confirmed_reverse_additions=len(additions),
        reverse_products_outside_prior=sorted(additions.keys() - old.keys()),
        prior_index_backlog=len(backlog), prior_index_backlog_completed=len(backlog) - len(outstanding),
        outstanding_prior_products=[r['symbol'] for r in outstanding],
        metrics={'benchmark_coverage': ratio(linked, eligible),
                 'methodology_coverage': ratio(len(indexes), registry_scope),
                 'inheritance_rate': ratio(inherited, linked),
                 'classification_coverage': ratio(classified, eligible)},
        review_tasks=len(queue), unresolved_index_hint_tasks=sum(r['task_type'] == 'no_index_hint' for r in queue),
        candidate_asset_status='PARTIAL' if classified < eligible else 'COMPLETE',
    )
    audits = ['universe_diff_1824_to_1829.csv', 'relationship_changes.csv', 'index_review_queue.csv',
              'reverse_index_coverage.csv']
    result['output_sha256'] = {name: fingerprint(output / name) for name in audits}
    result['input_sha256'] = {str(p): fingerprint(p) for p in
                             (snapshot / 'manifest.json', prior / 'manifest.json', universe, metadata, roster, evidence)}
    atomic_json(output / 'expansion_audit.json', result)
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ('snapshot', 'prior', 'universe', 'metadata', 'roster', 'evidence', 'output'):
        parser.add_argument('--' + arg, type=Path, required=True)
    print(json.dumps(audit(**vars(parser.parse_args())), ensure_ascii=False, indent=2))
