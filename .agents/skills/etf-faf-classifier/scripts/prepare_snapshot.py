#!/usr/bin/env python3
"""Join an immutable Longbridge universe to local roster, names and reviewed evidence."""
import argparse
import json
from pathlib import Path

from classify import METADATA, read_csv, write_csv


def indexed(rows, key):
    records = {key(row): row for row in rows}
    if len(records) != len(rows):
        raise ValueError('Duplicate keys in source snapshot')
    return records


def prepare(candidates, roster, names, evidence, output, identity_date, static_info=None, static_date=None):
    columns, universe = read_csv(candidates)
    venues = {'SSE': 'SH', 'SZSE': 'SZ'}
    listed = indexed(read_csv(roster)[1], lambda r: f'{r["fund_code"]}.{venues[r["exchange"]]}')
    name_records = json.loads(names.read_text(encoding='utf-8'))['records']
    long_names = indexed(name_records, lambda r: r['fund_code'])
    reviewed = indexed(read_csv(evidence)[1], lambda r: r['symbol'])
    static = indexed(read_csv(static_info)[1], lambda r: r['symbol']) if static_info else {}
    evidence_fields = {*METADATA, 'evidence_name', 'evidence_conflict'}
    result = []
    for candidate in universe:
        symbol = candidate['symbol']
        code = symbol.split('.')[0]
        listing = listed.get(symbol)
        row = {**dict.fromkeys(METADATA, ''), **candidate}
        if code in long_names:
            row.update(name_cn=long_names[code]['fund_name'],
                       metadata_source=f'{names.name}#{code}', metadata_status='name_only')
        if symbol in static:
            profile = static[symbol]
            row.update(name_cn=profile['name_cn'] or row['name_cn'], name_en=profile['name_en'],
                       name_source=f'Longbridge static_info@{static_date}#{symbol}')
            if not row['metadata_status']:
                row.update(metadata_source=row['name_source'], metadata_status='name_only')
        if listing:
            row.update(short_name=listing['fund_name'], product_type='ETF',
                       identity_source=f'{roster.name}@{identity_date}#{symbol}', metadata_status='identity_only')
        if symbol in reviewed:
            item = reviewed[symbol]
            row.update({k: v for k, v in item.items() if v and k in evidence_fields})
            if not row['name_cn']:
                row['name_cn'] = item['evidence_name']
        row['metadata_status'] = row['metadata_status'] or 'missing'
        result.append(row)
    columns = list(dict.fromkeys([*columns, *METADATA, *(k for r in result for k in r)]))
    output.parent.mkdir(parents=True, exist_ok=True)
    write_csv(output, columns, result)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('candidates', 'roster', 'names', 'evidence', 'output'):
        parser.add_argument('--' + name, type=Path, required=True)
    parser.add_argument('--identity-date', required=True)
    parser.add_argument('--static-info', type=Path)
    parser.add_argument('--static-date')
    args = parser.parse_args()
    if bool(args.static_info) != bool(args.static_date):
        parser.error('--static-info and --static-date must be supplied together')
    prepare(**vars(args))
