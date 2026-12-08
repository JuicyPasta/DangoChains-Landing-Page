"""Tests for check_feed.py, the tripwire that warns before the daily runs out (DangoChains #28).

Run: uv run --no-project --with pytest pytest -p no:cacheprovider -q scripts
"""
import calendar
import datetime as dt
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import check_feed  # noqa: E402

TODAY = dt.date(2026, 12, 8)


def months(first, last):
    y, m = int(first[:4]), int(first[5:])
    while f'{y:04d}-{m:02d}' <= last:
        yield f'{y:04d}-{m:02d}'
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)


def days_of(month, through):
    y, m = int(month[:4]), int(month[5:])
    for day in range(1, calendar.monthrange(y, m)[1] + 1):
        d = dt.date(y, m, day).isoformat()
        if d <= through:
            yield d


def write(path, doc):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(doc), encoding='utf-8')


def make_site(root, feed_through='2027-02-28', bridge_through='2027-02-28'):
    feed = root / 'feed' / 'v1'
    tiers = {}
    for tier in check_feed.TIERS:
        tiers[tier] = list(months('2026-01', feed_through[:7]))
        for month in tiers[tier]:
            write(feed / tier / f'{month}.json', {'version': 1, 'tier': tier, 'month': month, 'puzzles': [
                {'id': d[8:].lstrip('0'), 'date': d, 'number': 1, 'categories': []} for d in days_of(month, feed_through)]})
    write(feed / 'index.json', {'version': 1, 'epoch': '2026-01-01', 'throughDate': feed_through, 'tiers': tiers})
    bridge = root / 'bridge' / 'data' / 'v1'
    bm = list(months('2026-11', bridge_through[:7]))
    for month in bm:
        write(bridge / f'{month}.json', {'version': 1, 'month': month, 'puzzles': [
            {'date': d, 'number': 1, 'tiers': {t: {} for t in check_feed.TIERS}} for d in days_of(month, bridge_through)]})
    write(bridge / 'index.json', {'version': 1, 'epoch': '2026-01-01', 'through': bridge_through, 'months': bm})
    return root


def problems(root, min_days=28):
    return check_feed.check(check_feed.LocalSite(str(root)), TODAY, min_days)


def test_a_complete_site_passes(tmp_path):
    assert problems(make_site(tmp_path)) == []


def test_feed_through_date_too_close(tmp_path):
    found = problems(make_site(tmp_path, feed_through='2026-12-31'))
    assert len(found) == 1 and 'feed throughDate 2026-12-31' in found[0]


def test_bridge_through_too_close(tmp_path):
    found = problems(make_site(tmp_path, bridge_through='2026-12-31'))
    assert len(found) == 1 and 'bridge through 2026-12-31' in found[0]


def test_the_margin_is_a_parameter(tmp_path):
    root = make_site(tmp_path)
    assert problems(root, min_days=82) == []
    assert len(problems(root, min_days=83)) == 2


def test_a_missing_month_file(tmp_path):
    root = make_site(tmp_path)
    os.remove(root / 'feed' / 'v1' / 'hard' / '2026-06.json')
    os.remove(root / 'bridge' / 'data' / 'v1' / '2027-01.json')
    found = problems(root)
    assert any('hard/2026-06.json' in p for p in found)
    assert any('bridge/data/v1/2027-01.json' in p for p in found)


def test_a_month_missing_from_the_index(tmp_path):
    root = make_site(tmp_path)
    index = json.loads((root / 'feed' / 'v1' / 'index.json').read_text())
    index['tiers']['easy'].remove('2026-03')
    write(root / 'feed' / 'v1' / 'index.json', index)
    assert any('easy' in p and '2026-03' in p for p in problems(root))


def test_a_month_file_missing_a_day(tmp_path):
    root = make_site(tmp_path)
    path = root / 'feed' / 'v1' / 'medium' / '2027-01.json'
    doc = json.loads(path.read_text())
    doc['puzzles'] = [p for p in doc['puzzles'] if p['date'] != '2027-01-15']
    write(path, doc)
    assert any('medium/2027-01.json' in p and '2027-01-15' in p for p in problems(root))


def test_the_real_checkout_passes():
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    assert check_feed.check(check_feed.LocalSite(root), TODAY, 28) == []


@pytest.mark.parametrize('argv,code', [(['--root', 'FIXTURE'], 0), (['--root', 'FIXTURE', '--min-days', '400'], 1)])
def test_main_exit_code(tmp_path, argv, code, capsys):
    make_site(tmp_path)
    argv = [str(tmp_path) if a == 'FIXTURE' else a for a in argv]
    assert check_feed.main(argv + ['--today', TODAY.isoformat()]) == code


class _Hiccup:
    """urlopen that fails `fails` times with `error`, then answers 200."""

    def __init__(self, fails, error):
        self.fails, self.error, self.calls = fails, error, 0

    def __call__(self, req, timeout=None):
        self.calls += 1
        if self.calls <= self.fails:
            raise self.error

        class R:
            status = 200

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def read(self, *a):
                return b'{"ok": 1}'
        return R()


def _live(monkeypatch, urlopen):
    waits = []
    site = check_feed.LiveSite('https://example.invalid')
    site.sleep = waits.append
    monkeypatch.setattr(check_feed.urllib.request, 'urlopen', urlopen)
    return site, waits


def test_live_waits_out_a_short_outage(monkeypatch):
    err = check_feed.urllib.error.HTTPError('u', 503, 'down', {}, None)
    site, waits = _live(monkeypatch, _Hiccup(3, err))
    assert site.missing(['feed/v1/index.json']) == []
    assert waits == [5, 10, 20]


def test_live_reads_json_through_a_network_error(monkeypatch):
    site, waits = _live(monkeypatch, _Hiccup(1, OSError('reset')))
    assert site.read_json('feed/v1/index.json') == {'ok': 1}
    assert waits == [5]


def test_live_a_404_is_missing_at_once(monkeypatch):
    err = check_feed.urllib.error.HTTPError('u', 404, 'gone', {}, None)
    site, waits = _live(monkeypatch, _Hiccup(99, err))
    assert site.missing(['feed/v1/easy/2099-01.json']) == ['feed/v1/easy/2099-01.json']
    assert waits == []


def test_live_a_lasting_outage_counts_as_missing(monkeypatch):
    site, waits = _live(monkeypatch, _Hiccup(99, OSError('down')))
    assert site.missing(['feed/v1/index.json']) == ['feed/v1/index.json']
    assert waits == [5, 10, 20, 40]
