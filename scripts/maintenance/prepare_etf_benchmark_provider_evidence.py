"""Adapt archived CSI linked-product disclosures using the frozen exchange roster."""
import argparse
import csv
import json
import re
from urllib.parse import urlencode
from collections import defaultdict
from datetime import date, datetime, UTC
from pathlib import Path

from scripts.maintenance.build_etf_benchmark_master import keyed, read_csv
from src.common.batch_release import atomic_json, fingerprint

CSI = 'https://www.csindex.com.cn/csindex-home/index-list/queryByIndexCode/'
CNI = 'https://www.cnindex.com.cn/info/fund?'
EXCHANGE = {'上海证券交易所': 'SH', '深圳证券交易所': 'SZ'}
ROSTER_EXCHANGE = {'SSE': 'SH', 'SZSE': 'SZ'}
FIELDS = ('symbol', 'name_cn', 'benchmark_index', 'benchmark_code', 'product_type',
          'investment_strategy', 'metadata_source', 'metadata_status', 'evidence_date',
          'evidence_locator', 'reported_benchmark_name', 'reported_return_variant')


def csi_records(raw, code):
    path = raw / f'{code}.json'
    if not path.is_file():
        return
    payload = json.loads(path.read_bytes())
    if payload['code'] != '200' or not isinstance(payload['data'], list):
        raise ValueError(f'Invalid CSI product list: {code}')
    yield path, CSI + code, payload['data']


def cni_records(raw, code):
    paths = sorted(raw.glob(f'{code}-*.json'))
    total = 0
    expected = None
    for page, path in enumerate(paths, 1):
        if path.name != f'{code}-{page:02}.json':
            raise ValueError(f'Nonconsecutive CNI product pages: {code}')
        payload = json.loads(path.read_bytes())
        if payload['code'] != 200:
            raise ValueError(f'Invalid CNI product list: {code}')
        data = payload['data'] or {'rows': [], 'total': 0}
        expected = data['total'] if expected is None else expected
        if data['total'] != expected:
            raise ValueError(f'CNI pagination total changed: {code}')
        rows = [{
            'productCode': r['fundCode'], 'fundName': r['fundName'], 'fundType': r['fundType'],
            'exchange': r['foundLocation'], 'indexCode': r['fundIndexCode'].split('.')[0],
            'indexNameCn': '', 'inceptionDate': datetime.fromtimestamp(r['fundDate'] / 1000, UTC).date().isoformat(),
        } for r in data['rows']]
        total += len(rows)
        yield path, CNI + urlencode({'indexCode': code, 'pageNum': page, 'rows': 20}), rows
    if expected is not None and total != expected:
        raise ValueError(f'Incomplete CNI product pages: {code}: {total}/{expected}')


def prepare(config, roster, raw, cni_raw, output, as_of):
    master = json.loads((config / 'benchmark_master.json').read_text())
    listed = keyed([{**r, 'symbol': f"{r['fund_code']}.{ROSTER_EXCHANGE[r['exchange']]}"}
                    for r in read_csv(roster)], 'symbol')
    products = defaultdict(dict)
    sources = []
    exceptions = []
    for index in master:
        benchmark_id = index['benchmark_id']
        provider, code = benchmark_id.split(':')
        if provider in {'CSI', 'SSE'}:
            pages = list(csi_records(raw, code))
        elif provider == 'CNI' and cni_raw:
            pages = [page for variant_code in (code, *index['alternate_codes'])
                     for page in cni_records(cni_raw, variant_code)]
        else:
            pages = []
        if not pages:
            sources.append(dict(benchmark_id=benchmark_id, status='not_retrieved'))
        for path, url, rows in pages:
            requested_code = path.stem.split('-')[0]
            sources.append(dict(benchmark_id=benchmark_id, status='retrieved', url=url,
                                relative_path=path.name, sha256=fingerprint(path), listed_records=len(rows)))
            for fund in rows:
                venue = EXCHANGE.get(fund['exchange'])
                if not venue or fund['fundType'] not in {'ETF', '增强ETF'}:
                    continue
                symbol = f"{fund['productCode']}.{venue}"
                if symbol not in listed or date.fromisoformat(fund['inceptionDate']) > as_of:
                    continue
                if fund['indexCode'] != requested_code:
                    exceptions.append(dict(symbol=symbol, benchmark_id=benchmark_id,
                                           reason='provider_code_mismatch', raw=fund))
                    continue
                strategy = '指数增强' if fund['fundType'] == '增强ETF' else '被动跟踪'
                if re.search('联接|主动|增强', fund['fundName']) and strategy == '被动跟踪':
                    exceptions.append(dict(symbol=symbol, benchmark_id=benchmark_id,
                                           reason='mandate_review_required', raw=fund))
                    continue
                variant = index.get('return_series', {}).get(requested_code, '')
                products[symbol][(benchmark_id, strategy, variant)] = dict(
                    symbol=symbol, name_cn=fund['fundName'], benchmark_index=index['index_name'],
                    benchmark_code=requested_code, product_type='ETF', investment_strategy=strategy,
                    metadata_source=url, metadata_status='verified', evidence_date=as_of.isoformat(),
                    evidence_locator=f"data row productCode/fundCode={fund['productCode']}; fundType={fund['fundType']}",
                    reported_benchmark_name=fund['indexNameCn'], reported_return_variant=variant,
                )
    approved = []
    for symbol, claims in sorted(products.items()):
        if len(claims) != 1:
            exceptions.append(dict(symbol=symbol, reason='multiple_provider_claims', claims=list(claims.values())))
            continue
        approved.append(next(iter(claims.values())))
    output.mkdir(parents=True, exist_ok=True)
    with (output / 'provider_tracking_evidence.csv').open('w', encoding='utf-8-sig', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=FIELDS)
        writer.writeheader()
        writer.writerows(approved)
    atomic_json(output / 'provider_evidence_manifest.json', dict(
        as_of=as_of.isoformat(), roster_sha256=fingerprint(roster), sources=sources,
        evidence_sha256=fingerprint(output / 'provider_tracking_evidence.csv'),
        linked_product_evidence_count=len(approved), exceptions=exceptions,
    ))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('config', 'roster', 'raw', 'output'):
        parser.add_argument('--' + name, type=Path, required=True)
    parser.add_argument('--cni-raw', type=Path)
    parser.add_argument('--as-of', type=date.fromisoformat, required=True)
    prepare(**vars(parser.parse_args()))
