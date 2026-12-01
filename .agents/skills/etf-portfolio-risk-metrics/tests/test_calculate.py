import sys
from pathlib import Path
import unittest
import numpy as np
import pandas as pd
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
from calculate import calculate

class MetricsTest(unittest.TestCase):
    def setUp(self):
        self.p=pd.DataFrame({'A':[100,110,99,108.9], 'B':[100,100,100,100], 'HS300':[100,110,99,108.9]}, index=pd.to_datetime(['2024-01-29','2024-01-30','2024-01-31','2024-02-01']))
    def test_same_benchmark(self):
        m=calculate(self.p,{'A':1})['metrics']
        self.assertAlmostEqual(m['total_return'],.089)
        self.assertAlmostEqual(m['max_drawdown'],-.1)
        self.assertAlmostEqual(m['beta'],1)
        self.assertAlmostEqual(m['correlation'],1)
        self.assertAlmostEqual(m['annualized_volatility'],np.std([.1,-.1,.1],ddof=1)*np.sqrt(252))
        self.assertAlmostEqual(m['sharpe_ratio'],np.mean([.1,-.1,.1])*252/m['annualized_volatility'])
        self.assertAlmostEqual(m['sortino_ratio'],np.mean([.1,-.1,.1])*252/(np.sqrt(.01/3)*np.sqrt(252)))
        self.assertAlmostEqual(m['calmar_ratio'],m['cagr']/.1)
        self.assertAlmostEqual(m['cagr'],1.089**(365.25/3)-1,places=6)
    def test_weight_models(self):
        w={'A':.5,'B':.5}
        d=calculate(self.p,w)['metrics']
        h=calculate(self.p,w,rebalance='buy_and_hold')['metrics']
        mo=calculate(self.p,w,rebalance='monthly')['metrics']
        self.assertAlmostEqual(d['total_return'],1.05*.95*1.05-1)
        self.assertAlmostEqual(h['total_return'],.0445)
        self.assertAlmostEqual(mo['total_return'],.995*1.05-1)
    def test_zero_risk(self):
        m=calculate(self.p,{'B':1})['metrics']
        self.assertIsNone(m['sharpe_ratio']); self.assertIsNone(m['sortino_ratio'])
        self.assertIsNone(m['calmar_ratio']); self.assertIsNone(m['correlation'])
        self.assertEqual(m['beta'],0)
        self.assertIsNone(calculate(self.p,{'A':1},benchmark='B')['metrics']['beta'])
    def test_missing(self):
        p=self.p.copy();p.iloc[1,0]=np.nan
        with self.assertRaises(ValueError): calculate(p,{'A':1})
        result=calculate(p,{'A':1},missing='intersection')
        self.assertEqual(result['metadata']['dropped_price_rows'],1)
        self.assertAlmostEqual(result['metrics']['total_return'],.089)
    def test_invalid(self):
        for w in ({'A':.9},{'A':1.1,'B':-.1},{'Z':1},{'A':float('nan')}):
            with self.assertRaises(ValueError): calculate(self.p,w)
    def test_rf_target(self):
        m=calculate(self.p,{'A':1},risk_free_rate=.05,target_return=.02)['metrics']
        zero=calculate(self.p,{'A':1})['metrics']
        self.assertLess(m['sharpe_ratio'],zero['sharpe_ratio']);self.assertLess(m['sortino_ratio'],zero['sortino_ratio'])

if __name__=='__main__': unittest.main()
