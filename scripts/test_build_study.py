"""Tests for build_study.py's handling of replayed boards (DangoChains #28).

Past the last written board the feed replays the board of the same day a year before,
marked `"replayOf": "YYYY-MM-DD"`. Its day page points search engines at the original
(canonical, out of the sitemap), and topic and JLPT pages list each group once, from
the original day.

Run: uv run --no-project --with pytest pytest -p no:cacheprovider -q scripts
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import build_study  # noqa: E402


def board(date, replay_of=None, name='Counters for flat things'):
    p = {'id': str(int(date[8:])), 'date': date, 'number': 1, 'categories': [
        {'name': name if g == 0 else f'Group {g}', 'nameJp': '', 'difficulty': d,
         'words': [f'{d}{n}' for n in range(4)], 'glosses': ['x'] * 4}
        for g, d in enumerate(['easy', 'medium', 'hard', 'expert'])]}
    if replay_of:
        p['replayOf'] = replay_of
    return p


def day(date, replay_of=None):
    return {t: (board(date, replay_of), {}) for t in build_study.TIERS}


def front(page):
    return page.split('---\n')[1]


def test_a_replayed_day_page_is_canonical_to_its_original_and_out_of_the_sitemap():
    page = build_study.day_page('2027-04-01', day('2027-04-01', '2026-04-01'), '2027-03-31', None)
    assert 'canonical_url: /study/2026-04-01/\n' in front(page)
    assert 'sitemap: false\n' in front(page)
    assert 'sitemap: true' not in front(page)


def test_a_written_day_page_keeps_its_own_url():
    page = build_study.day_page('2026-04-01', day('2026-04-01'), None, '2026-04-02')
    assert 'canonical_url' not in front(page)
    assert 'sitemap: true\n' in front(page)


def test_topic_pages_list_a_replayed_group_once_from_its_original_day():
    days = {'2026-04-01': day('2026-04-01'), '2027-04-01': day('2027-04-01', '2026-04-01')}
    topics = build_study.collect_topics(days, '2027-05-01')
    slug = build_study.topic_of('Counters for flat things')
    assert slug
    assert [(d, t) for d, t, _, _ in topics[slug]] == [('2026-04-01', 'easy')]


def test_jlpt_pages_count_a_replayed_word_once_from_its_original_day():
    days = {'2026-04-01': day('2026-04-01'), '2027-04-01': day('2027-04-01', '2026-04-01')}
    found = build_study.collect_jlpt(days, '2027-05-01', {'easy0': [('easy0', 5)]})
    assert found[5]['easy0']['date'] == '2026-04-01'
    assert found[5]['easy0']['count'] == 3  # one sighting per tier, none from the replay


def test_load_feed_reads_no_month_after_through():
    days = build_study.load_feed('2026-02-10')
    assert max(days) == '2026-02-28' and min(days) == '2026-01-01'
