"""Gate Expansion V2 and write ranked index and metadata-enrichment work queues."""
import argparse
import json
from collections import Counter, defaultdict
from pathlib import Path

from scripts.maintenance.audit_etf_benchmark_expansion import write_csv
from scripts.maintenance.build_etf_benchmark_master import exact_key, keyed, read_csv
from src.common.batch_release import atomic_json, fingerprint

SCOPE = {'SSE': 'SH', 'SZSE': 'SZ'}
CLASS_FIELDS = ('functional_category', 'functional_subcategory', 'functional_tags', 'classification_version')


def require(condition, message):
    if not condition:
        raise ValueError(message)


def table(path, rows):
    return keyed(json.loads(path.read_text(encoding='utf-8')), rows)


def rate(n, d):
    return {'numerator': n, 'denominator': d, 'rate': n / d if d else None}


def audit(snapshot, prior, queue_path, roster_path, universe_path, output):
    links = table(snapshot / 'etf_master.json', 'symbol')
    facts = table(snapshot / 'etf_classification_facts.json', 'symbol')
    master = table(snapshot / 'benchmark_master.json', 'benchmark_id')
    policies = table(snapshot / 'benchmark_faf_v1.3.json', 'benchmark_id')
    old_links = table(prior / 'etf_master.json', 'symbol')
    old_facts = table(prior / 'etf_classification_facts.json', 'symbol')
    old_master = table(prior / 'benchmark_master.json', 'benchmark_id')
    original = keyed(read_csv(universe_path), 'symbol')
    roster = keyed([{**r, 'symbol': f"{r['fund_code']}.{SCOPE[r['exchange']]}"}
                    for r in read_csv(roster_path)], 'symbol')
    expected = old_links.keys() | roster.keys()
    require(links.keys() == facts.keys() == expected and original.keys() <= links.keys(),
            'Security conservation failed')
    index_identities = {}
    for key, index in master.items():
        namespace = key.split(':')[0]
        for code in (index['index_code'], *index['alternate_codes']):
            require((namespace, code) not in index_identities, f'Duplicate index identity: {namespace}:{code}')
            index_identities[(namespace, code)] = key
    require(master.keys() == policies.keys() and old_master.keys() <= master.keys(), 'Invalid index coverage')

    confirmed = set()
    inherited = set()
    independent = set()
    by_index = defaultdict(set)
    for symbol, fact in facts.items():
        link = links[symbol]
        if link['link_status'] == 'linked':
            require(link['benchmark_id'] in master and bool(link['relationship_sources']),
                    f'Linked product missing index or source: {symbol}')
            by_index[link['benchmark_id']].add(symbol)
        if symbol in old_links:
            before = old_links[symbol]
            require(set(before['reported_return_variants']) <= set(link['reported_return_variants']),
                    f'Return version lost: {symbol}')
            require(set(before['relationship_sources']) <= set(link['relationship_sources']),
                    f'Source lost: {symbol}')
        if fact['classification_status'] != 'classified':
            continue
        confirmed.add(symbol)
        require(link['link_status'] == 'linked' and fact['classification_version'] == 'FAF V1.3' and
                link['benchmark_id'] == fact['benchmark_id'], f'Classification evidence gate failed: {symbol}')
        if fact['fact_source'] == 'benchmark':
            source = policies[link['benchmark_id']]
            require(link['strategy'] == '被动跟踪' and
                    all(fact[k] == source[k] for k in (*CLASS_FIELDS, 'methodology_revision')),
                    f'Inherited classification inconsistency: {symbol}')
            inherited.add(symbol)
        else:
            require(fact['fact_source'] == 'product_override' and fact['classification_evidence_source'] and
                    link['relationship_role'] == 'strategy_reference' and
                    (fact['functional_category'], fact['functional_subcategory']) == ('multi_strategy', '指数增强'),
                    f'Invalid product-level exception: {symbol}')
            independent.add(symbol)
    old_confirmed = {key for key, row in old_facts.items() if row['classification_status'] == 'classified'}
    require(old_confirmed <= confirmed and all(
        all(facts[k][f] == old_facts[k][f] for f in CLASS_FIELDS) for k in old_confirmed
    ), 'Previously confirmed classification changed')

    excluded = {k for k, link in links.items() if link['link_status'] == 'out_of_scope'}
    identity_verified = roster.keys() | {k for k, r in links.items() if r['relationship_sources'] and
                                         r['link_status'] not in ('out_of_scope', 'conflict')}
    require(not identity_verified & excluded and confirmed <= identity_verified, 'Identity denominator conflict')
    identity_pending = links.keys() - identity_verified - excluded
    denominator = len(identity_verified)
    delta_rows = []
    for key in sorted(roster.keys() - old_links.keys()):
        r = links[key]
        delta_rows.append(dict(symbol=key, exchange_name=roster[key]['fund_name'],
            v1_exclusion_reason='在交易所名册，缺席冻结Longbridge候选，V1产品证据输入未纳入',
            in_original_longbridge=key in original, v2_identity_status='verified_etf',
            benchmark=r['reported_benchmark'], strategy=r['strategy'], v2_link_status=r['link_status'],
            v2_classification_status=facts[key]['classification_status'],
            product_disclosure=' | '.join(r['relationship_sources'])))
    require(len(delta_rows) == 7 and all(row['product_disclosure'] for row in delta_rows), 'V1 scan difference incomplete')
    write_csv(output / 'scan_union_gap_7.csv', list(delta_rows[0]), delta_rows)

    names = {exact_key(name.removesuffix('指数')): key for key, row in master.items()
             for name in row['documented_names']}
    tasks = []
    metadata = []
    remaining = links.keys() - confirmed - excluded
    for row in read_csv(queue_path):
        symbols = set(row['symbols'].split(' | '))
        pending = sorted(symbols & remaining)
        if row['task_type'] == 'no_index_hint':
            for key in sorted(symbols):
                metadata.append(dict(symbol=key, name=links[key]['fund_name'],
                    identity_status='verified_etf' if key in identity_verified else 'pending',
                    metadata_status='resolved' if key in confirmed else 'needs_enrichment',
                    next_step='' if key in confirmed else '查产品披露的精确基准或非指数策略'))
            continue
        hint = row['index_hint']
        key = hint if hint in master else names.get(exact_key(hint.removesuffix('指数')), '')
        completed = sorted(symbols & confirmed)
        state = ('resolved' if not pending else
                 'methodology_verified_relationships_pending' if key else
                 'methodology_or_index_identity_required')
        if hint == '易盛郑商所能源化工指数A':
            state = 'special_methodology_required'
        rows = set(pending) & identity_verified
        tasks.append(dict(index_hint=hint, benchmark_id=key, source_task_type=row['task_type'],
                          evidence_readiness=state, original_candidates=len(symbols), newly_classified=len(completed),
                          remaining_candidates=len(pending), identified_remaining_etfs=len(rows),
                          max_coverage_contribution_pct=round(100 * len(rows) / denominator, 6),
                          pending_symbols=' | '.join(pending), classified_symbols=' | '.join(completed)))
    tasks.sort(key=lambda row: (-row['identified_remaining_etfs'], -row['remaining_candidates'], row['index_hint']))
    require(len(tasks) == 407 and len(metadata) == 439, 'Source queue transformation failed')
    queued = {s for r in tasks for s in r['pending_symbols'].split(' | ') if s}
    queued.update(r['symbol'] for r in metadata if r['metadata_status'] != 'resolved')
    require(queued == remaining, 'Unclassified securities missing from queues')
    write_csv(output / 'index_priority_queue.csv', list(tasks[0]), tasks)
    pending_tasks = [r for r in tasks if r['remaining_candidates']]
    write_csv(output / 'index_review_remaining.csv', list(tasks[0]), pending_tasks)
    write_csv(output / 'metadata_enrichment_queue.csv', list(metadata[0]), metadata)

    archive_dir = output / 'methodology_documents'
    archive = {path.stem.replace('_', ':', 1): path for path in sorted(archive_dir.glob('*')) if path.is_file()}
    evidence_manifest_path = output / 'provider_evidence_manifest.json'
    evidence_manifest = json.loads(evidence_manifest_path.read_text())
    provider_sources = defaultdict(list)
    for row in evidence_manifest['sources']:
        if row['status'] != 'retrieved':
            continue
        provider_sources[row['benchmark_id']].append(row['url'])
        folder = 'cni' if 'cnindex.com.cn' in row['url'] else 'csi'
        raw = output / 'provider_snapshots' / folder / row['relative_path']
        require(fingerprint(raw) == row['sha256'], f'Provider evidence hash mismatch: {raw}')
    contribution = []
    for key in master:
        linked = by_index[key]
        path = archive.get(key)
        new = linked & (confirmed - old_confirmed)
        is_new = key not in old_master
        if is_new:
            require(path and path.stat().st_size > 100 and
                    (path.suffix != '.pdf' or path.read_bytes().startswith(b'%PDF')),
                    f'Official methodology archive missing: {key}')
        contribution.append(dict(benchmark_id=key, index_name=master[key]['index_name'],
            newly_registered=is_new, linked_products=len(linked), new_classifications=len(new),
            coverage_contribution_pct=round(100 * len(new) / denominator, 6),
            inherited_products=len(linked & inherited), strategy_overrides=len(linked & independent),
            methodology_source=master[key]['methodology_source'],
            methodology_archive=str(path.relative_to(output)) if path else '',
            methodology_sha256=fingerprint(path) if path else '',
            reverse_provider_sources=' | '.join(provider_sources[key]),
            reverse_evidence='provider_catalogue_and_product_sources' if provider_sources[key]
                 else 'individual_disclosure_or_prior_snapshot',
            new_symbols=' | '.join(sorted(new))))
    contribution.sort(key=lambda r: (-r['new_classifications'], r['benchmark_id']))
    write_csv(output / 'benchmark_contributions.csv', list(contribution[0]), contribution)

    special = dict(symbol='159981.SZ', status='awaiting_current_index_methodology',
        reported_tracking_index='易盛郑商所能源化工指数A', disclosed_fitted_index_code='000201.ESCI',
        performance_comparator='易盛郑商所能源化工指数A收益率',
        implementation='按成份期货合约的基准权重复制，必要时执行展期与替代。',
        product_disclosure='https://static.cninfo.com.cn/finalpage/2025-09-25/1224678339.PDF',
        locator='释义、申购赎回清单格式、基金的投资',
        evidence_gap='缺少现行指数机构编制正文；拟合指数代码保留为产品披露字段。')
    atomic_json(output / 'special_159981_review.json', special)
    counts = dict(original_longbridge_candidates=len(original), scan_union=len(links),
        confirmed_effective_etfs=denominator, confirmed_non_target=len(excluded),
        identity_pending=len(identity_pending), verified_benchmark_relationships=sum(map(len, by_index.values())),
        confirmed_classifications=len(confirmed), unlinked_effective_etfs=len(identity_verified) - sum(map(len, by_index.values())))
    unresolved_disclosed = {r['reported_benchmark'] for r in links.values()
                            if r['link_status'] == 'index_not_registered' and r['reported_benchmark']}
    metrics = dict(benchmark_coverage=rate(counts['verified_benchmark_relationships'], denominator),
        methodology_coverage=rate(len(master), len(master) + len(unresolved_disclosed)),
        inheritance_rate=rate(len(inherited), counts['verified_benchmark_relationships']),
        classification_coverage=rate(len(confirmed), denominator),
        classification_coverage_full_candidate=rate(len(confirmed), len(links) - len(excluded)))
    result = dict(stage='Expansion V2', status='PARTIAL' if remaining else 'COMPLETE',
        counts=counts, link_status_counts=dict(Counter(r['link_status'] for r in links.values())),
        metrics=metrics, target_classification_coverage=0.30, target_met=metrics['classification_coverage']['rate'] >= .30,
        new_benchmark_families=len(master) - len(old_master), total_benchmark_families=len(master),
        classification_increment=len(confirmed-old_confirmed), inherited=len(inherited),
        strategy_overrides=len(independent), outstanding_index_tasks=len(pending_tasks),
        metadata_enrichment_initial=len(metadata),
        metadata_enrichment_pending=sum(r['metadata_status'] != 'resolved' for r in metadata),
        gates=['record_conservation', 'unique_symbol', 'unique_index_identity', 'same_benchmark_strategy_consistency',
               'return_variant_retention', 'evidence_completeness', 'strategy_override_isolation'])
    result['input_sha256'] = {str(path): fingerprint(path) for path in
        (snapshot / 'manifest.json', prior / 'manifest.json', queue_path, roster_path, universe_path, evidence_manifest_path)}
    names = ('scan_union_gap_7.csv', 'index_priority_queue.csv', 'index_review_remaining.csv',
             'metadata_enrichment_queue.csv', 'benchmark_contributions.csv', 'special_159981_review.json')
    result['output_sha256'] = {name: fingerprint(output / name) for name in names}
    atomic_json(output / 'expansion_v2_audit.json', result)
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ('snapshot', 'prior', 'queue_path', 'roster_path', 'universe_path', 'output'):
        parser.add_argument('--' + arg.replace('_', '-'), type=Path, required=True)
    print(json.dumps(audit(**vars(parser.parse_args())), ensure_ascii=False, indent=2))
