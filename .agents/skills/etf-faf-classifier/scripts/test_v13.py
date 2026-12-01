"""Verify the V1.3 candidate adds sector coverage and gates scope boundaries."""
from runpy import run_path

from classify import ROOT, read_csv

candidate = run_path(str(ROOT / 'scripts/classify.py'), init_globals={'RULE_VERSION': '1.3'})
classify = candidate['classify']
assert classify({'name_cn': '银行ETF'})['proposed_category'] == 'sector'
assert classify({'name_cn': '证券公司红利ETF'})['proposed_category'] == 'cash_flow'
assert classify({'name_cn': '新能源车ETF'})['proposed_category'] == 'technology'
assert classify({'name_cn': '有色金属ETF'})['proposed_category'] == 'commodities'
assert classify({'name_cn': '未知ETF'})['proposed_category'] == ''
assert classify({'name_cn': '沪深300ETF'})['proposed_category'] == 'broad_market'
assert classify({'name_cn': '证券公司ETF联接'})['proposed_category'] == ''
for row in read_csv(ROOT / 'references/v1.3-boundary-evidence.csv')[1]:
    result = classify(row)
    expected_category = 'technology' if row['symbol'] == '513160.SH' else 'sector'
    assert result['functional_category'] == expected_category, result
    expected = 'classified'
    assert result['classification_status'] == expected, (row, result)
assert classify({'name_cn': '香港证券ETF', 'name_en': 'Hongkong Bond Investment Theme ETF'})['proposed_category'] == 'sector'
assert classify({'name_cn': '美元债券ETF', 'name_en': 'USD Bond ETF'})['proposed_category'] == 'interest_rate_hedge'
assert classify({'name_cn': '低波红利ETF'})['proposed_subcategory'] == '红利低波'
assert classify({'benchmark_index': '标普500指数（NTR）'})['proposed_category'] == 'broad_market'
print('PASS: V1.3 sector priority, unknowns, exclusions and six sourced technology boundaries')
