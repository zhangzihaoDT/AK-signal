"""Build an independent, immutable ETF benchmark and FAF evidence snapshot."""
import argparse
import csv
import json
import re
import unicodedata
from collections import Counter
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory

from src.common.batch_release import fingerprint

ROOT = Path(__file__).resolve().parents[2]
CONFIG = ROOT / 'config/etf_benchmark'
CATEGORIES = {'cash_flow', 'technology', 'multi_strategy', 'interest_rate_hedge',
              'commodities', 'broad_market', 'sector'}
CLASS_FIELDS = ('functional_category', 'functional_subcategory', 'functional_tags', 'classification_version')


def read_csv(path):
    with path.open(encoding='utf-8-sig', newline='') as stream:
        return list(csv.DictReader(stream))


def keyed(rows, field):
    result = {row[field]: row for row in rows}
    if len(rows) != len(result) or '' in result:
        raise ValueError(f'Invalid or duplicate {field}')
    return result


def exact_key(name):
    return ' '.join(unicodedata.normalize('NFKC', name).casefold().split())


def load_configuration(as_of, config_dir=CONFIG):
    paths = [config_dir / name for name in ('benchmark_master.json', 'benchmark_faf_v1.3.json',
                                        'product_overrides.json')]
    master, facts, overrides = (json.loads(path.read_text(encoding='utf-8')) for path in paths)
    benchmarks = keyed(master, 'benchmark_id')
    classifications = keyed(facts, 'benchmark_id')
    if classifications.keys() != benchmarks.keys():
        raise ValueError('Benchmark and FAF master keys differ')
    by_name = {}
    for index in master:
        key = index['benchmark_id']
        if date.fromisoformat(index['reviewed_on']) > as_of:
            raise ValueError(f'Benchmark review is after as-of date: {key}')
        if (key != key.split(':')[0] + ':' + index['index_code'] or
                not all(index[k] for k in ('index_provider', 'methodology_source', 'methodology_locator',
                                           'underlying_asset', 'methodology_summary')) or
                index['methodology_revision'] != classifications[key]['methodology_revision']):
            raise ValueError(f'Invalid benchmark evidence or classification revision: {key}')
        for name in index['documented_names']:
            alias = exact_key(name)
            if alias in by_name and by_name[alias]['benchmark_id'] != key:
                raise ValueError(f'Ambiguous documented index name: {name}')
            by_name[alias] = index
    for entry in [*facts, *overrides]:
        if (entry['functional_category'] not in CATEGORIES or not entry['functional_subcategory'] or
                entry['classification_version'] != 'FAF V1.3' or entry['benchmark_id'] not in benchmarks):
            raise ValueError('Invalid FAF mapping')
    return master, facts, keyed(overrides, 'symbol'), by_name, paths


def link_product(symbol, sources, by_name, as_of):
    row = dict(symbol=symbol, benchmark_id='', reported_benchmark='', reported_code='',
               reported_return_variants=[], fund_name=next((r.get('name_cn') for r in sources if r.get('name_cn')), ''),
               strategy='', relationship_role='', relationship_sources=[], relationship_evidence=[], evidence_dates=[], link_status='missing_evidence')
    evidence = [r for r in sources if r.get('metadata_status') == 'verified' and r.get('metadata_source')
                and r.get('evidence_date') and date.fromisoformat(r['evidence_date']) <= as_of]
    if not evidence:
        return row
    row['relationship_sources'] = sorted({r['metadata_source'] for r in evidence})
    row['evidence_dates'] = sorted({r['evidence_date'] for r in evidence})
    row['relationship_evidence'] = [
        {key: r.get(key, '') for key in ('benchmark_index', 'benchmark_code', 'investment_strategy',
                                         'metadata_source', 'evidence_date', 'evidence_locator',
                                         'reported_benchmark_name', 'reported_return_variant')}
        for r in evidence
    ]
    types = {r['product_type'] for r in evidence}
    if types != {'ETF'}:
        row['link_status'] = 'out_of_scope' if len(types) == 1 and '' not in types and 'ETF' not in types else 'conflict'
        return row
    names = {r['benchmark_index'] for r in evidence if r.get('benchmark_index')}
    strategies = {r['investment_strategy'] for r in evidence if r.get('investment_strategy')}
    codes = {r['benchmark_code'] for r in evidence if r.get('benchmark_code')}
    row.update(reported_benchmark=' | '.join(sorted(names)), reported_code=' | '.join(sorted(codes)),
               strategy=' | '.join(sorted(strategies)))
    if strategies == {'被动跟踪'}:
        row['relationship_role'] = 'tracking_index'
    elif strategies == {'指数增强'}:
        row['relationship_role'] = 'strategy_reference'
    row['reported_return_variants'] = sorted({
        variant for name in names
        for variant, pattern in [('net_total_return', r'\bNTR\b|净总收益|净总回报'),
                                 ('gross_total_return', r'\bGTR\b|税前总收益'),
                                 ('price_return', r'\bPR\b|价格指数')]
        if re.search(pattern, unicodedata.normalize('NFKC', name), re.I)
    } | {r['reported_return_variant'] for r in evidence if r.get('reported_return_variant')})
    matches = {by_name[exact_key(name)]['benchmark_id']: by_name[exact_key(name)] for name in names
               if exact_key(name) in by_name}
    matched_names = all(exact_key(name) in by_name for name in names)
    if len(strategies) > 1 or len(matches) > 1 or (len(names) > 1 and not matched_names) or len(row['reported_return_variants']) > 1:
        row['link_status'] = 'conflict'
    elif not names:
        row['link_status'] = 'missing_benchmark'
    elif not matches:
        row['link_status'] = 'index_not_registered'
    else:
        index = next(iter(matches.values()))
        if codes - {index['index_code'], *index['alternate_codes']}:
            row['link_status'] = 'conflict'
        else:
            row.update(benchmark_id=index['benchmark_id'], link_status='linked')
    return row


def inherit(link, classifications, overrides, as_of):
    fact = {key: link[key] for key in ('symbol', 'benchmark_id', 'link_status')}
    fact.update(dict.fromkeys(CLASS_FIELDS, ''), classification_status=link['link_status'],
                fact_source='', classification_evidence_source='', methodology_revision='')
    if link['link_status'] != 'linked':
        return fact
    if link['strategy'] == '被动跟踪':
        mapping = classifications[link['benchmark_id']]
        fact.update(fact_source='benchmark', methodology_revision=mapping['methodology_revision'])
    else:
        mapping = overrides.get(link['symbol'])
        if not (mapping and mapping['benchmark_id'] == link['benchmark_id'] and
                mapping['investment_strategy'] == link['strategy'] and mapping['source'] and
                date.fromisoformat(mapping['reviewed_on']) <= as_of):
            fact['classification_status'] = 'strategy_review_required'
            return fact
        fact.update(fact_source='product_override', classification_evidence_source=mapping['source'])
    fact.update({key: mapping[key] for key in CLASS_FIELDS}, classification_status='classified')
    return fact


def build(inputs, output, as_of, config_dir=CONFIG):
    master, index_facts, overrides, by_name, config_paths = load_configuration(as_of, config_dir)
    rows_by_symbol = {}
    for path in inputs:
        for symbol, row in keyed(read_csv(path), 'symbol').items():
            if not re.fullmatch(r'[0-9]{6}\.(SH|SZ)', symbol):
                raise ValueError(f'Invalid symbol: {symbol}')
            rows_by_symbol.setdefault(symbol, []).append(row)
    if not rows_by_symbol:
        raise ValueError('No securities in scope')
    links = [link_product(symbol, rows_by_symbol[symbol], by_name, as_of) for symbol in sorted(rows_by_symbol)]
    classifications = keyed(index_facts, 'benchmark_id')
    facts = [inherit(link, classifications, overrides, as_of) for link in links]
    payload = {
        'etf_master.json': links,
        'benchmark_master.json': master,
        'benchmark_faf_v1.3.json': index_facts,
        'etf_classification_facts.json': facts,
    }
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=output.parent) as work:
        stage = Path(work) / 'snapshot'
        stage.mkdir()
        for name, value in payload.items():
            (stage / name).write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
        manifest = {
            'schema_version': '1', 'as_of': as_of.isoformat(),
            'input_sha256': {str(path): fingerprint(path) for path in [*inputs, *config_paths, Path(__file__)]},
            'output_sha256': {name: fingerprint(stage / name) for name in payload},
            'unique_symbols': len(links), 'benchmark_count': len(master),
            'link_status_counts': dict(Counter(link['link_status'] for link in links)),
            'fact_status_counts': dict(Counter(fact['classification_status'] for fact in facts)),
            'classification_paths': dict(Counter(fact['fact_source'] for fact in facts if fact['fact_source'])),
        }
        (stage / 'manifest.json').write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + '\n',
                                            encoding='utf-8')
        try:
            stage.rename(output)
        except OSError:
            if not output.is_dir() or any(not (output / p.name).is_file() or
                                          fingerprint(output / p.name) != fingerprint(p) for p in stage.iterdir()):
                raise
    return manifest


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--input', type=Path, action='append', required=True)
    parser.add_argument('--as-of', type=date.fromisoformat, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--config-dir', type=Path, default=CONFIG)
    args = parser.parse_args()
    print(json.dumps(build(args.input, args.output, args.as_of, args.config_dir), ensure_ascii=False, indent=2))
