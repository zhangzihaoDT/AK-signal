#!/usr/bin/env python3
import csv
from pathlib import Path
from tempfile import TemporaryDirectory

from classify import ROOT, classify, read_csv, run, write_csv


def main():
    _, rows = read_csv(ROOT / 'references/test-cases.csv')
    for row in rows:
        if row['expected_status'] == 'unclassified':
            # V1.2 reserves unclassified for an identified ETF.
            row.update(product_type='ETF', identity_source='交易所 ETF 名册示例')
        if row['expected_status'] == 'out_of_scope':
            row.update(metadata_status='verified', metadata_source=row['classification_source'],
                       evidence_date='2026-11-30')
        got = classify(row)
        assert got['proposed_category'] == row['expected_category'], (row, got)
        assert got['classification_status'] == row['expected_status'], (row, got)
        assert got['functional_category'] == '', got

    for name, category in {
        '华夏Ａ５００（ＱＤＩＩ－ＥＴＦ）': 'broad_market',
        'A500增强': 'multi_strategy', 'A500ETF华泰柏瑞': 'broad_market',
        '普通消费ETF': '', '综合医疗ETF': '', '银行ETF': '', '地产ETF': '',
        '恒生科技ETF': 'technology', '恒生ETF': 'broad_market',
        '纳指ETF': 'broad_market', '道指ETF': 'broad_market',
        '日经ETF': 'broad_market', '综指ETF': 'broad_market',
        '科创新材ETF': 'technology', '科创智能ETF': 'technology',
        '标普油气ETF': 'commodities', '农业养殖ETF': '', '化工ETF': '',
        '标普500石油行业ETF': '', '恒生高股息ETF': 'cash_flow',
    }.items():
        result = classify({'name_cn': name})
        assert result['proposed_category'] == category and not result['functional_category'], (name, result)

    assert classify({'name_cn': '黄金ETF'})['exposure_type'] == 'commodity_direct'
    assert classify({'name_cn': '黄金股ETF'})['exposure_type'] == 'commodity_equity'
    assert '科技偏重' in classify({'name_cn': '纳指ETF'})['functional_tags']
    assert classify({'name_cn': '纳指ETF', 'short_name': '恒生ETF'})['reason_code'] == 'rule_conflict'

    _, reviewed = read_csv(ROOT / 'references/reviewed-products.v1.2.csv')
    for row in reviewed:
        got = classify(row)
        assert got['functional_category'] == row['expected_category'], (row, got)
        assert got['exposure_type'] == row['expected_exposure'], (row, got)
        assert got['classification_status'] == ('classified' if row['expected_category'] else 'out_of_scope')

    known = reviewed[4]
    unreliable = {**known, 'metadata_source': ''}
    assert not classify(unreliable)['functional_category']
    assert not classify({**known, 'evidence_date': 'unknown'})['functional_category']
    assert not classify({**known, 'evidence_conflict': 'true'})['functional_category']
    assert classify({**known, 'name_cn': '纳指增强ETF'})['reason_code'] == 'rule_conflict'

    with TemporaryDirectory() as temp:
        folder = Path(temp)
        inputs = folder / 'snapshot.csv'
        fields = list(reviewed[0])
        write_csv(inputs, fields, reviewed)
        run(inputs, folder / 'first')
        prior = folder / 'first/etf_faf_classification.csv'
        run(inputs, folder / 'incremental', prior)
        for path in (folder / 'first').iterdir():
            assert path.read_bytes() == (folder / 'incremental' / path.name).read_bytes(), path
        changed = [{**known, 'investment_strategy': '指数增强'}]
        write_csv(inputs, fields, changed)
        run(inputs, folder / 'changed', prior)
        assert read_csv(folder / 'changed/etf_faf_classification.csv')[1][0]['functional_category'] == 'multi_strategy'
        write_csv(inputs, fields, [known, known])
        try:
            run(inputs, folder / 'duplicate')
        except ValueError as exc:
            assert 'duplicate' in str(exc)
        else:
            raise AssertionError('duplicate symbols accepted')
    print(f'PASS: {len(rows)} legacy cases, {len(reviewed)} sourced securities, '
          'additional boundaries, evidence gates, and incremental equality')


if __name__ == '__main__':
    main()
