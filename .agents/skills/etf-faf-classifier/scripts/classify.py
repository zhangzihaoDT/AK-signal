#!/usr/bin/env python3
"""Build reproducible FAF facts from a complete symbol and evidence snapshot."""
import argparse
import csv
import hashlib
import json
import re
import unicodedata
from collections import Counter
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RULE_VERSION = globals().get('RULE_VERSION', '1.2')
RULES = ROOT / f'references/mapping_rules.v{RULE_VERSION}.json'
ALIASES = ROOT / 'references/benchmark_aliases.v1.2.json'
CONFIG = json.loads(RULES.read_text())
CATS = CONFIG['categories']
RULE_BY_ID = {r['id']: r for r in CONFIG['rules']}
FIELDS = ('functional_category functional_subcategory proposed_category proposed_subcategory '
          'functional_tags exposure_type matched_rule_id alternative_rule_ids classification_reason '
          'classification_confidence classification_status classification_version reason_code '
          'normalized_benchmark verified_at input_sha256 engine_sha256').split()
METADATA = ('symbol name_cn name_en short_name exchange benchmark_index benchmark_code product_type '
            'asset_class investment_strategy metadata_source metadata_status identity_source evidence_date').split()
STATES = ('classified', 'pending_review', 'unclassified', 'out_of_scope')
NON_ETF = re.compile(r'^(?:LOF|ETF联接(?:基金)?|联接基金|指数|index|普通开放式基金|非ETF)$', re.I)
MANAGERS = ('华夏|易方达|华泰柏瑞|南方|嘉实|广发|富国|国泰|华安|博时|银华|招商|汇添富|'
            '鹏华|工银瑞信|工银|建信|景顺长城|华宝|国联安|平安|天弘|大成|摩根|'
            '万家|华泰|中银|中金|海富通|东财|国寿安保|兴业|永赢|汇安|山西证券')


def norm(value):
    return unicodedata.normalize('NFKC', value or '').strip()


def alias_key(value):
    value = re.sub(r'[\s()·-]+', '', norm(value)).casefold()
    if RULE_VERSION == '1.3':
        value = re.sub(r'(?:指数|index)(?:ntr|tr|pr)$', '指数', value)
    return re.sub(r'(?:净总回报指数|指数|index)$', '', value)


ALIAS_MAP = {alias_key(k): v for k, v in json.loads(ALIASES.read_text()).items()}


def product_name(value):
    value = norm(value)
    value = re.sub(r'\(?\s*QDII(?:\s*-\s*ETF)?\s*\)?', '', value, flags=re.I)
    value = re.sub(rf'^(?:{MANAGERS})(?:基金)?|(?:{MANAGERS})(?:基金)?$', '', value)
    return re.sub(r'(?:交易型开放式(?:指数)?证券投资基金|ETF(?:基金)?|交易型)$',
                  '', value, flags=re.I).strip()


def hits_for(benchmark, strategy, asset, names):
    aliases = ALIAS_MAP.get(alias_key(benchmark))
    name_aliases = [ALIAS_MAP[key] for name in names
                    if (key := alias_key(product_name(name))) in ALIAS_MAP] if not benchmark else []
    alias = aliases or next(iter(name_aliases), None)
    values = [benchmark, alias['canonical'] if alias else '', strategy, asset, *names,
              *(product_name(name) for name in names)]
    hits = []
    for rule in CONFIG['rules']:
        if any(re.search(rule['pattern'], v, re.I) for v in values) and not any(
            re.search(rule['exclude'], v, re.I) for v in values if rule.get('exclude')
        ):
            hits.append(rule)
    if alias:
        rule = RULE_BY_ID.get(alias['id'], alias)
        if rule not in hits:
            hits.append(rule)
    alias_conflict = len({item['canonical'] for item in name_aliases}) > 1
    return sorted(hits, key=lambda rule: rule['id']), alias, alias_conflict


def conflict(hits):
    if not hits:
        return False
    winner = hits[0]
    for other in hits[1:]:
        if winner['category'] == other['category']:
            continue
        # Expected overlays follow P1–P7. P1 underlying assets can contradict each other.
        if not winner['id'].startswith('P1') or other['id'].startswith('P1'):
            if winner['id'][:2] == other['id'][:2]:
                return True
    return False


def classify(row):
    names = [norm(row.get(k)) for k in ('name_cn', 'name_en', 'short_name', 'etf_name')]
    names = [name for name in names if name]
    benchmark, strategy, asset, product = (
        norm(row.get(k)) for k in ('benchmark_index', 'investment_strategy', 'asset_class', 'product_type')
    )
    source = norm(row.get('metadata_source'))
    status = norm(row.get('metadata_status'))
    evidence_date = norm(row.get('evidence_date'))
    try:
        date.fromisoformat(evidence_date)
    except ValueError:
        evidence_date = ''
    identity = (product.casefold() == 'etf' and bool(norm(row.get('identity_source')) or
                (status == 'verified' and source and evidence_date)))
    result = dict.fromkeys(FIELDS, '')
    result.update(functional_tags='[]', alternative_rule_ids='[]',
                  classification_version=CONFIG['version'], classification_confidence='low')

    def outcome(state, reason, explanation):
        result.update(classification_status=state, reason_code=reason,
                      classification_reason=explanation)
        return result

    if NON_ETF.fullmatch(product) and norm(row.get('identity_source')):
        return outcome('pending_review', 'rule_conflict', 'P0：ETF 名册与非 ETF 证据矛盾')
    if NON_ETF.fullmatch(product) and source and status == 'verified' and evidence_date:
        result.update(matched_rule_id='P0', verified_at=evidence_date)
        return outcome('out_of_scope', 'not_etf', f'P0：{product}，来源 {source}')
    if NON_ETF.fullmatch(product) or any(
        re.search(r'ETF\s*联接|联接基金|\bLOF\b|ETF\s*feeder', name, re.I) for name in names
    ):
        return outcome('pending_review', 'rule_conflict' if identity else 'pending_verification',
                       'P0：名称或产品类型指向非 ETF，需复核身份')
    hits, alias, alias_conflict = hits_for(benchmark, strategy, asset, names)
    if benchmark:
        result['normalized_benchmark'] = alias['canonical'] if alias else benchmark
    if not hits:
        if identity and status == 'verified' and source and evidence_date and (benchmark or strategy or asset):
            return outcome('unclassified', 'outside_faf_taxonomy', '已核验的投资范围未命中 FAF 规则')
        if benchmark:
            return outcome('pending_review', 'benchmark_not_mapped', '当前基准未命中规则，需复核指数范围')
        if names and identity:
            return outcome('unclassified', 'alias_not_matched', '名称未命中规则，需补充基准或策略证据')
        return outcome('pending_review', 'missing_metadata', '缺少可验证的产品身份、基准或策略')

    trusted = identity and status == 'verified' and source and evidence_date
    evidence_hits = hits_for(benchmark, strategy, asset, [])[0] if trusted else []
    first = hits[0]
    categories = {r['category'] for r in hits}
    tags = set(first.get('tags', []))
    tags.update(CATS[c] for c in categories if c != first['category'])
    if first['category'] == 'broad_market' and alias and alias['canonical'] == '纳斯达克100':
        tags.add('科技偏重')
    result.update(proposed_category=first['category'], proposed_subcategory=first['subcategory'],
                  functional_tags=json.dumps(sorted(tags), ensure_ascii=False),
                  exposure_type=first.get('exposure_type', ''), matched_rule_id=first['id'],
                  alternative_rule_ids=json.dumps([r['id'] for r in hits[1:]], ensure_ascii=False))
    if (alias_conflict or norm(row.get('evidence_conflict')).lower() == 'true' or
            conflict(evidence_hits) or
            (evidence_hits and evidence_hits[0]['id'] != first['id'])):
        return outcome('pending_review', 'rule_conflict', '候选和已核验证据不一致，需复核优先级与来源')
    scoped_boundary = first['id'] in ('P6.08', 'P6.16', 'P6.17') and any(
        rule.get('requires_scope_verification') for rule in hits
    )
    if scoped_boundary and not (
        norm(row.get('technology_scope_verified')).lower() == 'true'
        and norm(row.get('technology_scope_source'))
    ):
        return outcome('pending_review', 'pending_verification', '须核验指数编制是否明确筛选技术创新企业')
    if evidence_hits:
        result.update(functional_category=first['category'], functional_subcategory=first['subcategory'],
                      classification_confidence='high', verified_at=evidence_date)
        return outcome('classified', '', f'{first["id"]}：已核验证据 {source}')
    overlap = '存在其他类别命中，须复核优先级；' if len(categories) > 1 else ''
    return outcome('pending_review', 'pending_verification',
                   f'{first["id"]} 候选匹配；{overlap}需核验产品及指数或投资规则')


def read_csv(path):
    with path.open(encoding='utf-8-sig', newline='') as stream:
        reader = csv.DictReader(stream)
        return reader.fieldnames or [], list(reader)


def write_csv(path, fields, rows):
    with path.open('w', encoding='utf-8-sig', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def digest(value):
    return hashlib.sha256(value).hexdigest()


def run(input_path, output_dir, previous=None):
    columns, rows = read_csv(input_path)
    symbols = [r.get('symbol', '') for r in rows]
    if not rows or len(set(symbols)) != len(rows) or not all(
        re.fullmatch(r'[0-9]{6}\.(SH|SZ)', s) for s in symbols
    ):
        raise ValueError('FAIL: empty input, duplicate or invalid symbol')
    if set(columns) & set(FIELDS):
        raise ValueError('FAIL: derived field collision; use raw input')
    engine_hash = digest(Path(__file__).read_bytes() + RULES.read_bytes() + ALIASES.read_bytes())
    cached = {r['symbol']: r for r in read_csv(previous)[1]} if previous else {}
    output = []
    for raw in rows:
        row = {**dict.fromkeys(METADATA, ''), **raw}
        row['exchange'] = row['exchange'] or row['symbol'].split('.')[-1]
        if row['exchange'] != row['symbol'].split('.')[-1]:
            raise ValueError(f'FAIL: exchange conflicts with {row["symbol"]}')
        row_hash = digest(json.dumps(row, ensure_ascii=False, sort_keys=True).encode())
        prior = cached.get(row['symbol'], {})
        if (prior.get('engine_sha256') == engine_hash and prior.get('input_sha256') == row_hash
                and prior.get('classification_status') != 'pending_review'):
            mapped = {key: prior[key] for key in FIELDS}
        else:
            mapped = classify(row)
        output.append({**row, **mapped, 'input_sha256': row_hash, 'engine_sha256': engine_hash})

    count = len(output)
    status = Counter(r['classification_status'] for r in output)
    candidates = Counter(r['proposed_category'] for r in output if r['proposed_category'])
    confirmed = Counter(r['functional_category'] for r in output if r['functional_category'])
    known = sum(r['product_type'].lower() == 'etf' and bool(r['identity_source'] or (
        r['metadata_status'] == 'verified' and r['metadata_source'] and r['evidence_date']
    )) for r in output)
    subcategories = {(r['category'], r['subcategory']) for r in RULE_BY_ID.values()}
    subcategories.update((r['category'], r['subcategory']) for r in ALIAS_MAP.values() if 'subcategory' in r)
    gates = {
        'row_loss': count - len(rows),
        'duplicates': count - len({r['symbol'] for r in output}),
        'primary_category_conflicts': sum(bool(r['functional_category']) !=
                                          (r['classification_status'] == 'classified') for r in output),
        'confirmed_missing_evidence': sum(r['classification_status'] == 'classified' and not (
            r['metadata_source'] and r['verified_at']) for r in output),
        'subcategory_mismatches': sum(bool(r[c]) and (r[c], r[s]) not in subcategories for r in output
                                     for c, s in [('functional_category', 'functional_subcategory'),
                                                  ('proposed_category', 'proposed_subcategory')]),
        'unconfirmed_without_reason': sum(r['classification_status'] != 'classified' and not
                                          r['reason_code'] for r in output),
    }
    if any(gates.values()):
        raise ValueError(f'FAIL: {gates}')
    audit = {
        'version': CONFIG['version'], 'source_file': input_path.name,
        'input_sha256': digest(input_path.read_bytes()), 'engine_sha256': engine_hash,
        'input_count': len(rows), 'output_count': count, 'unique_symbols': len(symbols),
        'exchange_counts': dict(Counter(r['exchange'] for r in output)),
        'identified_etfs': known, 'out_of_scope_count': status['out_of_scope'], 'unknown_identity_count': count - known - status['out_of_scope'],
        'status_counts': {s: status[s] for s in STATES},
        'proposed_category_counts': {c: candidates[c] for c in CATS},
        'classified_category_counts': {c: confirmed[c] for c in CATS},
        'classified_category_shares_of_identified': {c: confirmed[c] / known if known else None for c in CATS},
        'reason_counts': dict(sorted(Counter(r['reason_code'] for r in output if r['reason_code']).items())),
        'rule_conflict_count': sum(r['reason_code'] == 'rule_conflict' for r in output),
        'multi_category_hits': sum('其他类别命中' in r['classification_reason'] for r in output),
        'metadata_complete_count': sum(all(r[k] for k in METADATA if k != 'identity_source') for r in output),
        'metadata_verified_count': sum(r['metadata_status'] == 'verified' for r in output),
        'benchmark_count': sum(bool(r['benchmark_index']) for r in output),
        'candidate_coverage': sum(candidates.values()) / count,
        'verified_coverage': sum(confirmed.values()) / count,
        'eligible_etf_coverage': sum(confirmed.values()) / known if known else None,
        'integrity_gate': 'PASS', 'quality_checks': gates,
        'classification_gate': 'PARTIAL' if status['pending_review'] or status['unclassified'] else 'PASS',
    }
    audit['metadata_complete_rate'] = audit['metadata_complete_count'] / count
    audit['benchmark_coverage'] = audit['benchmark_count'] / count
    audit['metadata_field_counts'] = {
        field: sum(bool(r[field]) for r in output) for field in METADATA
    }
    fields = list(dict.fromkeys([*columns, *METADATA, *FIELDS]))
    output_dir.mkdir(parents=True, exist_ok=True)
    write_csv(output_dir / 'etf_faf_classification.csv', fields, output)
    write_csv(output_dir / 'etf_faf_review.csv', fields, [
        r for r in output if r['classification_status'] in ('pending_review', 'unclassified')
    ])
    (output_dir / 'etf_faf_audit.json').write_text(json.dumps(audit, ensure_ascii=False, indent=2) + '\n',
                                                   encoding='utf-8')
    return audit


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--input', type=Path, required=True)
    parser.add_argument('--output-dir', type=Path, required=True)
    parser.add_argument('--previous', type=Path, help='Reuse unchanged rows from a previous classification CSV')
    args = parser.parse_args()
    print(json.dumps(run(args.input, args.output_dir, args.previous), ensure_ascii=False, indent=2))
