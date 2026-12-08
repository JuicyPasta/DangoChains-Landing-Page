#!/usr/bin/env python3
"""Tripwire: fail while the published daily is about to run out (DangoChains #28).

The puzzle feed (feed/v1/, DangoChains/scripts/build_feed.py) and the bridge data
(bridge/data/v1/, DangoChains/tools/bridge/bridge.py publish) are built once, years
ahead: past the last written board each date replays an earlier one, so nothing has
to be published on a schedule. This checks that it holds:
  * feed/v1/index.json `throughDate` and bridge/data/v1/index.json `through` are at
    least --min-days (default 28) after today (America/New_York);
  * the index lists, and the site serves, a month file for every month from the
    first (feed: 2026-01 for each tier; bridge: 2026-11) through that date;
  * checkout: every month file is valid JSON for its tier and month with a board for
    every day up to that date. --live checks the existence of every file and the
    content of the current month only.
Exit 1 with one line per problem.

  python3 scripts/check_feed.py --live          # the live site, https://dangochains.com
  python3 scripts/check_feed.py                 # this checkout
The study-pages Action runs `--min-days 365` on its checkout of main (what Pages serves;
no network, so no false alarms), so a failure email arrives a year before the feed's end (HORIZON in build_feed.py, 2036-12-31). To extend it, raise
HORIZON in both scripts and rebuild (README → feed/v1/).
Tests: uv run --no-project --with pytest pytest -p no:cacheprovider -q scripts
"""
import argparse
import calendar
import concurrent.futures
import datetime as dt
import json
import os
import sys
import time
import urllib.error
import urllib.request
from zoneinfo import ZoneInfo

TIERS = ('easy', 'medium', 'hard')
FEED_FIRST, BRIDGE_FIRST = '2026-01', '2026-11'
LIVE = 'https://dangochains.com'


class LocalSite:
    """A checkout: paths are relative to its root."""
    deep = True

    def __init__(self, root):
        self.root = root

    def _path(self, path):
        return os.path.join(self.root, *path.split('/'))

    def read_json(self, path):
        with open(self._path(path), encoding='utf-8') as f:
            return json.load(f)

    def missing(self, paths):
        return [p for p in paths if not os.path.isfile(self._path(p))]


class LiveSite:
    """The published site, read over plain GETs and HEADs."""
    deep = False
    HEADERS = {'User-Agent': 'dangochains-feed-check'}

    def __init__(self, base=LIVE):
        self.base = base.rstrip('/')

    # A Pages or network hiccup is retried with a growing wait (5, 10, 20, 40 s) before
    # a file counts as missing, so one bad minute doesn't read as the feed running out.
    ATTEMPTS, FIRST_WAIT = 5, 5
    sleep = staticmethod(time.sleep)

    def _retrying(self, call):
        for attempt in range(self.ATTEMPTS):
            try:
                return call()
            except urllib.error.HTTPError as e:
                if e.code == 404 or attempt == self.ATTEMPTS - 1:
                    raise
            except OSError:
                if attempt == self.ATTEMPTS - 1:
                    raise
            self.sleep(self.FIRST_WAIT * 2 ** attempt)

    def read_json(self, path):
        req = urllib.request.Request(f'{self.base}/{path}', headers=self.HEADERS)

        def get():
            with urllib.request.urlopen(req, timeout=30) as r:
                return json.load(r)
        return self._retrying(get)

    def _exists(self, path):
        req = urllib.request.Request(f'{self.base}/{path}', method='HEAD', headers=self.HEADERS)

        def head():
            with urllib.request.urlopen(req, timeout=30) as r:
                return r.status == 200
        try:
            return self._retrying(head)
        except OSError:
            return False

    def missing(self, paths):
        with concurrent.futures.ThreadPoolExecutor(16) as pool:
            return [p for p, ok in zip(paths, pool.map(self._exists, paths)) if not ok]


def months(first, last):
    y, m = int(first[:4]), int(first[5:7])
    out = []
    while f'{y:04d}-{m:02d}' <= last[:7]:
        out.append(f'{y:04d}-{m:02d}')
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return out


def missing_days(doc, month, through, tier=None):
    """Problems with one month file: its tier and month, and a board for each day up to `through`."""
    if doc.get('version') != 1 or doc.get('month') != month or (tier and doc.get('tier') != tier):
        return ['wrong version, tier or month']
    y, m = int(month[:4]), int(month[5:])
    want = [dt.date(y, m, d).isoformat() for d in range(1, calendar.monthrange(y, m)[1] + 1)]
    have = {p.get('date') for p in doc.get('puzzles') or []}
    gone = [d for d in want if d <= through and d not in have]
    return [f'no board on {", ".join(gone[:5])}{" …" if len(gone) > 5 else ""}'] if gone else []


def check(site, today, min_days):
    """Every problem found, as one line each; [] when the daily is safe for min_days."""
    problems = []
    need = today + dt.timedelta(days=min_days)
    parts = [('feed', 'feed/v1', 'throughDate', FEED_FIRST, TIERS),
             ('bridge', 'bridge/data/v1', 'through', BRIDGE_FIRST, (None,))]
    for name, base, key, first, tiers in parts:
        try:
            index = site.read_json(f'{base}/index.json')
            through = dt.date.fromisoformat(index[key])
        except (OSError, ValueError, KeyError, TypeError) as e:
            problems.append(f'{base}/index.json unreadable: {e}')
            continue
        if through < need:
            problems.append(f'{name} {key} {through} is {(through - today).days} days ahead; '
                            f'need {min_days} ({need}). Rebuild it (README → feed/v1/).')
        want = months(first, through.isoformat())
        files = []
        for tier in tiers:
            listed = index.get('tiers', {}).get(tier) if tier else index.get('months')
            gaps = sorted(set(want) - set(listed or []))
            if gaps:
                problems.append(f'{base}/index.json lists no {tier or "bridge"} month {", ".join(gaps[:5])}')
            files += [(f'{base}/{tier}/{m}.json' if tier else f'{base}/{m}.json', m, tier) for m in want]
        missing = set(site.missing([f for f, _, _ in files]))
        problems += [f'{f} is missing' for f in sorted(missing)]
        current = today.isoformat()[:7]
        for path, month, tier in files:
            if path in missing or not (site.deep or month == current):
                continue
            try:
                found = missing_days(site.read_json(path), month, through.isoformat(), tier)
            except (OSError, ValueError) as e:
                found = [f'unreadable: {e}']
            problems += [f'{path}: {p}' for p in found]
    return problems


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--live', nargs='?', const=LIVE, metavar='BASE', help=f'check the published site (default {LIVE})')
    ap.add_argument('--root', default=os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                    help='checkout to check (default: this one)')
    ap.add_argument('--min-days', type=int, default=28, help='days the feed must reach past today (default 28)')
    ap.add_argument('--today', type=dt.date.fromisoformat,
                    default=dt.datetime.now(ZoneInfo('America/New_York')).date())
    a = ap.parse_args(argv)
    site = LiveSite(a.live) if a.live else LocalSite(a.root)
    problems = check(site, a.today, a.min_days)
    where = a.live or a.root
    for p in problems:
        print(f'PROBLEM {p}')
    if problems:
        print(f'FAIL {where}: {len(problems)} problems (today {a.today}, need {a.min_days} days)')
        return 1
    feed = site.read_json('feed/v1/index.json')['throughDate']
    bridge = site.read_json('bridge/data/v1/index.json')['through']
    print(f'OK {where}: feed through {feed}, bridge through {bridge} '
          f'(today {a.today}, need {a.min_days} days)')
    return 0


if __name__ == '__main__':
    sys.exit(main())
