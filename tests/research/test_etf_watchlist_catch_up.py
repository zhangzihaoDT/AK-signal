"""V2.2.1: isolated synthetic delivery, real receipts, and no market traffic."""
from datetime import date, datetime
from hashlib import sha256
from pathlib import Path
from shutil import copyfile
from types import SimpleNamespace

import pytest

from src.common.batch_release import atomic_json
from src.common.watchlist_runtime import STATE_PATH
from src.research import etf_watchlist_daily as daily
from src.research import etf_watchlist_delivery as delivery
from src.research import etf_watchlist_progress as progress
from src.research import etf_watchlist_schedule as schedule
from src.research import etf_watchlist_scheduler as scheduler


def at(stamp):
    return datetime.fromisoformat(stamp + '+08:00')


def unexpected(target):
    raise AssertionError(f'Unexpected production for {target}')


def delivered(state, target):
    """Synthetic accepted report; exercise the real digest/date delivery verifier."""
    version = state / 'versions' / f'{target:%Y%m%d}-1234567890abcdef'
    version.mkdir(parents=True)
    body = f'<html><title>75万手 ETF 均线观察 · {target}</title></html>'.encode()
    (version / delivery.REPORT).write_bytes(body)
    atomic_json(version / 'release.json', {
        'status': 'ACCEPTED', 'trade_date': str(target),
        'files': {delivery.REPORT: sha256(body).hexdigest()},
    })
    (state / 'latest').symlink_to(version.relative_to(state))
    return {'status': 'PUBLISHED', **delivery._complete(state, version, switched=True)}


@pytest.fixture()
def workspace(tmp_path):
    calendar = tmp_path / 'config/market_calendars/XSHG.json'
    calendar.parent.mkdir(parents=True)
    copyfile(daily.CALENDAR, calendar)
    state = tmp_path / STATE_PATH
    state.mkdir(parents=True)
    return tmp_path, state


@pytest.mark.parametrize('stamp,target,slot', [
    ('2026-12-29T20:30:00', '2026-12-29', '2030'),
    ('2026-12-29T21:05:07', '2026-12-29', '2105'),
    ('2026-12-29T21:35:00', '2026-12-29', '2135'),
    ('2026-12-29T22:30:00', '2026-12-29', '2230'),
    ('2026-12-30T08:40:10', '2026-12-29', '0840'),
    ('2026-12-12T08:40:00', '2026-12-11', '0840'),
])
def test_every_slot_can_deliver_a_never_started_target(workspace, stamp, target, slot):
    root, state = workspace
    calls = []

    def run(day):
        calls.append(day)
        running = delivery.read(state / 'scheduler/current.json')
        assert running['status'] == 'RUNNING'
        assert running['attempt_kind'] == 'INITIAL'
        assert running['slot'] == slot and running['target'] == target
        return delivered(state, day)

    result = scheduler.poll(at(stamp), state, run)
    assert result['delivery_status'] == 'DELIVERED'
    assert result['delivered_at']  # Morning catch-up enables the original target day.
    assert result['attempt_kind'] == 'INITIAL'
    assert calls == [date.fromisoformat(target)]
    assert not (state / 'scheduler/pending.json').exists()
    assert progress.project(root, at(stamp))['phase'] == 'DELIVERED'
    assert scheduler.poll(at(stamp), state, unexpected)['status'] == 'WAITING'
    calendar = daily.SessionCalendar.load(daily.CALENDAR)
    for later in schedule.slots_for(calendar, date.fromisoformat(target)):
        if later.scheduled_at > at(stamp):
            assert scheduler.poll(later.scheduled_at, state, unexpected)['status'] == 'WAITING'
    assert len(list((state / 'scheduler' / target).glob('*.json'))) == 1


def test_catch_up_probe_failure_writes_daily_state_then_retries(workspace, monkeypatch):
    root, state = workspace
    first = at('2026-12-29T21:05:07')
    target = first.date()
    args = SimpleNamespace(
        date=target, manual=False, scheduled=True, publish=True, publish_version=None,
        status=False, dry_run=False, rollback=False, offline=True, replay=None,
        review_from=None, max_requests=0,
    )
    monkeypatch.setattr(daily, 'bootstrap', lambda *a: state / 'versions/fixture')

    def wait(*a, **kw):
        raise daily.ProbeWait({'status': 'WAIT', 'ready': 0, 'sample_size': 6,
                               'label': '新浪抽查 0/6 · 等待'})

    monkeypatch.setattr(daily, 'run_version', wait)
    monkeypatch.setattr(daily, 'point_latest', unexpected)
    result = scheduler.poll(first, state, lambda day: daily.execute(args, first, state=state))
    assert result['failure_class'] == 'SOURCE_NOT_READY'
    assert result['attempt_kind'] == 'INITIAL'
    last = delivery.read(state / 'last_run.json')
    assert last['target'] == str(target) and last['status'] == 'FAILED'
    runs = list((state / 'runs' / str(target)).glob('*.json'))
    assert len(runs) == 1 and delivery.read(runs[0])['failure_reason'] == 'SINA_PROBE_WAIT'
    pending = delivery.read(state / 'scheduler/pending.json')
    assert pending['attempted_slots'] == ['2105']
    assert pending['next_retry_at'] == '2026-12-29T21:35:00+08:00'
    assert pending['next_check_at'] == '2026-12-29T21:35:00+08:00'
    assert pending['manual_required'] is False
    assert scheduler._retry_count(state, str(target)) == 0
    view = progress.project(root, at('2026-12-29T21:20:00'))
    assert view['phase'] == 'WAITING_SOURCE' and not view['manual_required']
    assert scheduler.poll(first, state, unexpected)['status'] == 'ALREADY_ATTEMPTED'
    result = scheduler.poll(at('2026-12-29T21:35:00'), state,
                            lambda day: delivered(state, day))
    assert result['attempt_kind'] == 'RETRY' and result['delivery_status'] == 'DELIVERED'
    assert scheduler._retry_count(state, str(target)) == 1


@pytest.mark.parametrize('guard,status', [
    ('pending', 'TARGET_MISMATCH'), ('rollback', 'ROLLBACK_HOLD'),
    ('review', 'WAITING_REVIEW'), ('orphan', 'NO_INITIAL_ATTEMPT'),
])
def test_catch_up_guards_without_initial_attempt(workspace, guard, status):
    root, state = workspace
    if guard == 'pending':
        atomic_json(state / 'scheduler/pending.json', {'target': '2026-12-28'})
    elif guard == 'rollback':
        atomic_json(state / 'rollback.json', {'version': 'previous'})
    elif guard == 'review':
        atomic_json(state / 'issues/review.json', {'status': 'OPEN', 'changes': ['price']})
    else:
        atomic_json(state / 'scheduler/pending.json', {'target': '2026-12-29'})
    when = at('2026-12-29T21:05:00')
    assert scheduler.poll(when, state, unexpected)['status'] == status
    view = progress.project(root, when)
    assert view['manual_required'] and view['next_check_at'] is None


@pytest.mark.parametrize('stamp', [
    '2026-12-12T21:05:00', '2026-12-13T08:40:00', '2026-12-14T08:40:00',
    '2026-12-29T21:15:01', '2026-12-30T08:50:01',
])
def test_no_catch_up_outside_target_trading_day_windows(tmp_path, stamp):
    result = scheduler.poll(at(stamp), tmp_path, unexpected)
    assert result['reason'] == 'OUTSIDE_SCHEDULED_WINDOW'
    assert not (tmp_path / 'scheduler/current.json').exists()


def test_catch_up_still_locks_and_checks_active_target(tmp_path, monkeypatch):
    when = at('2026-12-29T21:05:00')
    with daily.lock_state(tmp_path / 'scheduler'):
        with pytest.raises(BlockingIOError):
            scheduler.poll(when, tmp_path, unexpected)
    monkeypatch.setattr(delivery, 'active_date', lambda *a: date(2026, 12, 28))
    assert scheduler.poll(when, tmp_path, unexpected)['status'] == 'TARGET_MISMATCH'


@pytest.mark.parametrize('stamp,next_check', [
    ('2026-12-29T20:41:00', '2026-12-29T21:05:00+08:00'),
    ('2026-12-29T21:05:07', '2026-12-29T21:05:00+08:00'),
    ('2026-12-29T21:16:00', '2026-12-29T21:35:00+08:00'),
    ('2026-12-29T23:00:00', '2026-12-30T08:40:00+08:00'),
    ('2026-12-30T08:45:00', '2026-12-30T08:40:00+08:00'),
    ('2026-12-30T08:50:00', '2026-12-30T08:40:00+08:00'),
    ('2026-12-30T08:50:01', None),
])
def test_progress_waits_for_any_remaining_initial_window(workspace, stamp, next_check):
    root, state = workspace
    before = sorted(state.rglob('*'))
    view = progress.project(root, at(stamp))
    assert view['next_check_at'] == next_check
    assert view['manual_required'] is (next_check is None)
    assert view['phase'] == ('WAITING_FIRST' if next_check else 'MANUAL_REQUIRED')
    assert ('待人工处理' in progress.label(view)) is (next_check is None)
    assert sorted(state.rglob('*')) == before


def test_scheduler_only_failure_stays_retryable_through_final_window(workspace):
    root, state = workspace
    result = scheduler.poll(at('2026-12-29T21:05:00'), state,
                            lambda day: {'status': 'FAILED', 'failure_class': 'INTERRUPTED'})
    assert result['attempt_kind'] == 'INITIAL'
    view = progress.project(root, at('2026-12-30T08:45:00'))
    assert not view['manual_required'] and view['phase'] == 'RETRY_WAITING'
    assert view['next_check_at'] == '2026-12-30T08:40:00+08:00'
    assert progress.project(root, at('2026-12-30T08:51:00'))['manual_required']


def test_catch_up_failure_preserves_retry_after_and_nonretryable_guards(tmp_path):
    first = at('2026-12-29T21:05:07')
    result = scheduler.poll(first, tmp_path,
                            lambda day: {'status': 'FAILED', 'failure_class': 'SOURCE_NOT_READY',
                                         'retry_after_seconds': 3600})
    assert result['next_retry_at'] == '2026-12-29T22:05:07+08:00'
    assert result['next_check_at'] == '2026-12-29T22:30:00+08:00'
    assert scheduler.poll(at('2026-12-29T21:35:00'), tmp_path, unexpected)['status'] == 'WAITING'
    result = scheduler.poll(at('2026-12-29T22:30:00'), tmp_path,
                            lambda day: {'status': 'FAILED', 'failure_class': 'NON_RETRYABLE'})
    assert result['manual_required']
    assert scheduler.poll(at('2026-12-30T08:40:00'), tmp_path, unexpected)['status'] == 'RETRY_SKIPPED'


def test_catch_up_retry_limit_and_delivery_verify_cooldown(tmp_path, monkeypatch):
    result = scheduler.poll(at('2026-12-29T21:05:00'), tmp_path,
                            lambda day: {'status': 'FAILED', 'failure_class': 'DELIVERY_VERIFY'})
    assert result['next_retry_at'] == '2026-12-29T21:07:00+08:00'
    assert result['next_check_at'] == '2026-12-29T21:35:00+08:00'
    monkeypatch.setattr(schedule, 'MAX_RETRIES', 0)
    assert scheduler.poll(at('2026-12-29T21:35:00'), tmp_path, unexpected)['status'] == 'RETRY_LIMIT'


def test_catch_up_interrupted_child_is_persisted_and_retryable(tmp_path):
    def interrupted(day):
        raise OSError('synthetic child launch failure')

    result = scheduler.poll(at('2026-12-29T21:05:00'), tmp_path, interrupted)
    assert result['status'] == 'FAILED' and result['failure_class'] == 'INTERRUPTED'
    assert delivery.read(tmp_path / 'scheduler/current.json') == result
    assert delivery.read(tmp_path / 'scheduler/pending.json')['next_check_at'] == (
        '2026-12-29T21:35:00+08:00'
    )
    result = scheduler.poll(at('2026-12-29T21:35:00'), tmp_path,
                            lambda day: delivered(tmp_path, day))
    assert result['attempt_kind'] == 'RETRY'


def test_catch_up_never_accepts_tampered_delivery(tmp_path):
    scheduler.poll(at('2026-12-29T21:05:00'), tmp_path,
                   lambda day: delivered(tmp_path, day))
    version = daily.release_path(tmp_path)
    (version / delivery.REPORT).write_text('tampered')
    # Missing pending after delivery cannot authorize a fresh production attempt.
    assert scheduler.poll(at('2026-12-29T21:35:00'), tmp_path, unexpected)['status'] == (
        'TARGET_MISMATCH'
    )


def test_next_day_open_retains_v220_rollover_semantics(workspace):
    root, state = workspace
    scheduler.poll(at('2026-12-28T20:30:00'), state,
                   lambda day: {'status': 'FAILED', 'failure_class': 'SOURCE_NOT_READY'})
    when = at('2026-12-29T20:30:00')
    view = progress.project(root, when)
    assert view['phase'] == 'WAITING_FIRST' and not view['manual_required']
    result = scheduler.poll(when, state,
                            lambda day: {'status': 'FAILED', 'failure_class': 'SOURCE_NOT_READY'})
    assert result['target'] == '2026-12-29' and result['attempt_kind'] == 'INITIAL'
    assert delivery.read(state / 'scheduler/pending.json')['target'] == '2026-12-29'
