import numpy as np
import pandas as pd
from src.market_facts.position import position_snapshot, position_change


def prices(values):
    dates = pd.bdate_range('2024-01-01', periods=len(values))
    return pd.DataFrame({'date':dates,'close':values}), dates


def test_stock_position_low_and_exit_are_observations():
    frame, dates = prices(np.linspace(100,10,400))
    before = position_snapshot(frame,str(dates[-1].date()),dates)
    assert before['price_pos_360'] == 0
    assert before['bottom_state'] == 'DEEP_BOTTOM'
    frame.loc[399,'close'] = 90
    after = position_snapshot(frame,str(dates[-1].date()),dates)
    assert after['bottom_state'] == 'NORMAL'
    assert position_change(after,before) == 'LEFT_BOTTOM'


def test_stock_legitimate_twenty_percent_move_not_etf_split():
    frame, dates = prices(np.linspace(20,10,400))
    frame.loc[399,'close'] = frame.loc[398,'close']*1.2
    result = position_snapshot(frame,str(dates[-1].date()),dates)
    assert result['window_reason_360'] == 'OK'


def test_gap_unknown_does_not_manufacture_exit():
    frame, dates = prices(np.linspace(100,10,400))
    before = position_snapshot(frame,str(dates[-1].date()),dates)
    after = position_snapshot(frame.drop(index=380),str(dates[-1].date()),dates)
    assert after['reliability'] == 'DATA_GAP'
    assert after['price_pos_360'] is None
    assert position_change(after,before) == 'UNKNOWN'


def test_stale_short_flat_duplicate_and_future():
    frame, dates = prices(np.linspace(100,10,400))
    assert position_snapshot(frame.iloc[:-1],str(dates[-1].date()),dates)['reliability']=='MISSING_TARGET'
    assert position_snapshot(frame.iloc[-100:],str(dates[-1].date()),dates)['reliability']=='INSUFFICIENT_HISTORY'
    assert position_snapshot(frame.assign(close=10),str(dates[-1].date()),dates)['reliability']=='FLAT_WINDOW'
    assert position_snapshot(pd.concat([frame,frame.iloc[-1:]]),str(dates[-1].date()),dates)['reliability']=='DUPLICATE_DATES'
    target=str(dates[380].date())
    assert position_snapshot(frame,target,dates)==position_snapshot(frame.iloc[:381],target,dates[:381])
