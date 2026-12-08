#!/usr/bin/env python3
"""Build the study pages (BACKLOG #25): one page per past day with all three boards'
groups, readings and English meanings behind a spoiler gate, plus a hub at /study/.

Reads the published feed (feed/v1/{tier}/{YYYY-MM}.json) and writes Jekyll pages:
  study/index.html               hub, newest month first
  study/YYYY-MM-DD/index.html    one page per day, epoch .. --through
  study/topics/, study/jlpt/     topic pages and JLPT N5-N1 word lists (boards 8+ days old)

Only days strictly before today (America/New_York) are published by default, so the
current daily is never spoiled. The feed runs years ahead (DangoChains #28): past the last
written board a day replays an earlier one (`replayOf`). A replayed day still gets its page,
canonical to the original's and left out of the sitemap; topic and JLPT pages skip replays,
so each group is listed once, from its original day. Re-run after every feed rebuild and on each sweep:
  python3 scripts/build_study.py            # through yesterday ET
  python3 scripts/build_study.py --check    # exit 1 if pages are missing or stale
"""
import argparse
import datetime as dt
import html
import json
import os
import re
import sys
from zoneinfo import ZoneInfo

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FEED = os.path.join(ROOT, 'feed', 'v1')
OUT = os.path.join(ROOT, 'study')
TIERS = ['easy', 'medium', 'hard']
TIER_NAMES = {'easy': 'Easy', 'medium': 'Normal', 'hard': 'Hard'}
TIER_BLURB = {
    'easy': 'everyday words, mostly kana',
    'medium': 'about JLPT N4 to N3',
    'hard': 'N2 and up: idioms, 熟語 and readings',
}
LEVEL_MARK = {'easy': '🔴', 'medium': '🟠', 'hard': '🟢', 'expert': '⚪'}
LEVEL_NAME = {'easy': 'easiest', 'medium': 'second', 'hard': 'third', 'expert': 'trickiest'}

e = html.escape

# Hepburn romaji for the reading columns of the topic reference tables (beginners searching
# "family in japanese" can't read kana yet). Long o/u/a/e get macrons like the phrase pages
# (おとうさん → otōsan); いい stays ii. Returns '' for anything that isn't plain kana.
_KANA_DIGRAPHS = {
    'きゃ': 'kya', 'きゅ': 'kyu', 'きょ': 'kyo', 'しゃ': 'sha', 'しゅ': 'shu', 'しょ': 'sho', 'しぇ': 'she',
    'ちゃ': 'cha', 'ちゅ': 'chu', 'ちょ': 'cho', 'ちぇ': 'che', 'にゃ': 'nya', 'にゅ': 'nyu', 'にょ': 'nyo',
    'ひゃ': 'hya', 'ひゅ': 'hyu', 'ひょ': 'hyo', 'みゃ': 'mya', 'みゅ': 'myu', 'みょ': 'myo',
    'りゃ': 'rya', 'りゅ': 'ryu', 'りょ': 'ryo', 'ぎゃ': 'gya', 'ぎゅ': 'gyu', 'ぎょ': 'gyo',
    'じゃ': 'ja', 'じゅ': 'ju', 'じょ': 'jo', 'じぇ': 'je', 'ぢゃ': 'ja', 'ぢゅ': 'ju', 'ぢょ': 'jo',
    'びゃ': 'bya', 'びゅ': 'byu', 'びょ': 'byo', 'ぴゃ': 'pya', 'ぴゅ': 'pyu', 'ぴょ': 'pyo',
    'てぃ': 'ti', 'でぃ': 'di', 'とぅ': 'tu', 'ふぁ': 'fa', 'ふぃ': 'fi', 'ふぇ': 'fe', 'ふぉ': 'fo',
    'うぃ': 'wi', 'うぇ': 'we', 'うぉ': 'wo', 'ゔぁ': 'va', 'ゔぃ': 'vi', 'ゔぇ': 've', 'ゔぉ': 'vo',
}
_KANA = dict(zip(
    'あいうえおかきくけこさしすせそたちつてとなにぬねのはひふへほまみむめもやゆよらりるれろわをん'
    'がぎぐげござじずぜぞだぢづでどばびぶべぼぱぴぷぺぽぁぃぅぇぉゔ',
    'a i u e o ka ki ku ke ko sa shi su se so ta chi tsu te to na ni nu ne no ha hi fu he ho ma mi mu me mo '
    'ya yu yo ra ri ru re ro wa o n ga gi gu ge go za ji zu ze zo da ji zu de do ba bi bu be bo pa pi pu pe po '
    'a i u e o vu'.split()))
_MACRON = {'a': 'ā', 'i': 'ī', 'u': 'ū', 'e': 'ē', 'o': 'ō'}


def _romaji_word(kana):
    k = ''.join(chr(ord(c) - 0x60) if 'ァ' <= c <= 'ヶ' else c for c in kana)
    out, i, double = [], 0, False
    while i < len(k):
        c = k[i]
        if c == 'っ':
            double, i = True, i + 1
            continue
        if c == 'ー':
            if out and out[-1][-1] in _MACRON:
                out[-1] = out[-1][:-1] + _MACRON[out[-1][-1]]
            i += 1
            continue
        syl = _KANA_DIGRAPHS.get(k[i:i + 2])
        if syl:
            i += 2
        elif c in _KANA:
            syl, i = _KANA[c], i + 1
        else:
            return ''
        if double:
            syl = ('t' + syl) if syl.startswith('ch') else (syl[0] + syl)
            double = False
        if out and out[-1] == 'n' and syl[0] in 'aiueoy':
            out[-1] = "n'"
        out.append(syl)
    s = ''.join(out)
    for a, b in (('ou', 'ō'), ('oo', 'ō'), ('uu', 'ū'), ('aa', 'ā'), ('ee', 'ē')):
        s = s.replace(a, b)
    return s


def romaji(reading):
    """'おとうさん' → 'otōsan'; 'ひたい・おでこ' → 'hitai / odeko'; '' when not plain kana."""
    words = [w for w in re.split(r'[・、/\s]+', reading.replace('〜', '').replace('～', '').strip()) if w]
    # The particle を is its own word in romaji: かさをさす → kasa o sasu.
    out = [' o '.join(_romaji_word(x) for x in w.split('を')).strip() if w != 'を' else 'o' for w in words]
    ok = all(all(_romaji_word(x) for x in w.split('を') if x) for w in words)
    return ' / '.join(out) if out and ok else ''


def reading_td(reading):
    """A reading cell with its romaji on a muted second line (say.js ignores <small>)."""
    rm = romaji(reading)
    tail = f'<small class="rmj" lang="ja-Latn">{e(rm)}</small>' if rm else ''
    return f'<td lang="ja">{e(reading)}{tail}</td>'


def family_td(text):
    """'父（ちち）' → the cell plus 'chichi'; 'おじ（伯父・叔父）' → 'oji'."""
    parts = re.findall(r'[（(]([ぁ-ゖァ-ヺー]+)[）)]', text)
    if not parts:
        m = re.match(r'[ぁ-ゖァ-ヺー]+', text)
        parts = [m.group(0)] if m else []
    rm = ' / '.join(r for r in (romaji(p) for p in parts) if r)
    tail = f'<small class="rmj" lang="ja-Latn">{e(rm)}</small>' if rm else ''
    return f'<td lang="ja">{e(text)}{tail}</td>'


def load_feed(through):
    """{date: {tier: (puzzle, readings)}} for every board in the feed's months up to `through`'s."""
    days = {}
    with open(os.path.join(FEED, 'index.json'), encoding='utf-8') as f:
        index = json.load(f)
    for tier in TIERS:
        for month in index['tiers'][tier]:
            if month > through[:7]:
                continue
            with open(os.path.join(FEED, tier, month + '.json'), encoding='utf-8') as f:
                data = json.load(f)
            readings = data.get('readings') or {}
            for p in data['puzzles']:
                days.setdefault(p['date'], {})[tier] = (p, readings)
    return days


def long_date(d):
    return d.strftime('%A, %B ') + str(d.day) + d.strftime(', %Y')


def short_date(d):
    return d.strftime('%B ') + str(d.day)


def is_kana(ch):
    o = ord(ch)
    return 0x3040 <= o <= 0x30FF or ch in 'ー・〜'


def segments(word, notation):
    """Split the feed's bracket furigana ("お宮参[みやまい]り") into [(text, reading or None)],
    the same way assets/js/dango-board.js parseBracket does."""
    if not notation or '[' not in notation:
        return [(word, None)]
    out, last = [], 0
    for m in re.finditer(r'([^\[\]]*)\[([^\[\]]*)\]', notation):
        chars = list(m.group(1))
        i = len(chars)
        while i > 0 and not is_kana(chars[i - 1]):
            i -= 1
        lead, core = ''.join(chars[:i]), ''.join(chars[i:])
        if not core:
            core, lead = m.group(1), ''
        if lead:
            out.append((lead, None))
        if core:
            out.append((core, m.group(2) or None))
        last = m.end()
    if last < len(notation):
        out.append((notation[last:], None))
    if ''.join(t for t, _ in out) != word:  # notation doesn't spell the word: show it plain
        return [(word, None)]
    return out


def kana(word, notation):
    return ''.join(r or t for t, r in segments(word, notation))


def ruby(word, notation):
    parts = []
    for t, r in segments(word, notation):
        parts.append(f'<ruby>{e(t)}<rt>{e(r)}</rt></ruby>' if r else e(t))
    return f'<span lang="ja">{"".join(parts)}</span>'


def board_section(date, tier, puzzle, readings):
    num = puzzle.get('number')
    title = f'{TIER_NAMES[tier]} #{num}' if num else TIER_NAMES[tier]
    play = f'/play/?d={date}&amp;t={tier}'
    words = [w for c in puzzle['categories'] for w in c['words']]
    order = sorted(words, key=lambda w: kana(w, readings.get(w)))
    out = [f'<section class="st-board" id="{tier}">',
           f'<h2>{e(title)} <small>({e(TIER_BLURB[tier])})</small></h2>',
           # Normal and Hard play with furigana off (readings can be the trick), so their word lists show no readings.
           '<p class="st-words" lang="ja">The 16 words: '
           + '、'.join(ruby(w, readings.get(w)) if tier == 'easy' else f'<span lang="ja">{e(w)}</span>'
                      for w in (order if tier == 'easy' else sorted(words))) + '</p>',
           f'<p><a class="st-play" href="{play}" target="_self">Play this board first</a></p>',
           '<details class="st-answers">',
           f'<summary>Show the four groups (spoilers for {e(title)})</summary>']
    for c in puzzle['categories']:
        lvl = c.get('difficulty', '')
        name_jp = c.get('nameJp')
        head = e(c['name']) + (f' <span lang="ja">（{e(name_jp)}）</span>' if name_jp else '')
        out.append(f'<h3>{LEVEL_MARK.get(lvl, "")} {head}</h3>')
        out.append(group_table(c, readings))
        slug = topic_of(c['name'])
        if slug:
            h1 = next(t[3] for t in TOPICS if t[0] == slug)
            out.append(f'<p class="st-src">More like this: <a href="/study/topics/{slug}/" target="_self">{e(h1)}</a></p>')
    out += ['</details>', '</section>']
    return '\n'.join(out)


STYLE = """<style>
.st-board{margin:1.6em 0 2.2em}
.st-board h2 small{font-weight:normal;font-size:.6em;color:#666}
.st-words{font-size:1.15em;line-height:2.2}
.st-answers summary{cursor:pointer;font-weight:bold;color:#E8892E;padding:.4em 0}
.st-table{border-collapse:collapse;margin:.3em 0 1em;width:100%}
.st-table th,.st-table td{border-bottom:1px solid #e6e6e6;padding:.35em .5em;text-align:left;vertical-align:top}
.st-table td[lang=ja]{font-size:1.1em;white-space:nowrap}
.st-nav{display:flex;justify-content:space-between;gap:1em;margin:2em 0 1em;flex-wrap:wrap}
.st-cta{background:#f6f2ea;border-radius:12px;padding:1em 1.2em;margin:2em 0}
.st-months h2{margin-top:1.4em}
.st-days{display:flex;flex-wrap:wrap;gap:.4em .9em;padding:0;list-style:none}
.st-src{font-size:.9em;color:#666;margin-top:-.4em}
.st-group{font-size:1.25em;margin-top:1.6em}
.st-topics li{margin:.3em 0}
</style>"""

CTA = ('<div class="st-cta"><p><b>Play tomorrow\'s boards when they open.</b> Three new puzzles every day at '
       '<a href="/play/" target="_self">dangochains.com/play</a>, or keep a streak and collect dango in the app: '
       '<a class="playStoreLink" href="https://play.google.com/store/apps/details?id=com.jacksondarrow.dangochains&amp;referrer=utm_source%3Dstudy">Google Play</a> · '
       '<a class="appStoreLink" href="https://apps.apple.com/app/id6757343508?pt=126820905&amp;ct=web-study&amp;mt=8">App Store</a>. '
       'The app\'s one-time archive unlock plays every past board.</p></div>')


def front_matter(title, description, extra='', sitemap=True):
    t = title.replace('"', '\\"')
    d = description.replace('"', '\\"')
    return (f'---\nlayout: page\ntitle: "{t}"\ndescription: "{d}"\nsitemap: {"true" if sitemap else "false"}\n'
            f'{extra}---\n')


def replay_of(tiers):
    """The original date when every board of the day replays the same earlier day, else None."""
    sources = {p.get('replayOf') for p, _ in tiers.values()}
    return sources.pop() if len(sources) == 1 and None not in sources else None


def day_page(date, tiers, prev_date, next_date):
    d = dt.date.fromisoformat(date)
    nums = sorted({p.get('number') for p, _ in tiers.values() if p.get('number')})
    num = f' #{nums[0]}' if len(nums) == 1 else ''
    # Words, not group names: the words are on the board anyway, the groups are the spoiler.
    sample = [sorted((w for c in tiers[t][0]['categories'] for w in c['words']), key=lambda w: kana(w, tiers[t][1].get(w)))[0]
              for t in TIERS if t in tiers]
    sample += sorted((w for c in tiers[TIERS[-1]][0]['categories'] for w in c['words']) if TIERS[-1] in tiers else [])[:2]
    # Searchers land here looking up a word, so the title leads with three of the board's words.
    title = (', '.join(list(dict.fromkeys(sample))[:3]) + f': Japanese words with readings, {short_date(d)}, {d.year}'
             + (f' ({num.strip()})' if num else ''))
    desc = (f'All three DangoChains boards for {long_date(d)} (Easy, Normal, Hard): 48 Japanese words with '
            f'readings and English meanings, sorted into their groups behind a spoiler gate. Words include '
            + '、'.join(dict.fromkeys(sample)) + '.')
    original = replay_of(tiers)
    # A replay repeats its original's words: search engines get the original's page instead.
    matter = (front_matter(title, desc, f'canonical_url: /study/{original}/\n', sitemap=False) if original
              else front_matter(title, desc))
    body = [matter, '{% raw %}', STYLE,
            f'<h1>DangoChains{e(num)}: {e(long_date(d))}</h1>',
            '<p>Three Japanese word-grouping puzzles for learners: 16 words each, four hidden groups of four. '
            'Each board below lists its words with readings. Play it first, then open the groups to see the '
            'answers with English meanings. <a href="/how-to-play/" target="_self">How to play</a></p>']
    for t in TIERS:
        if t in tiers:
            p, r = tiers[t]
            body.append(board_section(date, t, p, r))
    nav = ['<nav class="st-nav">']
    nav.append(f'<a href="/study/{prev_date}/" target="_self">← {e(short_date(dt.date.fromisoformat(prev_date)))}</a>' if prev_date else '<span></span>')
    nav.append('<a href="/study/" target="_self">All past puzzles</a>')
    nav.append(f'<a href="/study/{next_date}/" target="_self">{e(short_date(dt.date.fromisoformat(next_date)))} →</a>' if next_date else '<span></span>')
    nav.append('</nav>')
    body += ['\n'.join(nav), CTA,
             '<p><small>Meanings are short glosses written for each puzzle. Readings follow the app\'s furigana.</small></p>',
             '{% endraw %}']
    return '\n'.join(body) + '\n'


def hub_page(dates):
    by_month = {}
    for date in dates:
        by_month.setdefault(date[:7], []).append(date)
    title = 'Past puzzles: answers, readings and meanings'
    desc = ('Every past DangoChains board, day by day: Japanese word groups for learners with readings and English '
            'meanings, behind spoiler gates. Easy, Normal and Hard for each day since January 2026.')
    body = [front_matter(title, desc), '{% raw %}', STYLE,
            '<h1>Past puzzles</h1>',
            f'<p>{len(dates)} days of DangoChains, three boards a day. Each page lists the 16 words of every board with '
            'readings, then the four groups with English meanings behind a spoiler gate. Today\'s boards are at '
            '<a href="/play/" target="_self">Play</a>; the last 7 days are free to play there.</p>',
            '<p><b>By topic:</b> <a href="/study/topics/" target="_self">counters, kanji readings, keigo, wasei-eigo, '
            'loanwords, abbreviations and more</a></p>',
            '<p><b>By JLPT level:</b> <a href="/study/jlpt/n5/" target="_self">N5</a> · '
            '<a href="/study/jlpt/n4/" target="_self">N4</a> · <a href="/study/jlpt/n3/" target="_self">N3</a> · '
            '<a href="/study/jlpt/n2/" target="_self">N2</a> · <a href="/study/jlpt/n1/" target="_self">N1</a></p>',
            '<div class="st-months">']
    for month in sorted(by_month, reverse=True):
        m = dt.date.fromisoformat(month + '-01')
        body.append(f'<h2>{m.strftime("%B %Y")}</h2><ul class="st-days">')
        for date in sorted(by_month[month], reverse=True):
            d = dt.date.fromisoformat(date)
            body.append(f'<li><a href="/study/{date}/" target="_self">{e(short_date(d))}</a></li>')
        body.append('</ul>')
    body += ['</div>', CTA, '{% endraw %}']
    return '\n'.join(body) + '\n'


# ---------- topic pages (/study/topics/<slug>/) ----------
# Each topic collects every past group whose English name matches its pattern. Topic pages show answers
# openly, so they only use boards at least TOPIC_LAG_DAYS old: the web daily keeps the last 7 days playable.
TOPIC_LAG_DAYS = 8
TOPICS = [
    # slug, pattern on the group name, page title, h1, intro
    ('counters', r'^Counted with|\b[Cc]ounters?\b',
     'Japanese counters with examples (本, 枚, 羽, 台 and more)', 'Japanese counters',
     'Japanese counts things with counter words chosen by shape or kind: 本 for long thin things, 枚 for flat ones, '
     '羽 for birds (and, traditionally, rabbits). Each group below is four words that take the same counter.'),
    ('special-readings', r'[Ss]pecial readings?|read as a whole',
     'Special readings (jukujikun): 今日, 果物, 眼鏡, 二十歳…', 'Special readings (熟字訓)',
     'Some words are read as a whole, not kanji by kanji: 果物 is くだもの, 二十歳 is はたち. Learn them as units.'),
    ('kanji-readings', r'\bread [぀-ヿ]|\bread as\b',
     "Onyomi vs kunyomi: Japanese kanji readings with examples", "Kanji readings: on'yomi, kun'yomi and surprises",
     'Most kanji have several readings. Each group below shares one kanji or sound read the same, often unexpected, way.'),
    ('two-readings', r'[Tt]wo readings',
     'Japanese words with two readings and two meanings (人気, 一日, 最中…)', 'One spelling, two readings, two meanings',
     'These words are written the same but change meaning with their reading, like 人気 (にんき, popularity; ひとけ, signs of people).'),
    ('collocations', r'^Things you ',
     'Japanese verb collocations: what you 打つ, 結ぶ, 交わす and more', 'Japanese verb collocations',
     'Japanese verbs pair with nouns in ways English doesn\'t: you 打つ an email and an injection, and 結ぶ a contract. '
     'Each group below is four things that go with the same verb.'),
    ('wasei-eigo', r'Made-in-Japan English|[Ww]asei',
     'Wasei-eigo: made-in-Japan English words with meanings', 'Wasei-eigo (和製英語): made-in-Japan English',
     'These look like English but were coined in Japan, and an English speaker may not understand them.'),
    ('loanwords', r'^From (?:German|French|Portuguese|Dutch|Italian|Spanish|Korean|Chinese|Russian|Sanskrit|Ainu)',
     'Japanese loanwords from German, French, Portuguese and Dutch', 'Japanese loanwords that aren\'t from English',
     'Katakana isn\'t only English. Medicine and mountaineering came from German, bread from Portuguese, beer from Dutch.'),
    ('english-from-japanese', r'English borrowed|Japanese words English',
     'English words borrowed from Japanese', 'English words that came from Japanese',
     'Words English took from Japanese, with their original readings and meanings.'),
    ('abbreviations', r'^Shortened',
     'Japanese abbreviations: 就活, 部活, 終電, スマホ and more', 'Japanese abbreviations (略語)',
     'Japanese clips long words and phrases: 就職活動 becomes 就活, スマートフォン becomes スマホ.'),
    ('keigo', r'[Hh]umble|[Hh]onorific|[Kk]eigo|kenjougo|sonkeigo|[Rr]espectful',
     'Keigo: Japanese honorific (尊敬語) and humble (謙譲語) verbs with examples', 'Keigo: humble and honorific verbs',
     'Polite Japanese swaps everyday verbs for humble forms (about yourself) or honorific forms (about others).'),
    ('idioms', r'[Ii]diom|四字|[Ff]our-character|[Pp]roverb|ことわざ',
     'Japanese proverbs (ことわざ) and four-kanji idioms (四字熟語) with meanings', 'Japanese idioms and proverbs',
     'Groups of idioms and proverbs that share a word or an idea.'),
    ('false-friends', r"(?:that|which) (?:isn't|aren't|don't|doesn't)|n't about|not about",
     'Kanji that don\'t mean what they look like (目 that isn\'t an eye…)', 'Kanji that don\'t mean what they look like',
     'A kanji\'s everyday meaning can mislead: 猫背 isn\'t about cats and 目次 isn\'t about eyes.'),
    ('hidden-words', r'^Hidden|\bhides?\b',
     'Hidden words: Japanese words with another word inside', 'Hidden words',
     'Each word hides a smaller one: セミナー hides セミ (cicada), 危ない hides あぶ (horsefly).'),
    ('palindromes', r'[Pp]alindrome',
     'Japanese palindromes (回文) in kana', 'Japanese palindromes (回文)',
     'Words that read the same backwards in kana.'),
    # Everyday-vocabulary topics (2026-11-11). After the wordplay topics, so a group keeps its older page.
    ('onomatopoeia', r'[Oo]nomatop|[Mm]imetic|[Ss]ound words|\b(?:[Aa]nimal|[Kk]itchen|[Vv]ehicle|[Rr]ain|[Ww]ind|[Ww]eather|[Ee]veryday) sounds\b|擬音|擬態|オノマトペ',
     'Japanese onomatopoeia: animal and everyday sounds (モー, ケロケロ, ジュージュー…)', 'Japanese onomatopoeia (擬音語)',
     'Japanese has a set word for most sounds: a cow says モー, a frog ケロケロ, and a frying pan goes ジュージュー. '
     'Each group below is four sound words that belong together.'),
    ('body-parts', r'\b[Bb]ody\b|\b[Ff]ace\b',
     'Japanese body parts vocabulary: 首, 背中, ひざ, 鼻 and more', 'Body parts in Japanese',
     'Words for the body and the face, grouped the way the puzzles use them. Some groups play with the words, '
     'like words that start with a body part.'),
    ('weather', r'[Ww]eather|[Rr]ainy season|\b[Ss]ky\b|[Ss]torm|\b[Ss]now\b|\b[Rr]ain\b|[Tt]yphoon',
     'Weather in Japanese: 雨, 雪, 台風, 梅雨, 虹 and other weather words', 'Weather and sky words in Japanese',
     'Rain, storms, the rainy season (梅雨) and what you see in the sky, grouped.'),
    ('animals', r'\b[Aa]nimals?\b|\b[Bb]irds?\b|[Cc]reatures|[Zz]odiac|\b[Ii]nsects?\b|\b[Ff]ish\b|[Pp]ets?\b|^(?:Bugs|Real bugs(?: with 虫 in the name)?)$',
     'Animals and insects in Japanese: 犬, 牛, うさぎ, 蝶, 蝉, クジラ and more', 'Animals in Japanese',
     'Pets, zoo and farm animals, birds, insects and sea creatures. Animal names are written in kanji, hiragana '
     'or katakana, and all three are common.'),
    ('food', r'\b[Ff]oods?\b|[Vv]egetables?|\b[Ff]ruits?\b|[Ss]weets|\b[Dd]rinks\b|[Ss]ushi|[Tt]oppings|\b[Dd]ishes\b|[Ss]nacks|[Bb]ento|[Ss]easonings?',
     'Japanese food names: dishes, fruits, vegetables, sweets and drinks with readings', 'Food and drink in Japanese',
     'Vegetables, fruit, Japanese sweets, drinks, sushi toppings and seasonings, grouped.'),
    ('school', r'[Ss]chool|[Cc]lassroom|[Ss]ubjects\b',
     'Japanese school vocabulary: 黒板, 宿題, 国語, 運動会 and more', 'School words in Japanese',
     'School subjects, classroom things and school events: the vocabulary of every Japanese school story.'),
    ('clothes', r'\b[Cc]lothes\b|[Cc]lothing|[Ff]ootwear|[Ww]orn (?:with|on|at)|\b(?:[Ww]inter|[Ss]ummer) wear\b',
     'Clothes in Japanese: clothing words and the verb to wear each (着る, はく, かぶる)', 'Clothes in Japanese',
     'Japanese uses different verbs for wearing: 着る for the upper body, はく for shoes and trousers, かぶる for hats. '
     'The groups below cover clothes, footwear and what goes with each verb.'),
    ('family', r'\b[Ff]amily\b(?! names?)',
     'Family in Japanese: 父, 母, 祖父, 孫, いとこ and other family words', 'Family words in Japanese',
     'Japanese has two sets of family words: plain ones for your own family (父, 母) and polite ones for someone '
     'else\'s (お父さん, お母さん). The groups below cover both.'),
    ('opposites', r'[Oo]pposite',
     'Japanese words made of opposite kanji: 売買, 左右, 勝負, 出入り…', 'Words built from opposites',
     'Japanese often joins two opposites into one word: 売買 (buying and selling), 左右 (left and right), '
     '勝負 (a match: win or lose). Each group below is built on opposites.'),
    # Beginner vocabulary themes (added 2026-11-15): appended last, so the topics above keep their groups.
    ('seasons', r'^(?:Summer|Winter|Spring|Autumn)\b(?! homework)|^(?:Hot summer day|Cherry blossom season|Season words)|\b(?:[Ss]ummer|[Ww]inter|[Aa]utumn) (?:fun|treats|things|heat|festival|flavors|plants|scenery|warmers|comforts|events|break|vacation)\b|^Keeping warm in winter',
     'Japanese seasons: words for spring, summer, autumn and winter', 'The four seasons in Japanese',
     'Japanese marks the seasons with its own vocabulary: 花見 and 桜 in spring, 花火 and 風鈴 in summer, 紅葉 in autumn, '
     'こたつ in winter. Haiku even require a season word (季語). The groups below are seasonal words from past puzzles.'),
    ('house', r'^(?:Rooms(?: of a house)?|Parts of (?:a room|a house|an old Japanese house)|In the (?:bedroom|living room|bathroom|kitchen)|Living room|Bedroom|(?:In a )?Japanese-style room|Kitchen (?:tools|things|staples|fixtures|appliances)|At the kitchen sink|Home (?:appliances|electronics)|Housework)$',
     'House in Japanese: rooms, kitchen, furniture and housework words', 'Around the house in Japanese',
     'Rooms, furniture, kitchen tools and chores: the everyday words of a Japanese home, including the 和室 '
     '(Japanese-style room) with its 畳, 障子 and 押し入れ.'),
    ('town', r'^(?:Places (?:in town|to (?:have fun|stay|eat|shop|play|live|sleep))|Around town|In town|Getting around town|At the station|(?:At the )?[Pp]ost office|Shops(?: ending in 屋| \(〜屋\))?|At a shop|Shopping street|Cake shop|At the noodle shop|Toy shop)$',
     'Places in Japanese: shops, stations and places around town', 'Places around town in Japanese',
     'Where to eat, shop, stay and play: place words for getting around a Japanese town, including the shops named '
     'with 〜屋 (本屋, 花屋, 八百屋).'),
    ('sports-music', r'^(?:Sports(?: day| words| verbs)?|Ball sports|Team sports people|(?:In )?[Bb]aseball\b.*|(?:Percussion |Japanese |Western |Traditional )?[Ii]nstruments(?: you .*| in old kanji)?|Music(?: class| theory| genres| gear| terms)?|Making music)$',
     'Musical instruments and sports in Japanese, with the verb each takes (弾く, 吹く, する)', 'Sports and music in Japanese',
     'Ball games, team sports, baseball words and musical instruments, Western and traditional (琴, 三味線, 太鼓), '
     'with the verbs that go with them.'),
    ('jobs', r'^(?:Jobs|Job (?:hunting|interview|changes)|Losing a job|Work|Working(?: hours)?|Going to work|At the office|Office (?:machines|wear|equipment|life|work|paperwork)|On an office desk|Work hierarchy|Sales work|Workplace ranks)$',
     'Jobs in Japanese: 会社員, 上司, 残業, 就活 and other work words', 'Jobs and work in Japanese',
     'Job titles, office life, job hunting (就活) and company ranks: the vocabulary of working in Japan.'),
    ('travel', r'^(?:Vehicles(?: on the road)?|Old wheeled vehicles|Trip things|Packing for a trip|A car trip|Ski trip|Hot spring trip|Golden Week trip|On a trip|Ways to travel|Travel(?: party)?|Night travel|Old ways to travel|Train travel|Trains|On the train|Train (?:words|tickets|seats)|Kinds of trains|Car parts|Inside a car|On the bus|At the airport)$',
     'Japanese travel and transport vocabulary: trains, buses, cars and trips', 'Travel and transport in Japanese',
     'Japan travels by train: 新幹線, 急行 and 各駅停車, tickets (切符) and reserved seats (指定席). The groups below add '
     'cars, buses, airports and what to pack for a trip.'),
    ('time', r'^(?:Telling time|Times of day|Time words|Units of time|Times of year|Stretches of time|Time goes by|All the time)$',
     'Time words in Japanese: telling time, times of day and units of time', 'Time in Japanese',
     'Telling the time, parts of the day and units of time, with the reading changes that trip learners up '
     '(一分 is いっぷん, not いちふん).'),
    ('money', r'^(?:Money(?: verbs| talk| matters| words without 金)?|Raising money|Collecting money|Borrowing money|Saving money|Ways to save money|金, money|Household money|Company money|Prices|Rising prices|Price words|Pay|Paying(?: up)?|Ways to pay|Shopping(?: deals)?)$',
     'Money in Japanese: prices, paying, saving and shopping words', 'Money and shopping in Japanese',
     'Prices, paying, saving and borrowing: the money words of everyday Japanese, including the pair learners mix up, '
     '借りる (to borrow) and 貸す (to lend).'),
    ('festivals', r'^(?:Festival (?:drumming|stalls|night)|Doll Festival.*|On the Doll Festival table|Festivals(?: and fairs)?)$',
     'Japanese festivals: 祭り, 花火大会, 盆踊り and the festival year, with readings', 'Festivals in Japanese',
     'Summer 祭り with food stalls (屋台), Bon dancing and fireworks, and the festival days of the year, from ひな祭り '
     'in March to 七夕 in July.'),
    ('health', r"^(?:At the hospital|Hospital (?:visit|words from (?:English|German)|tools)|A hospital stay|Being sick|When you're sick|Feeling sick|At the doctor's)$",
     'Hospital and health vocabulary in Japanese: at the doctor, symptoms and medicine', 'At the doctor in Japanese',
     'What to say when you are sick: symptoms, the doctor and the hospital, and the many hospital words Japanese '
     'borrowed from German (カルテ, ギプス) and English.'),
    ('numbers', r'^(?:Numbers(?: inside| read in a special way)?|Big numbers|Number of people|Starts with a number.*)$',
     'Japanese numbers: readings from 1 to 100 million, and words built on them', 'Numbers in Japanese',
     'Japanese numbers are regular once you know the units (十, 百, 千, 万) and the sound changes (三百 is さんびゃく). '
     'The groups below are words that start with or hide a number reading.'),
    ('colors', r'^(?:Colors(?: in English)?|Add 色 for a color|Also the name of a color|色, a color|Starts with a color)$',
     'Colors in Japanese: 赤, 青, 黄色, 緑 and more, with readings', 'Colors in Japanese',
     'Basic colors, the colors that are also adjectives (赤い, 青い) and words built on 色. The groups below are color '
     'words from past puzzles.'),
    ('feelings', r'^(?:Angry|Getting angry|Crying|Ways to cry|Laughing|Ways to laugh|Smiling|Moods?|Worry|Worries|No worries|'
                 r'How your heart feels|How you feel(?: inside)?|What you feel inside|Your heart|Embarrassed|Wistful feelings|'
                 r'Bad feelings|Hot with feeling|Scary things|Big-hearted)$',
     'Emotions and feelings in Japanese: 嬉しい, 悲しい, 怖い, 懐かしい and more', 'Feelings and emotions in Japanese',
     'Japanese talks about feelings mostly with い-adjectives (嬉しい, 悲しい, 怖い) and a few verbs (怒る, 泣く, 笑う). '
     'The groups below are feeling words from past puzzles.'),
    ('countries', r'^(?:Countries(?: in Asia| in one kanji \(news style\))?|Asian countries|One-kanji country names|'
                  r'Kanji standing for a country|Going abroad|International|Facts about a country)$',
     'Countries in Japanese: names, one-kanji news abbreviations, 〜人 and 〜語', 'Countries in Japanese',
     'Most country names are written in katakana, but newspapers shorten them to one kanji (米 for America, 英 for '
     'Britain). The groups below are country and travel-abroad words from past puzzles.'),
    ('plants', r'^(?:Flowers|Growing flowers|Plants|Houseplants|Plant parts|Parts of a (?:plant|tree)|Trees|Kinds of trees|'
               r'Trees that turn red|Leaves|Real grass|Garden|In the garden|Gardening|Garden chores|Garden tools|Garden pond)$',
     'Flowers, trees and plants in Japanese: 花, 木, 桜, 梅, 紅葉 and more', 'Flowers, trees and plants in Japanese',
     'Flower and tree names, the parts of a plant, and what you do in a garden. The groups below are plant words from '
     'past puzzles.'),
    ('love', r'^(?:Love|Romance|Love and longing|Love life)$',
     'I love you in Japanese: 好き, 大好き, 愛してる and other love words', 'Love in Japanese: how to say I love you',
     'How Japanese says "I love you" (mostly it doesn\'t), and the words for crushes, dating and first love. The groups '
     'below are love and romance words from past puzzles.'),
    ('adjectives', r'^(?:な-adjectives(?: ending in い)?|Look like な-adjectives, but aren\'t|How it tastes|Taste words|Basic tastes|'
                   r'Textures|Describing a book)$',
     'Japanese adjectives: い-adjectives and な-adjectives with examples', 'Japanese adjectives',
     'Japanese has two kinds of adjectives, and they change form differently. The groups below are adjectives from '
     'past puzzles: tastes, textures, the な-adjectives that end in い and the ones that only look like な-adjectives.'),
    ('verbs', r'^(?:True ichidan \(る-verbs\)|Look ichidan, but godan|Ends in る, but a godan verb|Cooking verbs|Cleaning verbs|'
              r'Kitchen verbs|Exercise verbs|Bath-time verbs|Verbs made from (?:English|foreign words)|'
              r'Ways to say ["\'](?:give|receive|eat|say|know|go)["\'](?: or ["\']come["\'])?)$',
     'Japanese verbs: ichidan, godan and irregular verbs with examples', 'Japanese verbs',
     'Japanese verbs come in three groups, and the group decides every form. The groups below are verbs from past '
     'puzzles: verbs for the kitchen, cleaning and exercise, the る-verbs that are really godan, and the polite and '
     'plain ways to say "eat", "say" and "give".'),
    ('days-months', r'^(?:Days of the week|Add 曜日 for a weekday|Add 曜日 to make a day|Weekday kanji|Months|Old month names|'
                    r'月, the month|Parts of a month|Calendar words|On the calendar|Calendar years|Days off|'
                    r'Days of the six-day calendar \(六曜\))$',
     'Days of the week and months in Japanese: 月曜日, 一月, ついたち and more', 'Days of the week, months and dates in Japanese',
     'The weekdays are named after the sun, moon and five elements, the months are just numbers, and the days of the '
     'month have their own readings up to the tenth. The groups below are calendar words from past puzzles.'),
    ('greetings', r'^(?:Greetings|Saying thanks|Apologizing|Polite phrases|Polite requests to the listener|'
                  r'Polite ways to say no)$',
     'Japanese greetings and basic phrases: when to say おはよう, ただいま, お疲れさま', 'Greetings and set phrases in Japanese',
     'Japanese has a set phrase for most everyday moments: leaving home, coming back, starting and finishing a meal. '
     'The groups below are greeting, thanks and apology phrases from past puzzles.'),
]


def topic_of(name):
    for slug, pat, *_ in TOPICS:
        if re.search(pat, name):
            return slug
    return None


def collect_topics(days, through):
    """{slug: [(date, tier, category, readings)]}, newest first, one entry per distinct word set."""
    cutoff = (dt.date.fromisoformat(through) - dt.timedelta(days=TOPIC_LAG_DAYS - 1)).isoformat()
    found = {slug: {} for slug, *_ in TOPICS}
    for date in sorted(days, reverse=True):
        if date >= cutoff:
            continue
        for tier in TIERS:
            if tier not in days[date]:
                continue
            puzzle, readings = days[date][tier]
            if puzzle.get('replayOf'):
                continue
            for c in puzzle['categories']:
                slug = topic_of(c['name'])
                if slug:
                    found[slug].setdefault(frozenset(c['words']), (date, tier, c, readings))
    return {slug: list(groups.values()) for slug, groups in found.items()}


def group_table(c, readings):
    rows = ['<table class="st-table"><thead><tr><th>Word</th><th>Reading</th><th>Meaning</th></tr></thead><tbody>']
    glosses = c.get('glosses') or [''] * len(c['words'])
    for w, g in zip(c['words'], glosses):
        r = kana(w, readings.get(w))
        rm = romaji(r) if r else ''
        tail = f'<small class="rmj" lang="ja-Latn">{e(rm)}</small>' if rm else ''
        rows.append(f'<tr><td lang="ja">{e(w)}</td><td lang="ja">{e(r if r != w else "")}{tail}</td><td>{e(g or "")}</td></tr>')
    rows.append('</tbody></table>')
    return '\n'.join(rows)


# Hand-written reference sections shown above a topic's puzzle groups (searchers want the basics first).
COUNTER_ROWS = [
    ('人', 'にん', 'people', '三人（さんにん）; but 一人（ひとり）, 二人（ふたり）'),
    ('本', 'ほん', 'long, thin things: pens, bottles, umbrellas, trains', '一本（いっぽん）, 三本（さんぼん）'),
    ('枚', 'まい', 'flat, thin things: paper, shirts, plates, tickets', '二枚（にまい）'),
    ('冊', 'さつ', 'books, notebooks, magazines', '一冊（いっさつ）'),
    ('台', 'だい', 'machines and vehicles: cars, bikes, TVs', '二台（にだい）'),
    ('個', 'こ', 'small, compact things: apples, eggs, erasers', '一個（いっこ）'),
    ('匹', 'ひき', 'small animals: cats, dogs, fish, insects', '一匹（いっぴき）, 三匹（さんびき）'),
    ('頭', 'とう', 'large animals: cows, horses, elephants', '一頭（いっとう）'),
    ('羽', 'わ', 'birds (and, traditionally, rabbits)', '一羽（いちわ）, 三羽（さんば）'),
    ('杯', 'はい', 'cupfuls and bowlfuls; also squid and crabs', '一杯（いっぱい）, 三杯（さんばい）'),
    ('足', 'そく', 'pairs of shoes and socks', '一足（いっそく）, 三足（さんぞく）'),
    ('軒', 'けん', 'houses and shops', '一軒（いっけん）, 三軒（さんげん）'),
    ('階', 'かい', 'floors of a building', '三階（さんがい）'),
    ('回', 'かい', 'times, occurrences', '二回（にかい）'),
    ('つ', 'つ', 'general things, one to nine', '一つ（ひとつ）, 二つ（ふたつ）, 三つ（みっつ）'),
]


def counters_reference():
    rows = ['<h2>Common Japanese counters</h2>',
            '<p>The counter goes after the number, and the two often change sound together: 一本 is いっぽん, '
            '三本 is さんぼん. When you don\'t know the counter, the native つ series works for most things up to nine.</p>',
            '<table class="st-table"><thead><tr><th>Counter</th><th>Reading</th><th>Used for</th><th>Examples</th></tr></thead><tbody>']
    for c, r, use, ex in COUNTER_ROWS:
        rows.append(f'<tr><td lang="ja">{e(c)}</td>{reading_td(r)}<td>{e(use)}</td><td lang="ja">{e(ex)}</td></tr>')
    rows += ['</tbody></table>', '<h2>Counters in DangoChains puzzles</h2>']
    return '\n'.join(rows)


KEIGO_ROWS = [
    ('する', 'なさる', 'いたす'),
    ('行く', 'いらっしゃる', '参る（まいる）、伺う（うかがう: to visit）'),
    ('来る', 'いらっしゃる、お見えになる、お越しになる', '参る（まいる）'),
    ('いる', 'いらっしゃる', 'おる'),
    ('言う', 'おっしゃる', '申す（もうす）、申し上げる'),
    ('見る', 'ご覧になる（ごらんになる）', '拝見する（はいけんする）'),
    ('食べる・飲む', '召し上がる（めしあがる）', 'いただく'),
    ('知っている', 'ご存じだ（ごぞんじだ）', '存じている（ぞんじている）'),
    ('会う', 'お会いになる', 'お目にかかる（おめにかかる）'),
    ('聞く', 'お聞きになる', '伺う（うかがう）、拝聴する（はいちょうする）'),
    ('あげる', '—', '差し上げる（さしあげる）'),
    ('もらう', '—', 'いただく'),
    ('くれる', 'くださる', '—'),
    ('寝る', 'お休みになる（おやすみになる）', '—'),
]


def keigo_reference():
    rows = ['<h2>Common keigo verbs</h2>',
            '<p>Honorific verbs (尊敬語) raise the person doing the action, usually a customer, a boss or a guest. '
            'Humble verbs (謙譲語) lower yourself or your side. Verbs without a special form use the patterns '
            'お〜になる (honorific) and お〜する (humble): お待ちになる, お待ちする.</p>',
            '<table class="st-table"><thead><tr><th>Plain</th><th>Honorific (尊敬語)</th><th>Humble (謙譲語)</th></tr></thead><tbody>']
    for plain, hon, hum in KEIGO_ROWS:
        rows.append(f'<tr><td lang="ja">{e(plain)}</td><td lang="ja">{e(hon)}</td><td lang="ja">{e(hum)}</td></tr>')
    rows += ['</tbody></table>', '<h2>Keigo in DangoChains puzzles</h2>']
    return '\n'.join(rows)


ONOMATOPOEIA_ROWS = [
    ('ワンワン', 'a dog barking'), ('ニャー', 'a cat meowing'), ('モー', 'a cow mooing'),
    ('コケコッコー', 'a rooster crowing'), ('ケロケロ', 'a frog croaking'), ('ブーブー', 'a pig oinking; grumbling'),
    ('ザーザー', 'heavy rain pouring'), ('シトシト', 'light, steady rain'), ('ゴロゴロ', 'thunder rumbling; lazing around'),
    ('キラキラ', 'sparkling, glittering'), ('ドキドキ', 'a pounding heart: nerves or excitement'),
    ('ワクワク', 'excited anticipation'), ('ニコニコ', 'smiling'), ('イライラ', 'irritated'),
    ('フワフワ', 'soft and fluffy'), ('ペラペラ', 'speaking a language fluently'),
]


def onomatopoeia_reference():
    rows = ['<h2>Common Japanese onomatopoeia</h2>',
            '<p>Japanese has two kinds: 擬音語 imitate real sounds (a dog\'s ワンワン, rain\'s ザーザー), and 擬態語 '
            'describe states and feelings that make no sound (キラキラ for sparkle, ドキドキ for a racing heart). '
            'Many are doubled, and most work as adverbs: 雨がザーザー降る.</p>',
            '<table class="st-table"><thead><tr><th>Word</th><th>Meaning</th></tr></thead><tbody>']
    for w, m in ONOMATOPOEIA_ROWS:
        rows.append(f'<tr><td lang="ja">{e(w)}</td><td>{e(m)}</td></tr>')
    rows += ['</tbody></table>', '<h2>Onomatopoeia in DangoChains puzzles</h2>']
    return '\n'.join(rows)


FAMILY_ROWS = [
    ('father', '父（ちち）', 'お父さん（おとうさん）'),
    ('mother', '母（はは）', 'お母さん（おかあさん）'),
    ('parents', '両親（りょうしん）', 'ご両親（ごりょうしん）'),
    ('older brother', '兄（あに）', 'お兄さん（おにいさん）'),
    ('older sister', '姉（あね）', 'お姉さん（おねえさん）'),
    ('younger brother', '弟（おとうと）', '弟さん（おとうとさん）'),
    ('younger sister', '妹（いもうと）', '妹さん（いもうとさん）'),
    ('brothers and sisters', '兄弟（きょうだい）', 'ご兄弟（ごきょうだい）'),
    ('grandfather', '祖父（そふ）', 'おじいさん'),
    ('grandmother', '祖母（そぼ）', 'おばあさん'),
    ('uncle', 'おじ（伯父・叔父）', 'おじさん'),
    ('aunt', 'おば（伯母・叔母）', 'おばさん'),
    ('husband', '夫（おっと）', 'ご主人（ごしゅじん）'),
    ('wife', '妻（つま）', '奥さん（おくさん）'),
    ('son', '息子（むすこ）', '息子さん（むすこさん）'),
    ('daughter', '娘（むすめ）', '娘さん（むすめさん）、お嬢さん（おじょうさん）'),
    ('child, children', '子供（こども）', 'お子さん（おこさん）'),
    ('grandchild', '孫（まご）', 'お孫さん（おまごさん）'),
    ('family', '家族（かぞく）', 'ご家族（ごかぞく）'),
]


def family_reference():
    rows = ['<h2>Japanese family words: your family and someone else\'s</h2>',
            '<p>Talking about your own family to others, use the plain words (母は元気です). For someone else\'s '
            'family, use the polite ones (お母さんはお元気ですか). At home, people call older relatives by the '
            'polite form too (お父さん, お姉ちゃん), and younger siblings by name. 伯父 and 伯母 are a parent\'s older '
            'brother and sister; 叔父 and 叔母 the younger ones; all are read おじ and おば.</p>',
            '<table class="st-table"><thead><tr><th>English</th><th>Your own family</th>'
            '<th>Someone else\'s family</th></tr></thead><tbody>']
    for en, own, other in FAMILY_ROWS:
        rows.append(f'<tr><td>{e(en)}</td>{family_td(own)}{family_td(other)}</tr>')
    rows += ['</tbody></table>', '<h2>Family words in DangoChains puzzles</h2>']
    return '\n'.join(rows)


BODY_ROWS = [
    ('頭', 'あたま', 'head'), ('髪', 'かみ', 'hair (on the head)'), ('顔', 'かお', 'face'),
    ('額・おでこ', 'ひたい・おでこ', 'forehead'), ('眉', 'まゆ', 'eyebrow'), ('目', 'め', 'eye'),
    ('耳', 'みみ', 'ear'), ('鼻', 'はな', 'nose'), ('頬', 'ほお・ほほ', 'cheek'), ('口', 'くち', 'mouth'),
    ('唇', 'くちびる', 'lip'), ('歯', 'は', 'tooth'), ('舌', 'した', 'tongue'), ('あご', 'あご', 'chin, jaw'),
    ('首', 'くび', 'neck'), ('喉', 'のど', 'throat'), ('肩', 'かた', 'shoulder'), ('胸', 'むね', 'chest'),
    ('背中', 'せなか', 'back'), ('お腹', 'おなか', 'stomach, belly'), ('腰', 'こし', 'lower back, hips'),
    ('お尻', 'おしり', 'bottom'), ('腕', 'うで', 'arm'), ('肘', 'ひじ', 'elbow'), ('手', 'て', 'hand'),
    ('指', 'ゆび', 'finger, toe'), ('爪', 'つめ', 'nail'), ('足', 'あし', 'leg, foot (脚 for the leg only)'),
    ('膝', 'ひざ', 'knee'), ('かかと', 'かかと', 'heel'),
]


def body_parts_reference():
    rows = ['<h2>Japanese body parts, head to toe</h2>',
            '<p>To say something hurts, put the body part before が痛い: 頭が痛い (I have a headache), 歯が痛い '
            '(I have a toothache). 足 covers both the leg and the foot; 脚 is used in writing for the leg alone, '
            'and 指 is a finger or a toe (足の指).</p>',
            '<table class="st-table"><thead><tr><th>Word</th><th>Reading</th><th>Meaning</th></tr></thead><tbody>']
    for w, r, m in BODY_ROWS:
        rows.append(f'<tr><td lang="ja">{e(w)}</td>{reading_td(r)}<td>{e(m)}</td></tr>')
    rows += ['</tbody></table>', '<h2>Body words in DangoChains puzzles</h2>']
    return '\n'.join(rows)


WEAR_ROWS = [
    ('着る', 'きる', 'the upper body or the whole body', 'シャツ、セーター、コート、着物を着る'),
    ('はく（履く・穿く）', 'はく', 'the lower body and the feet', 'ズボン、スカート、靴、靴下をはく'),
    ('かぶる（被る）', 'かぶる', 'the head', '帽子、ヘルメットをかぶる'),
    ('かける', 'かける', 'glasses', '眼鏡（めがね）をかける'),
    ('つける', 'つける', 'accessories you attach', 'ネックレス、イヤリング、マスクをつける'),
    ('する', 'する', 'accessories, casually', 'ネクタイ、マフラー、腕時計、指輪をする'),
    ('はめる', 'はめる', 'things that fit onto fingers and hands', '手袋（てぶくろ）、指輪をはめる'),
    ('締める', 'しめる', 'things you tie or fasten', 'ネクタイ、ベルト、帯（おび）を締める'),
]


def clothes_reference():
    rows = ['<h2>Which verb to wear it with</h2>',
            '<p>English wears everything; Japanese picks the verb by where the item goes. Taking things off is '
            'simpler: clothes and shoes are 脱ぐ（ぬぐ）, and hats, glasses and accessories are 取る or '
            '外す（はずす）.</p>',
            '<table class="st-table"><thead><tr><th>Verb</th><th>Reading</th><th>For</th><th>Examples</th></tr></thead><tbody>']
    for v, r, use, ex in WEAR_ROWS:
        rows.append(f'<tr><td lang="ja">{e(v)}</td>{reading_td(r)}<td>{e(use)}</td><td lang="ja">{e(ex)}</td></tr>')
    rows += ['</tbody></table>', '<h2>Clothes in DangoChains puzzles</h2>']
    return '\n'.join(rows)


WASEI_ROWS = [
    ('サラリーマン', 'salaryman', 'an office worker on a salary'),
    ('ノートパソコン', 'note + personal computer', 'a laptop'),
    ('コンセント', 'concentric (plug)', 'a power outlet'),
    ('ガソリンスタンド', 'gasoline stand', 'a gas station'),
    ('マンション', 'mansion', 'a condo or apartment building'),
    ('ペーパードライバー', 'paper driver', 'someone with a license who almost never drives'),
    ('ホッチキス', 'Hotchkiss (a brand)', 'a stapler'),
    ('シャープペンシル', 'sharp pencil', 'a mechanical pencil'),
    ('ベビーカー', 'baby car', 'a stroller'),
    ('フライドポテト', 'fried potato', 'French fries'),
    ('ワンピース', 'one piece', 'a dress'),
    ('ハンドル', 'handle', 'a steering wheel, handlebars'),
    ('フロントガラス', 'front glass', 'a windshield'),
    ('クレーム', 'claim', 'a complaint'),
    ('オーダーメイド', 'order made', 'custom-made'),
    ('マイペース', 'my pace', 'doing things at your own pace'),
    ('スキンシップ', 'skinship', 'affectionate touch'),
    ('バイキング', 'Viking', 'an all-you-can-eat buffet'),
    ('テンション', 'tension', 'energy, mood (テンションが高い: hyped)'),
    ('ゴールデンウィーク', 'golden week', 'the run of holidays from late April to early May'),
]


def wasei_reference():
    rows = ['<h2>Common wasei-eigo and what they mean</h2>',
            '<p>Wasei-eigo (和製英語) are words built in Japan from English parts. They are everyday Japanese, '
            'but an English speaker would guess wrong: a マンション is a condo, not a mansion.</p>',
            '<table class="st-table"><thead><tr><th>Word</th><th>Built from</th><th>Means</th></tr></thead><tbody>']
    for w, src, m in WASEI_ROWS:
        rows.append(f'<tr><td lang="ja">{e(w)}</td><td>{e(src)}</td><td>{e(m)}</td></tr>')
    rows += ['</tbody></table>', '<h2>Wasei-eigo in DangoChains puzzles</h2>']
    return '\n'.join(rows)


YOJI_ROWS = [
    ('一石二鳥', 'いっせきにちょう', 'two birds with one stone'),
    ('一期一会', 'いちごいちえ', 'a once-in-a-lifetime meeting; treasure each encounter'),
    ('十人十色', 'じゅうにんといろ', 'to each their own (ten people, ten colors)'),
    ('一生懸命', 'いっしょうけんめい', 'with all your might'),
    ('自業自得', 'じごうじとく', 'you reap what you sow'),
    ('以心伝心', 'いしんでんしん', 'understanding without words'),
    ('半信半疑', 'はんしんはんぎ', 'half believing, half doubting'),
    ('異口同音', 'いくどうおん', 'with one voice, unanimously'),
    ('四苦八苦', 'しくはっく', 'struggling hard'),
    ('一進一退', 'いっしんいったい', 'one step forward, one step back'),
    ('弱肉強食', 'じゃくにくきょうしょく', 'the strong eat the weak'),
    ('起承転結', 'きしょうてんけつ', 'the four-part story: setup, development, twist, conclusion'),
    ('試行錯誤', 'しこうさくご', 'trial and error'),
    ('臨機応変', 'りんきおうへん', 'adapting to the situation'),
    ('単刀直入', 'たんとうちょくにゅう', 'getting straight to the point'),
    ('温故知新', 'おんこちしん', 'learning the new by studying the old'),
    ('自画自賛', 'じがじさん', 'praising your own work'),
    ('日進月歩', 'にっしんげっぽ', 'steady, rapid progress'),
]

PROVERB_ROWS = [
    ('花より団子', 'はなよりだんご', 'dumplings over flowers: substance over looks'),
    ('猿も木から落ちる', 'さるもきからおちる', 'even monkeys fall from trees: anyone can slip up'),
    ('猫に小判', 'ねこにこばん', 'gold coins to a cat: wasted on someone who can\'t value it'),
    ('七転び八起き', 'ななころびやおき', 'fall seven times, get up eight'),
    ('石の上にも三年', 'いしのうえにもさんねん', 'three years on a cold stone: patience pays off'),
    ('急がば回れ', 'いそがばまわれ', 'if you\'re in a hurry, take the long way: haste makes waste'),
]


def idioms_reference():
    rows = ['<h2>Common four-character idioms (四字熟語)</h2>',
            '<p>四字熟語 pack a whole idea into four kanji, and many come from Chinese classics or Buddhism. '
            'These are the ones you will meet most in conversation, school and the news.</p>',
            '<table class="st-table"><thead><tr><th>Idiom</th><th>Reading</th><th>Meaning</th></tr></thead><tbody>']
    for w, r, m in YOJI_ROWS:
        rows.append(f'<tr><td lang="ja">{e(w)}</td>{reading_td(r)}<td>{e(m)}</td></tr>')
    rows += ['</tbody></table>', '<h2>Well-known proverbs (ことわざ)</h2>',
             '<table class="st-table"><thead><tr><th>Proverb</th><th>Reading</th><th>Meaning</th></tr></thead><tbody>']
    for w, r, m in PROVERB_ROWS:
        rows.append(f'<tr><td lang="ja">{e(w)}</td>{reading_td(r)}<td>{e(m)}</td></tr>')
    rows += ['</tbody></table>', '<h2>Idioms in DangoChains puzzles</h2>']
    return '\n'.join(rows)


WEATHER_ROWS = [
    ('天気', 'てんき', 'weather'), ('天気予報', 'てんきよほう', 'weather forecast'), ('晴れ', 'はれ', 'sunny, clear'),
    ('曇り', 'くもり', 'cloudy'), ('雨', 'あめ', 'rain'), ('雪', 'ゆき', 'snow'), ('風', 'かぜ', 'wind'),
    ('雷', 'かみなり', 'thunder, lightning'), ('嵐', 'あらし', 'storm'), ('台風', 'たいふう', 'typhoon'),
    ('梅雨', 'つゆ', 'the early-summer rainy season'), ('夕立', 'ゆうだち', 'a sudden summer evening shower'),
    ('霧', 'きり', 'fog'), ('虹', 'にじ', 'rainbow'), ('気温', 'きおん', 'air temperature'), ('湿度', 'しつど', 'humidity'),
    ('暑い', 'あつい', 'hot (weather)'), ('蒸し暑い', 'むしあつい', 'hot and humid'), ('暖かい', 'あたたかい', 'warm'),
    ('涼しい', 'すずしい', 'cool, pleasant'), ('寒い', 'さむい', 'cold (weather)'),
]


def weather_reference():
    rows = ['<h2>Japanese weather words</h2>',
            '<p>Rain and snow fall (雨が降る, 雪が降る), wind blows (風が吹く), and the sky clears or clouds over '
            '(晴れる, 曇る). Cold weather is 寒い; something cold to the touch is 冷たい.</p>',
            '<table class="st-table"><thead><tr><th>Word</th><th>Reading</th><th>Meaning</th></tr></thead><tbody>']
    for w, r, m in WEATHER_ROWS:
        rows.append(f'<tr><td lang="ja">{e(w)}</td>{reading_td(r)}<td>{e(m)}</td></tr>')
    rows += ['</tbody></table>', '<h2>Weather words in DangoChains puzzles</h2>']
    return '\n'.join(rows)


SCHOOL_ROWS = [
    ('国語', 'こくご', 'Japanese (language arts)'), ('数学', 'すうがく', 'math (算数 さんすう in elementary school)'),
    ('理科', 'りか', 'science'), ('社会', 'しゃかい', 'social studies'), ('英語', 'えいご', 'English'),
    ('体育', 'たいいく', 'PE'), ('音楽', 'おんがく', 'music'), ('美術', 'びじゅつ', 'art (図工 ずこう in elementary school)'),
    ('家庭科', 'かていか', 'home economics'), ('歴史', 'れきし', 'history'), ('地理', 'ちり', 'geography'),
    ('物理', 'ぶつり', 'physics'), ('化学', 'かがく', 'chemistry'), ('生物', 'せいぶつ', 'biology'),
    ('教室', 'きょうしつ', 'classroom'), ('黒板', 'こくばん', 'blackboard'), ('宿題', 'しゅくだい', 'homework'),
    ('試験', 'しけん', 'exam'), ('給食', 'きゅうしょく', 'school lunch'), ('部活', 'ぶかつ', 'after-school club'),
    ('運動会', 'うんどうかい', 'sports day'),
]


def school_reference():
    rows = ['<h2>School subjects and classroom words</h2>',
            '<p>Subjects are named differently by school level: elementary schools teach 算数 and 図工, which become '
            '数学 and 美術 from junior high. 化学 (chemistry) and 科学 (science in general) are both read かがく, so '
            'people sometimes say ばけがく for chemistry.</p>',
            '<table class="st-table"><thead><tr><th>Word</th><th>Reading</th><th>Meaning</th></tr></thead><tbody>']
    for w, r, m in SCHOOL_ROWS:
        rows.append(f'<tr><td lang="ja">{e(w)}</td>{reading_td(r)}<td>{e(m)}</td></tr>')
    rows += ['</tbody></table>', '<h2>School words in DangoChains puzzles</h2>']
    return '\n'.join(rows)


OPPOSITE_ROWS = [
    ('売買', 'ばいばい', '売る + 買う', 'buying and selling'), ('左右', 'さゆう', '左 + 右', 'left and right'),
    ('上下', 'じょうげ', '上 + 下', 'up and down, top and bottom'),
    ('前後', 'ぜんご', '前 + 後', 'front and back; before and after; about (三時前後)'),
    ('大小', 'だいしょう', '大 + 小', 'size, large and small'), ('高低', 'こうてい', '高 + 低', 'height, high and low'),
    ('強弱', 'きょうじゃく', '強 + 弱', 'strength, intensity'), ('長短', 'ちょうたん', '長 + 短', 'length; strengths and weaknesses'),
    ('明暗', 'めいあん', '明 + 暗', 'light and shade, contrast'), ('寒暖', 'かんだん', '寒 + 暖', 'temperature, cold and warmth'),
    ('損得', 'そんとく', '損 + 得', 'loss and gain'), ('勝負', 'しょうぶ', '勝 + 負', 'a match, a contest'),
    ('出入り', 'でいり', '出る + 入る', 'coming and going'), ('生死', 'せいし', '生 + 死', 'life and death'),
    ('男女', 'だんじょ', '男 + 女', 'men and women'), ('開閉', 'かいへい', '開 + 閉', 'opening and closing'),
    ('往復', 'おうふく', '往 + 復', 'a round trip'), ('増減', 'ぞうげん', '増 + 減', 'increase and decrease'),
    ('遠近', 'えんきん', '遠 + 近', 'distance, near and far'), ('善悪', 'ぜんあく', '善 + 悪', 'good and evil'),
]


def opposites_reference():
    rows = ['<h2>Common words built from two opposites</h2>',
            '<p>Put two opposite kanji together and you often get the whole scale between them: 大小 is size, '
            '寒暖 is temperature, 勝負 is the match itself. Most of these use the on\'yomi (Chinese) readings.</p>',
            '<table class="st-table"><thead><tr><th>Word</th><th>Reading</th><th>Parts</th><th>Meaning</th></tr></thead><tbody>']
    for w, r, parts, m in OPPOSITE_ROWS:
        rows.append(f'<tr><td lang="ja">{e(w)}</td>{reading_td(r)}<td lang="ja">{e(parts)}</td><td>{e(m)}</td></tr>')
    rows += ['</tbody></table>', '<h2>Opposites in DangoChains puzzles</h2>']
    return '\n'.join(rows)


LOANWORD_ROWS = [
    ('パン', 'Portuguese', 'pão', 'bread'), ('タバコ', 'Portuguese', 'tabaco', 'cigarette, tobacco'),
    ('ボタン', 'Portuguese', 'botão', 'button'), ('カステラ', 'Portuguese', 'pão de Castela', 'castella sponge cake'),
    ('アルバイト', 'German', 'Arbeit', 'part-time job'), ('カルテ', 'German', 'Karte', 'medical chart'),
    ('エネルギー', 'German', 'Energie', 'energy'), ('リュックサック', 'German', 'Rucksack', 'backpack'),
    ('ゲレンデ', 'German', 'Gelände', 'ski slope'), ('ビール', 'Dutch', 'bier', 'beer'),
    ('コーヒー', 'Dutch', 'koffie', 'coffee'), ('ガラス', 'Dutch', 'glas', 'glass (the material)'),
    ('ランドセル', 'Dutch', 'ransel', 'school backpack'), ('アンケート', 'French', 'enquête', 'survey, questionnaire'),
    ('クレヨン', 'French', 'crayon', 'crayon'), ('シュークリーム', 'French', 'chou à la crème', 'cream puff'),
    ('イクラ', 'Russian', 'ikra', 'salmon roe'), ('ノルマ', 'Russian', 'norma', 'quota'),
]


def loanwords_reference():
    rows = ['<h2>Katakana words from other languages</h2>',
            '<p>Portuguese traders and missionaries arrived in the 1540s, the Dutch were the only Europeans allowed '
            'to trade during the Edo period, and Meiji Japan learned medicine and science from Germany. Each left '
            'words behind.</p>',
            '<table class="st-table"><thead><tr><th>Word</th><th>From</th><th>Original</th><th>Meaning</th></tr></thead><tbody>']
    for w, lang, orig, m in LOANWORD_ROWS:
        rows.append(f'<tr><td lang="ja">{e(w)}</td><td>{e(lang)}</td><td>{e(orig)}</td><td>{e(m)}</td></tr>')
    rows += ['</tbody></table>', '<h2>Loanwords in DangoChains puzzles</h2>']
    return '\n'.join(rows)


FROM_JAPANESE_ROWS = [
    ('tsunami', '津波', 'つなみ', 'harbor wave'), ('karaoke', '空オケ', 'からオケ', 'empty orchestra'),
    ('emoji', '絵文字', 'えもじ', 'picture character (not from "emotion")'), ('tycoon', '大君', 'たいくん', 'great lord'),
    ('honcho', '班長', 'はんちょう', 'squad leader'), ('futon', '布団', 'ふとん', 'bedding'),
    ('umami', '旨味', 'うまみ', 'savory taste'), ('sudoku', '数独', 'すうどく', 'single digits'),
    ('kaizen', '改善', 'かいぜん', 'improvement'), ('bonsai', '盆栽', 'ぼんさい', 'tray planting'),
    ('origami', '折り紙', 'おりがみ', 'folded paper'), ('kawaii', '可愛い', 'かわいい', 'cute'),
    ('senpai', '先輩', 'せんぱい', 'senior (at school or work)'), ('tofu', '豆腐', 'とうふ', 'bean curd'),
]


def english_from_japanese_reference():
    rows = ['<h2>English words that came from Japanese</h2>',
            '<p>Some arrived with food and crafts, some with business and games, and two (tycoon and honcho) with '
            'American diplomats and soldiers.</p>',
            '<table class="st-table"><thead><tr><th>English</th><th>Japanese</th><th>Reading</th><th>Literally</th></tr></thead><tbody>']
    for en, w, r, lit in FROM_JAPANESE_ROWS:
        rows.append(f'<tr><td>{e(en)}</td><td lang="ja">{e(w)}</td>{reading_td(r)}<td>{e(lit)}</td></tr>')
    rows += ['</tbody></table>', '<h2>In DangoChains puzzles</h2>']
    return '\n'.join(rows)


ABBREV_ROWS = [
    ('スマホ', 'スマートフォン', 'smartphone'), ('パソコン', 'パーソナルコンピューター', 'PC'),
    ('コンビニ', 'コンビニエンスストア', 'convenience store'), ('エアコン', 'エアコンディショナー', 'air conditioner'),
    ('リモコン', 'リモートコントロール', 'remote control'), ('デパート', 'デパートメントストア', 'department store'),
    ('アニメ', 'アニメーション', 'animation'), ('バイト', 'アルバイト', 'part-time job'),
    ('コスパ', 'コストパフォーマンス', 'value for money'), ('就活', '就職活動', 'job hunting'),
    ('部活', '部活動', 'school club activities'), ('終電', '終電車', 'the last train'),
    ('学割', '学生割引', 'student discount'), ('国連', '国際連合', 'the United Nations'),
    ('東大', '東京大学', 'the University of Tokyo'), ('あけおめ', 'あけましておめでとう', 'Happy New Year (casual)'),
]


def abbreviations_reference():
    rows = ['<h2>Common Japanese abbreviations</h2>',
            '<p>Katakana words usually keep the start of each part (スマートフォン → スマホ, パーソナルコンピューター → '
            'パソコン); kanji compounds often keep one kanji from each word (就職活動 → 就活).</p>',
            '<table class="st-table"><thead><tr><th>Short</th><th>Full form</th><th>Meaning</th></tr></thead><tbody>']
    for s_, full, m in ABBREV_ROWS:
        rows.append(f'<tr><td lang="ja">{e(s_)}</td><td lang="ja">{e(full)}</td><td>{e(m)}</td></tr>')
    rows += ['</tbody></table>', '<h2>Abbreviations in DangoChains puzzles</h2>']
    return '\n'.join(rows)


ANIMAL_ROWS = [
    ('犬', 'いぬ', 'dog'), ('猫', 'ねこ', 'cat'), ('鳥', 'とり', 'bird'), ('魚', 'さかな', 'fish'),
    ('馬', 'うま', 'horse'), ('牛', 'うし', 'cow'), ('豚', 'ぶた', 'pig'), ('羊', 'ひつじ', 'sheep'),
    ('鶏', 'にわとり', 'chicken'), ('兎', 'うさぎ', 'rabbit'), ('鼠', 'ねずみ', 'mouse, rat'), ('猿', 'さる', 'monkey'),
    ('熊', 'くま', 'bear'), ('狐', 'きつね', 'fox'), ('狸', 'たぬき', 'tanuki (raccoon dog)'), ('虎', 'とら', 'tiger'),
    ('象', 'ぞう', 'elephant'), ('亀', 'かめ', 'turtle'), ('蛇', 'へび', 'snake'), ('蛙', 'かえる', 'frog'),
]


INSECT_ROWS = [
    ('虫', 'むし', 'bug, insect'), ('蝶', 'ちょう', 'butterfly'), ('蜂', 'はち', 'bee, wasp'), ('蝉', 'せみ', 'cicada (the sound of summer)'),
    ('蜻蛉', 'とんぼ', 'dragonfly (usually とんぼ)'), ('蟻', 'あり', 'ant'), ('蚊', 'か', 'mosquito'), ('蠅', 'はえ', 'fly'),
    ('蜘蛛', 'くも', 'spider (not an insect, but a 虫 in everyday Japanese)'), ('てんとう虫', 'てんとうむし', 'ladybug'),
    ('カブトムシ', 'カブトムシ', 'rhinoceros beetle (a summer pet for kids)'), ('鈴虫', 'すずむし', 'bell cricket'),
    ('蛍', 'ほたる', 'firefly'), ('毛虫', 'けむし', 'hairy caterpillar'),
]


def animals_reference():
    rows = ['<h2>Common animals in Japanese</h2>',
            '<p>Most animal names have a kanji, but everyday writing often uses hiragana (うさぎ, ねずみ) or katakana, '
            'and biology writes every species in katakana (イヌ, ネコ). Count small animals with 匹 and large ones '
            'with 頭.</p>',
            '<table class="st-table"><thead><tr><th>Kanji</th><th>Reading</th><th>Meaning</th></tr></thead><tbody>']
    for w, r, m in ANIMAL_ROWS:
        rows.append(f'<tr><td lang="ja">{e(w)}</td>{reading_td(r)}<td>{e(m)}</td></tr>')
    rows += ['</tbody></table>',
             _ja_table('Insects in Japanese',
                       'Bugs in general are 虫 (むし), and many insect names end in 虫: てんとう虫 (ladybug), 鈴虫 (bell '
                       'cricket). Like animals, insects are often written in kana. Count them with 匹.',
                       ['Insect', 'Reading', 'Meaning'], INSECT_ROWS),
             '<h2>Animals in DangoChains puzzles</h2>']
    return '\n'.join(rows)


JUKUJIKUN_ROWS = [
    ('今日', 'きょう', 'today'), ('明日', 'あした', 'tomorrow'), ('昨日', 'きのう', 'yesterday'),
    ('今朝', 'けさ', 'this morning'), ('今年', 'ことし', 'this year'), ('一日', 'ついたち', 'the first of the month'),
    ('一人', 'ひとり', 'one person, alone'), ('二人', 'ふたり', 'two people'), ('二十歳', 'はたち', '20 years old'),
    ('大人', 'おとな', 'adult'), ('果物', 'くだもの', 'fruit'), ('眼鏡', 'めがね', 'glasses'),
    ('時計', 'とけい', 'clock, watch'), ('部屋', 'へや', 'room'), ('景色', 'けしき', 'scenery'),
    ('上手', 'じょうず', 'good at'), ('下手', 'へた', 'bad at'), ('土産', 'みやげ', 'souvenir (お土産)'),
    ('田舎', 'いなか', 'the countryside'), ('七夕', 'たなばた', 'the Star Festival (July 7)'),
    ('梅雨', 'つゆ', 'the rainy season'), ('紅葉', 'もみじ', 'autumn leaves, maple (also こうよう)'),
    ('雪崩', 'なだれ', 'avalanche'), ('博士', 'はかせ', 'doctor, expert (also はくし)'),
]


def special_readings_reference():
    rows = ['<h2>Common words with special readings (熟字訓)</h2>',
            '<p>In these words the reading belongs to the whole word, not to each kanji: no reading of 今 plus a '
            'reading of 日 gives きょう. The official kanji list has an appendix (付表) of about a hundred such '
            'words; these are the ones learners meet first.</p>',
            '<table class="st-table"><thead><tr><th>Word</th><th>Reading</th><th>Meaning</th></tr></thead><tbody>']
    for w, r, m in JUKUJIKUN_ROWS:
        rows.append(f'<tr><td lang="ja">{e(w)}</td>{reading_td(r)}<td>{e(m)}</td></tr>')
    rows += ['</tbody></table>', '<h2>Special readings in DangoChains puzzles</h2>']
    return '\n'.join(rows)


PALINDROME_ROWS = [
    ('しんぶんし', '新聞紙', 'newspaper'), ('トマト', 'トマト', 'tomato'), ('きつつき', 'キツツキ', 'woodpecker'),
    ('やおや', '八百屋', 'greengrocer'), ('みなみ', '南', 'south'), ('たけやぶやけた', '竹藪焼けた', 'the bamboo grove burned'),
    ('わたしまけましたわ', '私負けましたわ', 'I lost, you know'), ('いかたべたかい', 'イカ食べたかい', 'did you eat the squid?'),
    ('だんすがすんだ', 'ダンスが済んだ', 'the dance is over'), ('なつまでまつな', '夏まで待つな', 'don\'t wait until summer'),
    ('しかのかし', '鹿の菓子', 'snacks for the deer'),
    ('かるいきびんなこねこなんびきいるか', '軽い機敏な子猫何匹いるか', 'how many light, nimble kittens are there?'),
]


def palindromes_reference():
    rows = ['<h2>Famous Japanese palindromes (回文)</h2>',
            '<p>Japanese palindromes are read in kana, one character at a time, so the kanji spelling doesn\'t have '
            'to be symmetrical: 新聞紙 is しんぶんし either way.</p>',
            '<table class="st-table"><thead><tr><th>In kana</th><th>Written</th><th>Meaning</th></tr></thead><tbody>']
    for k, w, m in PALINDROME_ROWS:
        rows.append(f'<tr><td lang="ja">{e(k)}</td><td lang="ja">{e(w)}</td><td>{e(m)}</td></tr>')
    rows += ['</tbody></table>', '<h2>Palindromes in DangoChains puzzles</h2>']
    return '\n'.join(rows)



KANJI_READING_ROWS = [
    ('日', 'ニチ・ジツ', 'ひ・か', '毎日 まいにち, 休日 きゅうじつ, 日 ひ, 三日 みっか'),
    ('月', 'ゲツ・ガツ', 'つき', '月曜日 げつようび, 一月 いちがつ, 月 つき'),
    ('水', 'スイ', 'みず', '水曜日 すいようび, 水 みず'),
    ('金', 'キン・コン', 'かね', '金曜日 きんようび, お金 おかね'),
    ('山', 'サン', 'やま', '富士山 ふじさん, 山 やま'),
    ('人', 'ジン・ニン', 'ひと', '日本人 にほんじん, 三人 さんにん, 人 ひと'),
    ('大', 'ダイ・タイ', 'おお(きい)', '大学 だいがく, 大切 たいせつ, 大きい おおきい'),
    ('小', 'ショウ', 'ちい(さい)・こ・お', '小学校 しょうがっこう, 小さい ちいさい'),
    ('中', 'チュウ', 'なか', '中国 ちゅうごく, 中 なか'),
    ('上', 'ジョウ', 'うえ・あ(げる)・のぼ(る)', '屋上 おくじょう, 上 うえ, 上げる あげる'),
    ('下', 'カ・ゲ', 'した・さ(げる)・お(りる)', '地下鉄 ちかてつ, 下 した, 下りる おりる'),
    ('生', 'セイ・ショウ', 'い(きる)・う(まれる)・なま', '学生 がくせい, 一生 いっしょう, 生きる いきる, 生まれる うまれる'),
    ('学', 'ガク', 'まな(ぶ)', '大学 だいがく, 学ぶ まなぶ'),
    ('食', 'ショク', 'た(べる)', '食事 しょくじ, 食べる たべる'),
    ('行', 'コウ・ギョウ', 'い(く)・おこな(う)', '銀行 ぎんこう, 行列 ぎょうれつ, 行く いく'),
    ('話', 'ワ', 'はな(す)・はなし', '電話 でんわ, 話す はなす'),
    ('車', 'シャ', 'くるま', '電車 でんしゃ, 車 くるま'),
    ('東', 'トウ', 'ひがし', '東京 とうきょう, 東 ひがし'),
]


def kanji_readings_reference():
    rows = ['<h2>On\'yomi and kun\'yomi (onyomi vs kunyomi) of common kanji</h2>',
            '<p>Most kanji have two kinds of reading: the on\'yomi (音読み), borrowed from Chinese, and the kun\'yomi '
            '(訓読み), a native Japanese word. As a rule of thumb, a kanji inside a compound of several kanji takes its '
            'on\'yomi (学生 がくせい), and a kanji on its own or followed by kana takes its kun\'yomi (生きる いきる). '
            'Dictionaries write on\'yomi in katakana and kun\'yomi in hiragana, with the kana that follow in '
            'parentheses.</p>',
            '<table class="st-table"><thead><tr><th>Kanji</th><th>On\'yomi</th><th>Kun\'yomi</th><th>Examples</th>'
            '</tr></thead><tbody>']
    for k, on, kun, ex in KANJI_READING_ROWS:
        rows.append(f'<tr><td lang="ja">{e(k)}</td><td lang="ja">{e(on)}</td><td lang="ja">{e(kun)}</td>'
                    f'<td lang="ja">{e(ex)}</td></tr>')
    rows += ['</tbody></table>', '<h2>Kanji readings in DangoChains puzzles</h2>']
    return '\n'.join(rows)


TWO_READING_ROWS = [
    ('上手', 'じょうず', 'good at', 'うわて', 'superior, a cut above'),
    ('下手', 'へた', 'bad at', 'したて', 'a humble position (下手に出る)'),
    ('生物', 'せいぶつ', 'living thing', 'なまもの', 'raw or perishable food'),
    ('一日', 'いちにち', 'one day, all day', 'ついたち', 'the first of the month'),
    ('今日', 'きょう', 'today', 'こんにち', 'nowadays; today (formal)'),
    ('大家', 'おおや', 'landlord', 'たいか', 'great master, authority'),
    ('人気', 'にんき', 'popularity', 'ひとけ', 'signs of people being around'),
    ('色紙', 'いろがみ', 'colored paper', 'しきし', 'square card for autographs or poems'),
    ('風車', 'ふうしゃ', 'windmill', 'かざぐるま', 'pinwheel'),
    ('最中', 'さいちゅう', 'in the middle of', 'もなか', 'monaka, a wafer filled with bean jam'),
    ('見物', 'けんぶつ', 'sightseeing', 'みもの', 'something worth seeing'),
    ('分別', 'ぶんべつ', 'sorting (trash)', 'ふんべつ', 'good sense, discretion'),
    ('目下', 'もっか', 'at present', 'めした', 'a junior, a subordinate'),
    ('工夫', 'くふう', 'ingenuity, a clever idea', 'こうふ', 'laborer'),
    ('寒気', 'さむけ', 'a chill, the shivers', 'かんき', 'cold air, the cold'),
    ('市場', 'いちば', 'marketplace', 'しじょう', 'the market (economics)'),
    ('仮名', 'かな', 'kana', 'かめい', 'pseudonym, alias'),
    ('一行', 'いちぎょう', 'one line (of text)', 'いっこう', 'a party of travelers'),
]


def two_readings_reference():
    rows = ['<h2>Common words with two readings and two meanings</h2>',
            '<p>The same kanji spelling can stand for two different words. Only context tells you which one is '
            'meant: 市場 is いちば at the fish market and しじょう in the business news.</p>',
            '<table class="st-table"><thead><tr><th>Word</th><th>Reading</th><th>Meaning</th><th>Other reading</th>'
            '<th>Meaning</th></tr></thead><tbody>']
    for w, r1, m1, r2, m2 in TWO_READING_ROWS:
        rows.append(f'<tr><td lang="ja">{e(w)}</td><td lang="ja">{e(r1)}</td><td>{e(m1)}</td>'
                    f'<td lang="ja">{e(r2)}</td><td>{e(m2)}</td></tr>')
    rows += ['</tbody></table>', '<h2>Two-reading words in DangoChains puzzles</h2>']
    return '\n'.join(rows)


MISLEADING_KANJI_ROWS = [
    ('手紙', 'てがみ', 'hand + paper', 'a letter (in Chinese, 手纸 is toilet paper)'),
    ('猫背', 'ねこぜ', 'cat + back', 'a hunched back, poor posture'),
    ('目次', 'もくじ', 'eye + next', 'table of contents'),
    ('面白い', 'おもしろい', 'face + white', 'interesting, funny'),
    ('大丈夫', 'だいじょうぶ', 'big + sturdy', 'all right, OK'),
    ('油断', 'ゆだん', 'oil + cut off', 'carelessness, letting your guard down'),
    ('皮肉', 'ひにく', 'skin + meat', 'irony, sarcasm'),
    ('怪我', 'けが', 'strange + self', 'an injury'),
    ('素敵', 'すてき', 'plain + enemy', 'lovely, wonderful'),
    ('馬鹿', 'ばか', 'horse + deer', 'a fool; stupid'),
    ('切手', 'きって', 'cut + hand', 'a postage stamp'),
    ('名刺', 'めいし', 'name + thorn', 'a business card'),
    ('留守', 'るす', 'stay + guard', 'being out, nobody home'),
    ('我慢', 'がまん', 'self + conceit', 'patience, putting up with something'),
    ('天気', 'てんき', 'sky + spirit', 'the weather'),
    ('一応', 'いちおう', 'one + respond', 'for now, just in case, more or less'),
    ('結構', 'けっこう', 'tie + build', 'quite; fine; no, thank you'),
]


def false_friends_reference():
    rows = ['<h2>Everyday words whose kanji mislead</h2>',
            '<p>Reading a word kanji by kanji often points the wrong way. Some spellings are old metaphors, and some '
            '(怪我, 素敵, 馬鹿) are ateji, kanji picked for their sound rather than their meaning. Learn these as whole '
            'words.</p>',
            '<table class="st-table"><thead><tr><th>Word</th><th>Reading</th><th>Kanji, literally</th>'
            '<th>Actually means</th></tr></thead><tbody>']
    for w, r, lit, m in MISLEADING_KANJI_ROWS:
        rows.append(f'<tr><td lang="ja">{e(w)}</td>{reading_td(r)}<td>{e(lit)}</td><td>{e(m)}</td></tr>')
    rows += ['</tbody></table>', '<h2>Misleading kanji in DangoChains puzzles</h2>']
    return '\n'.join(rows)


def _simple_table(heading, intro, head, rows, tail):
    """A reference table: heading, intro paragraph, header cells, rows (Japanese cells first), closing heading."""
    out = [f'<h2>{e(heading)}</h2>', f'<p>{intro}</p>',
           '<table class="st-table"><thead><tr>' + ''.join(f'<th>{e(h)}</th>' for h in head) + '</tr></thead><tbody>']
    for r in rows:
        cells = [f'<td lang="ja">{e(c)}</td>' if i < 2 else f'<td>{e(c)}</td>' for i, c in enumerate(r)]
        out.append('<tr>' + ''.join(cells) + '</tr>')
    out += ['</tbody></table>', f'<h2>{e(tail)}</h2>']
    return '\n'.join(out)


SEASON_ROWS = [
    ('春', 'はる', 'spring', 'spring'), ('花見', 'はなみ', 'spring', 'cherry-blossom viewing'),
    ('桜', 'さくら', 'spring', 'cherry blossom'), ('入学式', 'にゅうがくしき', 'spring', 'school entrance ceremony (April)'),
    ('花粉症', 'かふんしょう', 'spring', 'hay fever'),
    ('夏', 'なつ', 'summer', 'summer'), ('花火', 'はなび', 'summer', 'fireworks'), ('風鈴', 'ふうりん', 'summer', 'wind chime'),
    ('浴衣', 'ゆかた', 'summer', 'light cotton kimono'), ('夏祭り', 'なつまつり', 'summer', 'summer festival'),
    ('秋', 'あき', 'autumn', 'autumn'), ('紅葉', 'こうよう', 'autumn', 'autumn leaves (also もみじ, maple)'),
    ('月見', 'つきみ', 'autumn', 'moon viewing'), ('新米', 'しんまい', 'autumn', 'new-crop rice; also a newcomer'),
    ('冬', 'ふゆ', 'winter', 'winter'), ('雪', 'ゆき', 'winter', 'snow'), ('こたつ', 'こたつ', 'winter', 'heated low table'),
    ('大晦日', 'おおみそか', 'winter', "New Year's Eve"), ('鍋', 'なべ', 'winter', 'hot pot (and the pot itself)'),
]


def seasons_reference():
    return _simple_table('Seasonal words in Japanese',
                         'The four seasons are 春 (spring), 夏 (summer), 秋 (autumn) and 冬 (winter). Each comes with words '
                         'Japanese people tie to it, and haiku must include one such season word (季語).',
                         ['Word', 'Reading', 'Season', 'Meaning'], SEASON_ROWS, 'Seasonal words in DangoChains puzzles')


HOUSE_ROWS = [
    ('部屋', 'へや', 'room'), ('台所', 'だいどころ', 'kitchen (also キッチン)'), ('居間', 'いま', 'living room (also リビング)'),
    ('寝室', 'しんしつ', 'bedroom'), ('風呂場', 'ふろば', 'bathroom (the room with the bath)'), ('トイレ', 'トイレ', 'toilet'),
    ('玄関', 'げんかん', 'entrance hall, where shoes come off'), ('廊下', 'ろうか', 'hallway'), ('階段', 'かいだん', 'stairs'),
    ('窓', 'まど', 'window'), ('和室', 'わしつ', 'Japanese-style room'), ('畳', 'たたみ', 'tatami mat'),
    ('障子', 'しょうじ', 'paper sliding screen'), ('押し入れ', 'おしいれ', 'closet for futons'), ('布団', 'ふとん', 'futon'),
    ('冷蔵庫', 'れいぞうこ', 'refrigerator'), ('洗濯機', 'せんたくき', 'washing machine'), ('掃除機', 'そうじき', 'vacuum cleaner'),
]


def house_reference():
    return _simple_table('Rooms and things in a Japanese home',
                         'Japanese homes mix Western rooms (リビング, キッチン) with the traditional 和室: tatami floors, '
                         'paper screens and a closet for the futons that are folded away each morning.',
                         ['Word', 'Reading', 'Meaning'], HOUSE_ROWS, 'House words in DangoChains puzzles')


TOWN_ROWS = [
    ('駅', 'えき', 'station'), ('銀行', 'ぎんこう', 'bank'), ('郵便局', 'ゆうびんきょく', 'post office'),
    ('病院', 'びょういん', 'hospital'), ('図書館', 'としょかん', 'library'), ('公園', 'こうえん', 'park'),
    ('交番', 'こうばん', 'police box'), ('コンビニ', 'コンビニ', 'convenience store'), ('スーパー', 'スーパー', 'supermarket'),
    ('本屋', 'ほんや', 'bookstore'), ('花屋', 'はなや', 'flower shop'), ('八百屋', 'やおや', 'greengrocer'),
    ('喫茶店', 'きっさてん', 'café, coffee shop'), ('映画館', 'えいがかん', 'movie theater'), ('美術館', 'びじゅつかん', 'art museum'),
    ('神社', 'じんじゃ', 'Shinto shrine'), ('お寺', 'おてら', 'Buddhist temple'), ('空港', 'くうこう', 'airport'),
]


def town_reference():
    return _simple_table('Places around town',
                         'Many shop names end in 屋 (や), "the shop of": 本屋 sells books, 花屋 flowers. Public buildings '
                         'often end in 館 (a hall: 図書館, 映画館) or 局 (an office: 郵便局).',
                         ['Word', 'Reading', 'Meaning'], TOWN_ROWS, 'Place words in DangoChains puzzles')


SPORTS_MUSIC_ROWS = [
    ('野球', 'やきゅう', 'baseball', '野球をする'), ('サッカー', 'サッカー', 'soccer', 'サッカーをする'),
    ('卓球', 'たっきゅう', 'table tennis', '卓球をする'), ('水泳', 'すいえい', 'swimming', '泳ぐ (to swim)'),
    ('柔道', 'じゅうどう', 'judo', '柔道をする'), ('剣道', 'けんどう', 'kendo', '剣道をする'),
    ('相撲', 'すもう', 'sumo', '相撲をとる'), ('ピアノ', 'ピアノ', 'piano', 'ピアノを弾く (ひく)'),
    ('ギター', 'ギター', 'guitar', 'ギターを弾く'), ('バイオリン', 'バイオリン', 'violin', 'バイオリンを弾く'),
    ('琴', 'こと', 'koto (Japanese zither)', '琴を弾く'), ('三味線', 'しゃみせん', 'shamisen (three-string lute)', '三味線を弾く'),
    ('笛', 'ふえ', 'flute, whistle', '笛を吹く (ふく)'), ('太鼓', 'たいこ', 'Japanese drum', '太鼓をたたく'),
]


def sports_music_reference():
    return _simple_table('Sports and instruments, with their verbs',
                         'Most sports take する (野球をする), but sumo is 相撲をとる. Instruments take the verb for how you play '
                         'them: 弾く for strings and keys, 吹く for wind instruments, たたく for drums.',
                         ['Word', 'Reading', 'Meaning', 'Verb'], SPORTS_MUSIC_ROWS, 'Sports and music in DangoChains puzzles')


JOB_ROWS = [
    ('会社員', 'かいしゃいん', 'office worker, company employee'), ('先生', 'せんせい', 'teacher'), ('医者', 'いしゃ', 'doctor'),
    ('看護師', 'かんごし', 'nurse'), ('警察官', 'けいさつかん', 'police officer'), ('消防士', 'しょうぼうし', 'firefighter'),
    ('弁護士', 'べんごし', 'lawyer'), ('店員', 'てんいん', 'shop clerk'), ('運転手', 'うんてんしゅ', 'driver'),
    ('公務員', 'こうむいん', 'civil servant'), ('上司', 'じょうし', 'boss, superior'), ('部下', 'ぶか', 'subordinate'),
    ('同僚', 'どうりょう', 'coworker'), ('給料', 'きゅうりょう', 'salary, pay'), ('残業', 'ざんぎょう', 'overtime'),
    ('就活', 'しゅうかつ', 'job hunting (就職活動)'),
]


def jobs_reference():
    return _simple_table('Jobs and work words',
                         'Job titles often end in 員 (a member: 会社員, 店員), 士 (a qualified professional: 弁護士, 消防士) or '
                         '師 (a skilled practitioner: 看護師). At work you answer to your 上司 and work beside your 同僚.',
                         ['Word', 'Reading', 'Meaning'], JOB_ROWS, 'Work words in DangoChains puzzles')


TRAVEL_ROWS = [
    ('電車', 'でんしゃ', 'train'), ('新幹線', 'しんかんせん', 'bullet train'), ('各駅停車', 'かくえきていしゃ', 'local train (stops everywhere)'),
    ('急行', 'きゅうこう', 'express train'), ('地下鉄', 'ちかてつ', 'subway'), ('切符', 'きっぷ', 'ticket'),
    ('指定席', 'していせき', 'reserved seat'), ('自由席', 'じゆうせき', 'unreserved seat'), ('乗り換え', 'のりかえ', 'transfer, change of trains'),
    ('バス', 'バス', 'bus'), ('車', 'くるま', 'car'), ('自転車', 'じてんしゃ', 'bicycle'), ('タクシー', 'タクシー', 'taxi'),
    ('飛行機', 'ひこうき', 'airplane'), ('空港', 'くうこう', 'airport'), ('旅行', 'りょこう', 'trip, travel'),
    ('出張', 'しゅっちょう', 'business trip'), ('乗る', 'のる', 'to get on, ride (電車に乗る)'), ('降りる', 'おりる', 'to get off (電車を降りる)'),
]


def travel_reference():
    return _simple_table('Getting around in Japanese',
                         'You get on with に (電車に乗る) and get off with を (電車を降りる). Trains run from the 各駅停車 that '
                         'stops at every station to the 新幹線.',
                         ['Word', 'Reading', 'Meaning'], TRAVEL_ROWS, 'Travel words in DangoChains puzzles')


TIME_ROWS = [
    ('〜時', 'じ', "o'clock (三時, 3:00)"), ('〜分', 'ふん / ぷん', 'minutes (五分 ごふん, 十分 じゅっぷん)'), ('〜秒', 'びょう', 'seconds'),
    ('半', 'はん', 'half past (三時半)'), ('午前', 'ごぜん', 'a.m.'), ('午後', 'ごご', 'p.m.'),
    ('朝', 'あさ', 'morning'), ('昼', 'ひる', 'noon, daytime'), ('夕方', 'ゆうがた', 'early evening'), ('夜', 'よる', 'night'),
    ('今日', 'きょう', 'today'), ('明日', 'あした', 'tomorrow'), ('昨日', 'きのう', 'yesterday'), ('毎日', 'まいにち', 'every day'),
    ('週', 'しゅう', 'week'), ('時間', 'じかん', 'time; hours (二時間, two hours)'), ('今', 'いま', 'now'),
]


def time_reference():
    return _simple_table('Telling time in Japanese',
                         '分 is read ふん after 2, 5, 7 and 9 (にふん, ごふん) and ぷん after 1, 3, 4, 6, 8 and 10 '
                         '(いっぷん, さんぷん, よんぷん, ろっぷん, はっぷん, じゅっぷん). 時 is the hour on the clock; 時間 is a '
                         'length of time.',
                         ['Word', 'Reading', 'Meaning'], TIME_ROWS, 'Time words in DangoChains puzzles')


MONEY_ROWS = [
    ('お金', 'おかね', 'money'), ('円', 'えん', 'yen'), ('値段', 'ねだん', 'price'), ('高い', 'たかい', 'expensive (also: high)'),
    ('安い', 'やすい', 'cheap'), ('買う', 'かう', 'to buy'), ('売る', 'うる', 'to sell'), ('払う', 'はらう', 'to pay'),
    ('現金', 'げんきん', 'cash'), ('お釣り', 'おつり', 'change (money back)'), ('割引', 'わりびき', 'discount'),
    ('財布', 'さいふ', 'wallet'), ('貯金', 'ちょきん', 'savings'), ('借りる', 'かりる', 'to borrow'), ('貸す', 'かす', 'to lend'),
    ('給料', 'きゅうりょう', 'pay, salary'),
]


def money_reference():
    return _simple_table('Money and shopping words',
                         '借りる and 貸す are a pair: 友達にお金を借りる (borrow money from a friend), 友達にお金を貸す (lend money '
                         'to a friend). Prices are read with 円: 百円 (ひゃくえん), 千円 (せんえん).',
                         ['Word', 'Reading', 'Meaning'], MONEY_ROWS, 'Money words in DangoChains puzzles')


FESTIVAL_ROWS = [
    ('祭り', 'まつり', 'festival'), ('屋台', 'やたい', 'food stall'), ('盆踊り', 'ぼんおどり', 'Bon dance'),
    ('花火大会', 'はなびたいかい', 'fireworks display'), ('神輿', 'みこし', 'portable shrine carried through the streets'),
    ('太鼓', 'たいこ', 'drum'), ('浴衣', 'ゆかた', 'light cotton kimono'), ('金魚すくい', 'きんぎょすくい', 'goldfish scooping'),
    ('綿あめ', 'わたあめ', 'cotton candy'), ('お正月', 'おしょうがつ', 'New Year'), ('ひな祭り', 'ひなまつり', 'Doll Festival (March 3)'),
    ('こどもの日', 'こどものひ', "Children's Day (May 5)"), ('七夕', 'たなばた', 'Star Festival (July 7)'),
    ('お盆', 'おぼん', 'Obon, the summer festival of the dead'),
]


def festivals_reference():
    return _simple_table('Festival words in Japanese',
                         'A summer 祭り means food stalls, a 盆踊り circle, drums and often a 花火大会. The festival days below are '
                         'fixed points of the Japanese year.',
                         ['Word', 'Reading', 'Meaning'], FESTIVAL_ROWS, 'Festival words in DangoChains puzzles')


HEALTH_ROWS = [
    ('病院', 'びょういん', 'hospital, clinic'), ('医者', 'いしゃ', 'doctor'), ('看護師', 'かんごし', 'nurse'),
    ('薬', 'くすり', 'medicine (薬を飲む, take medicine)'), ('熱', 'ねつ', 'fever'), ('風邪', 'かぜ', 'a cold (風邪をひく, catch a cold)'),
    ('咳', 'せき', 'cough'), ('頭痛', 'ずつう', 'headache'), ('痛い', 'いたい', 'painful, it hurts'),
    ('具合が悪い', 'ぐあいがわるい', 'to feel unwell'), ('怪我', 'けが', 'injury'), ('注射', 'ちゅうしゃ', 'injection'),
    ('入院', 'にゅういん', 'being admitted to hospital'), ('退院', 'たいいん', 'leaving hospital'),
    ('保険証', 'ほけんしょう', 'health insurance card'),
]


def health_reference():
    return _simple_table('Health words in Japanese',
                         'Medicine is "drunk" in Japanese, even pills: 薬を飲む. You catch a cold with ひく (風邪をひく), and say '
                         'where it hurts with が痛い (頭が痛い).',
                         ['Word', 'Reading', 'Meaning'], HEALTH_ROWS, 'Health words in DangoChains puzzles')


NUMBER_ROWS = [
    ('一', 'いち', '1'), ('二', 'に', '2'), ('三', 'さん', '3'), ('四', 'よん / し', '4'), ('五', 'ご', '5'),
    ('六', 'ろく', '6'), ('七', 'なな / しち', '7'), ('八', 'はち', '8'), ('九', 'きゅう / く', '9'), ('十', 'じゅう', '10'),
    ('百', 'ひゃく', '100'), ('三百', 'さんびゃく', '300'), ('六百', 'ろっぴゃく', '600'), ('八百', 'はっぴゃく', '800'),
    ('千', 'せん', '1,000'), ('三千', 'さんぜん', '3,000'), ('八千', 'はっせん', '8,000'), ('一万', 'いちまん', '10,000'),
    ('億', 'おく', '100,000,000'),
]


def numbers_reference():
    return _simple_table('Japanese numbers and their readings',
                         'Numbers above ten are built from the units: 二十 (にじゅう, 20), 三百五十 (さんびゃくごじゅう, 350). '
                         'Large numbers group by ten thousand (万), not by thousand, so a million is 百万. 4, 7 and 9 have two '
                         'readings; よん, なな and きゅう are the usual ones when counting.',
                         ['Kanji', 'Reading', 'Number'], NUMBER_ROWS, 'Number words in DangoChains puzzles')


COLOR_ROWS = [
    ('赤', 'あか', 'red (赤い)'), ('青', 'あお', 'blue; also green traffic lights and vegetables (青い)'),
    ('黄色', 'きいろ', 'yellow (黄色い)'), ('緑', 'みどり', 'green'), ('白', 'しろ', 'white (白い)'), ('黒', 'くろ', 'black (黒い)'),
    ('茶色', 'ちゃいろ', 'brown (茶色い)'), ('紫', 'むらさき', 'purple'), ('灰色', 'はいいろ', 'gray (also グレー)'),
    ('水色', 'みずいろ', 'light blue'), ('金色', 'きんいろ', 'gold'), ('銀色', 'ぎんいろ', 'silver'),
    ('ピンク', 'ピンク', 'pink'), ('オレンジ', 'オレンジ', 'orange'),
]


def colors_reference():
    return _simple_table('Basic colors in Japanese',
                         'Only six colors have an い-adjective form: 赤い, 青い, 白い, 黒い, 黄色い and 茶色い. The others take の '
                         'before a noun (緑の車, a green car). Many color names are "thing + 色": 水色 is water color, 灰色 ash color.',
                         ['Word', 'Reading', 'Meaning'], COLOR_ROWS, 'Color words in DangoChains puzzles')

COLLOCATION_ROWS = [
    ('傘をさす', 'かさをさす', 'to put up an umbrella'), ('写真を撮る', 'しゃしんをとる', 'to take a photo'),
    ('風邪をひく', 'かぜをひく', 'to catch a cold'), ('電話をかける', 'でんわをかける', 'to make a phone call'),
    ('ピアノを弾く', 'ピアノをひく', 'to play the piano (any string or key instrument)'),
    ('シャワーを浴びる', 'シャワーをあびる', 'to take a shower'), ('お風呂に入る', 'おふろにはいる', 'to take a bath'),
    ('薬を飲む', 'くすりをのむ', 'to take medicine'), ('夢を見る', 'ゆめをみる', 'to have a dream'),
    ('注射を打つ', 'ちゅうしゃをうつ', 'to give an injection'), ('契約を結ぶ', 'けいやくをむすぶ', 'to sign a contract'),
    ('お金をおろす', 'おかねをおろす', 'to withdraw money'), ('鍵をかける', 'かぎをかける', 'to lock (a door)'),
    ('電気をつける', 'でんきをつける', 'to turn on the light'), ('エンジンをかける', 'エンジンをかける', 'to start the engine'),
    ('年を取る', 'としをとる', 'to grow old'), ('時間がかかる', 'じかんがかかる', 'to take time'),
    ('気をつける', 'きをつける', 'to be careful'),
]


def collocations_reference():
    rows = ['<h2>Everyday verb + noun pairs</h2>',
            '<p>These pairs are where word-for-word translation goes wrong: you don\'t "open" an umbrella in Japanese, '
            'you さす it, and medicine is drunk (飲む) even as a pill. Learn the noun and its verb together.</p>',
            '<table class="st-table"><thead><tr><th>Phrase</th><th>Reading</th><th>Meaning</th></tr></thead><tbody>']
    for w, r, m in COLLOCATION_ROWS:
        rows.append(f'<tr><td lang="ja">{e(w)}</td>{reading_td(r)}<td>{e(m)}</td></tr>')
    rows += ['</tbody></table>', '<h2>Collocations in DangoChains puzzles</h2>']
    return '\n'.join(rows)


FOOD_ROWS = [
    ('ご飯', 'ごはん', 'cooked rice; a meal (uncooked rice is 米 こめ)'), ('朝ご飯', 'あさごはん', 'breakfast'),
    ('昼ご飯', 'ひるごはん', 'lunch'), ('晩ご飯', 'ばんごはん', 'dinner'), ('パン', 'パン', 'bread'),
    ('肉', 'にく', 'meat'), ('魚', 'さかな', 'fish'), ('卵', 'たまご', 'egg'), ('野菜', 'やさい', 'vegetables'),
    ('果物', 'くだもの', 'fruit'), ('豆腐', 'とうふ', 'tofu'), ('麺', 'めん', 'noodles'),
    ('味噌汁', 'みそしる', 'miso soup'), ('弁当', 'べんとう', 'boxed lunch'), ('お菓子', 'おかし', 'sweets, snacks'),
    ('醤油', 'しょうゆ', 'soy sauce'), ('塩', 'しお', 'salt'), ('砂糖', 'さとう', 'sugar'),
    ('水', 'みず', 'water'), ('お茶', 'おちゃ', 'tea'), ('牛乳', 'ぎゅうにゅう', 'milk'),
]


FRUIT_ROWS = [
    ('りんご', 'りんご', 'apple (林檎)'), ('みかん', 'みかん', 'mandarin orange'), ('バナナ', 'バナナ', 'banana'),
    ('いちご', 'いちご', 'strawberry (苺)'), ('ぶどう', 'ぶどう', 'grapes (葡萄)'), ('桃', 'もも', 'peach'),
    ('梨', 'なし', 'Japanese pear'), ('柿', 'かき', 'persimmon'), ('すいか', 'すいか', 'watermelon (西瓜)'),
    ('メロン', 'メロン', 'melon'), ('さくらんぼ', 'さくらんぼ', 'cherries'), ('レモン', 'レモン', 'lemon'),
]

VEGETABLE_ROWS = [
    ('野菜', 'やさい', 'vegetables'), ('大根', 'だいこん', 'daikon radish'), ('人参', 'にんじん', 'carrot'),
    ('玉ねぎ', 'たまねぎ', 'onion'), ('じゃがいも', 'じゃがいも', 'potato'), ('キャベツ', 'キャベツ', 'cabbage'),
    ('きゅうり', 'きゅうり', 'cucumber'), ('トマト', 'トマト', 'tomato'), ('ねぎ', 'ねぎ', 'green onion, leek'),
    ('なす', 'なす', 'eggplant (茄子)'), ('ほうれん草', 'ほうれんそう', 'spinach'), ('かぼちゃ', 'かぼちゃ', 'pumpkin, kabocha'),
]


def food_reference():
    return '\n'.join([
        _ja_table('Basic food and drink words',
                  'Before a meal, say いただきます; after it, ごちそうさまでした. ご飯 means both cooked rice and a meal, '
                  'so 晩ご飯 is simply dinner.',
                  ['Word', 'Reading', 'Meaning'], FOOD_ROWS),
        _ja_table('Fruits in Japanese',
                  'Most fruit names are written in kana, even when kanji exist: りんご is far more common than 林檎. '
                  'Fruit as a whole is 果物 (くだもの).',
                  ['Fruit', 'Reading', 'Meaning'], FRUIT_ROWS),
        _ja_table('Vegetables in Japanese',
                  'Vegetables are 野菜 (やさい). Imported vegetables usually keep katakana names (キャベツ, トマト); '
                  'older ones have kanji or hiragana (大根, ねぎ).',
                  ['Vegetable', 'Reading', 'Meaning'], VEGETABLE_ROWS),
        '<h2>Food and drink in DangoChains puzzles</h2>'])



FEELING_ROWS = [
    ('嬉しい', 'うれしい', 'happy, glad (about something that happened)'), ('楽しい', 'たのしい', 'fun, enjoyable'),
    ('悲しい', 'かなしい', 'sad'), ('寂しい', 'さびしい', 'lonely; missing someone'), ('怖い', 'こわい', 'scary; scared'),
    ('恥ずかしい', 'はずかしい', 'embarrassed, shy'), ('懐かしい', 'なつかしい', 'nostalgic; "that takes me back"'),
    ('悔しい', 'くやしい', 'frustrated, galled (after losing)'), ('羨ましい', 'うらやましい', 'envious, jealous (of someone)'),
    ('心配', 'しんぱい', 'worry; 心配する, to worry'), ('安心', 'あんしん', 'relief; 安心する, to feel relieved'),
    ('驚く', 'おどろく', 'to be surprised (びっくりする in speech)'), ('怒る', 'おこる', 'to get angry'),
    ('泣く', 'なく', 'to cry'), ('笑う', 'わらう', 'to laugh, to smile'), ('緊張する', 'きんちょうする', 'to be nervous'),
    ('好き', 'すき', 'liked; 〜が好き, I like ~'), ('嫌い', 'きらい', 'disliked; 〜が嫌い, I dislike ~'),
]


def feelings_reference():
    return _simple_table('Feeling words in Japanese',
                         'Feeling adjectives like 嬉しい and 悲しい describe your own feelings. For someone else, Japanese '
                         'adds そう or がる: 悲しそう (looks sad), 怖がる (to be scared). Note 好き and 嫌い take が: '
                         '猫が好き, I like cats.',
                         ['Word', 'Reading', 'Meaning'], FEELING_ROWS, 'Feeling words in DangoChains puzzles')


COUNTRY_ROWS = [
    ('日本', 'にほん', 'Japan (also にっぽん); news kanji 日'), ('アメリカ', 'アメリカ', 'the United States; news kanji 米'),
    ('イギリス', 'イギリス', 'the United Kingdom; news kanji 英'), ('中国', 'ちゅうごく', 'China; news kanji 中'),
    ('韓国', 'かんこく', 'South Korea; news kanji 韓'), ('フランス', 'フランス', 'France; news kanji 仏'),
    ('ドイツ', 'ドイツ', 'Germany; news kanji 独'), ('イタリア', 'イタリア', 'Italy; news kanji 伊'),
    ('ロシア', 'ロシア', 'Russia; news kanji 露'), ('オーストラリア', 'オーストラリア', 'Australia; news kanji 豪'),
    ('カナダ', 'カナダ', 'Canada; news kanji 加'), ('インド', 'インド', 'India; news kanji 印'),
    ('スペイン', 'スペイン', 'Spain'), ('ブラジル', 'ブラジル', 'Brazil'), ('メキシコ', 'メキシコ', 'Mexico'),
    ('タイ', 'タイ', 'Thailand'), ('ベトナム', 'ベトナム', 'Vietnam'), ('外国', 'がいこく', 'a foreign country'),
]


def countries_reference():
    return _simple_table('Country names in Japanese',
                         'Add 人 (じん) for a person and 語 (ご) for a language: 日本人, 日本語, フランス語. English is 英語. '
                         'Headlines shorten country names to one kanji, so 日米 means Japan and the US, and 訪米 a visit to '
                         'the US.',
                         ['Country', 'Reading', 'Meaning'], COUNTRY_ROWS, 'Country words in DangoChains puzzles')


FLOWER_ROWS = [
    ('桜', 'さくら', 'cherry blossom'), ('梅', 'うめ', 'Japanese plum blossom (blooms before cherry)'),
    ('桃', 'もも', 'peach blossom; peach'), ('菊', 'きく', 'chrysanthemum (the imperial crest)'),
    ('薔薇', 'ばら', 'rose (usually written バラ)'), ('百合', 'ゆり', 'lily'), ('向日葵', 'ひまわり', 'sunflower'),
    ('朝顔', 'あさがお', 'morning glory (a summer flower)'), ('紫陽花', 'あじさい', 'hydrangea (rainy season)'),
    ('椿', 'つばき', 'camellia'), ('藤', 'ふじ', 'wisteria'), ('牡丹', 'ぼたん', 'peony'), ('蓮', 'はす', 'lotus'),
    ('菖蒲', 'あやめ', 'iris'), ('蒲公英', 'たんぽぽ', 'dandelion (usually written in kana)'),
    ('水仙', 'すいせん', 'daffodil, narcissus'), ('秋桜', 'コスモス', 'cosmos (an autumn flower)'),
    ('チューリップ', 'チューリップ', 'tulip'),
]

TREE_ROWS = [
    ('木', 'き', 'tree; wood'), ('松', 'まつ', 'pine'), ('竹', 'たけ', 'bamboo'), ('杉', 'すぎ', 'Japanese cedar'),
    ('檜', 'ひのき', 'Japanese cypress (used for baths and temples)'),
    ('楓', 'かえで', 'maple (its red autumn leaves are もみじ)'),
    ('銀杏', 'いちょう', 'ginkgo (its nut is ぎんなん)'), ('柳', 'やなぎ', 'willow'),
    ('紅葉', 'こうよう / もみじ', 'autumn leaves (こうよう); maple (もみじ)'),
]

PLANT_ROWS = [
    ('花', 'はな', 'flower'), ('草', 'くさ', 'grass; weeds'), ('葉', 'は', 'leaf (葉っぱ in speech)'),
    ('花びら', 'はなびら', 'petal'), ('枝', 'えだ', 'branch'), ('幹', 'みき', 'trunk'), ('根', 'ね', 'root'),
    ('芽', 'め', 'bud, sprout'), ('種', 'たね', 'seed'), ('実', 'み', 'fruit, nut (on a plant)'), ('庭', 'にわ', 'garden, yard'),
    ('咲く', 'さく', 'to bloom'), ('散る', 'ちる', 'to fall (petals, leaves)'), ('枯れる', 'かれる', 'to wither, die'),
    ('植える', 'うえる', 'to plant'), ('育てる', 'そだてる', 'to grow, raise'), ('水をやる', 'みずをやる', 'to water (plants)'),
]


def _ja_table(heading, intro, head, rows):
    out = [f'<h2>{e(heading)}</h2>', f'<p>{intro}</p>',
           '<table class="st-table"><thead><tr>' + ''.join(f'<th>{e(h)}</th>' for h in head) + '</tr></thead><tbody>']
    for r in rows:
        out.append('<tr>' + ''.join(f'<td lang="ja">{e(c)}</td>' if i < 2 else f'<td>{e(c)}</td>'
                                     for i, c in enumerate(r)) + '</tr>')
    out.append('</tbody></table>')
    return '\n'.join(out)


def plants_reference():
    return '\n'.join([
        _ja_table('Flower names in Japanese',
                  'Many flower names have kanji that everyday text skips: バラ, ユリ and たんぽぽ are more common than '
                  '薔薇, 百合 and 蒲公英. Japan follows the year by its flowers: 梅 and 桜 in spring, 紫陽花 in the '
                  'rainy season, 朝顔 and 向日葵 in summer, 菊 and コスモス in autumn.',
                  ['Flower', 'Reading', 'Meaning'], FLOWER_ROWS),
        _ja_table('Trees in Japanese',
                  'The word for tree, 木, reads き on its own but もく or ぼく in compounds: 木曜日 (Thursday), 大木 '
                  '(a big tree). 林 (two trees) is a grove and 森 (three trees) a forest.',
                  ['Tree', 'Reading', 'Meaning'], TREE_ROWS),
        _ja_table('Parts of a plant, and what plants do',
                  'Flowers 咲く (bloom) and 散る (fall); plants are watered with 水をやる. 花 changes meaning in '
                  'compounds: 花火 (はなび) is fireworks, not a flower.',
                  ['Word', 'Reading', 'Meaning'], PLANT_ROWS),
        '<h2>Plant words in DangoChains puzzles</h2>'])


GREETING_ROWS = [
    ('おはようございます', 'ohayō gozaimasu', 'good morning (おはよう with friends)'),
    ('こんにちは', 'konnichiwa', 'hello; good afternoon'), ('こんばんは', 'konbanwa', 'good evening'),
    ('おやすみなさい', 'oyasumi nasai', 'good night (before bed)'),
    ('さようなら', 'sayōnara', 'goodbye (when you won\'t see someone for a while)'),
    ('またね', 'mata ne', 'see you (casual)'), ('はじめまして', 'hajimemashite', 'nice to meet you (first meeting)'),
    ('よろしくお願いします', 'yoroshiku onegai shimasu', 'after introducing yourself; also "thanks in advance"'),
    ('ありがとうございます', 'arigatō gozaimasu', 'thank you'), ('どういたしまして', 'dō itashimashite', "you're welcome"),
    ('すみません', 'sumimasen', 'excuse me; sorry; also thanks for trouble taken'),
    ('ごめんなさい', 'gomen nasai', "I'm sorry (to friends and family)"),
    ('いただきます', 'itadakimasu', 'before eating'), ('ごちそうさまでした', 'gochisōsama deshita', 'after eating'),
    ('いってきます', 'ittekimasu', 'when you leave home'), ('いってらっしゃい', 'itterasshai', 'to someone leaving home'),
    ('ただいま', 'tadaima', "I'm home"), ('おかえりなさい', 'okaeri nasai', 'welcome home'),
    ('お疲れさまです', 'otsukaresama desu', 'to coworkers: hello, or thanks for your work'),
]


def greetings_reference():
    return _simple_table('Everyday Japanese greetings and when to use them',
                         'Most greetings come in pairs: いってきます is answered with いってらっしゃい, ただいま with '
                         'おかえりなさい. ございます and なさい make a phrase polite; drop them with friends.',
                         ['Phrase', 'Romaji', 'When you say it'], GREETING_ROWS, 'Greetings and set phrases in DangoChains puzzles') + (
        '<p><b>Phrase guides</b> (every way to say it, and when): '
        '<a href="/phrases/hello-in-japanese/" target="_self">hello</a> · '
        '<a href="/phrases/thank-you-in-japanese/" target="_self">thank you</a> · '
        '<a href="/phrases/sorry-in-japanese/" target="_self">sorry</a> · '
        '<a href="/phrases/goodbye-in-japanese/" target="_self">goodbye</a> · '
        '<a href="/phrases/good-morning-in-japanese/" target="_self">good morning</a> · '
        '<a href="/phrases/good-night-in-japanese/" target="_self">good night</a> · '
        '<a href="/phrases/how-are-you-in-japanese/" target="_self">how are you</a> · '
        '<a href="/phrases/" target="_self">30 basic phrases</a></p>')



WEEKDAY_ROWS = [
    ('月曜日', 'げつようび', 'Monday (moon)'), ('火曜日', 'かようび', 'Tuesday (fire)'), ('水曜日', 'すいようび', 'Wednesday (water)'),
    ('木曜日', 'もくようび', 'Thursday (wood)'), ('金曜日', 'きんようび', 'Friday (metal, gold)'),
    ('土曜日', 'どようび', 'Saturday (earth)'), ('日曜日', 'にちようび', 'Sunday (sun)'),
]

MONTH_ROWS = [
    ('一月', 'いちがつ', 'January'), ('二月', 'にがつ', 'February'), ('三月', 'さんがつ', 'March'),
    ('四月', 'しがつ', 'April (never よんがつ)'), ('五月', 'ごがつ', 'May'), ('六月', 'ろくがつ', 'June'),
    ('七月', 'しちがつ', 'July (not なながつ)'), ('八月', 'はちがつ', 'August'), ('九月', 'くがつ', 'September (not きゅうがつ)'),
    ('十月', 'じゅうがつ', 'October'), ('十一月', 'じゅういちがつ', 'November'), ('十二月', 'じゅうにがつ', 'December'),
]

DATE_ROWS = [
    ('一日', 'ついたち', 'the 1st (いちにち means "one day")'), ('二日', 'ふつか', 'the 2nd; two days'),
    ('三日', 'みっか', 'the 3rd'), ('四日', 'よっか', 'the 4th'), ('五日', 'いつか', 'the 5th'), ('六日', 'むいか', 'the 6th'),
    ('七日', 'なのか', 'the 7th'), ('八日', 'ようか', 'the 8th'), ('九日', 'ここのか', 'the 9th'), ('十日', 'とおか', 'the 10th'),
    ('十四日', 'じゅうよっか', 'the 14th'), ('二十日', 'はつか', 'the 20th'), ('二十四日', 'にじゅうよっか', 'the 24th'),
]


def days_months_reference():
    return '\n'.join([
        _ja_table('Days of the week in Japanese',
                  'Each weekday is a kanji plus 曜日 (ようび): the sun, the moon and the five elements. In schedules '
                  'and on calendars the kanji alone is enough: 月 for Monday, 土日 for the weekend.',
                  ['Day', 'Reading', 'Meaning'], WEEKDAY_ROWS),
        _ja_table('Months in Japanese',
                  'Months are the numbers 1 to 12 plus 月 (がつ). Three take the less common number reading: 四月, '
                  '七月 and 九月.',
                  ['Month', 'Reading', 'Meaning'], MONTH_ROWS),
        _ja_table('Days of the month',
                  'Dates use 日, but the 1st to the 10th, the 14th, 20th and 24th have their own readings; the rest '
                  'are regular (十五日 じゅうごにち). The same words count days: 三日 is also "three days".',
                  ['Date', 'Reading', 'Meaning'], DATE_ROWS),
        '<h2>Calendar words in DangoChains puzzles</h2>'])



VERB_ROWS = [
    ('食べる', 'たべる', 'to eat: ichidan (食べます)'), ('見る', 'みる', 'to see, watch: ichidan (見ます)'),
    ('起きる', 'おきる', 'to get up: ichidan (起きます)'), ('寝る', 'ねる', 'to sleep, go to bed: ichidan (寝ます)'),
    ('着る', 'きる', 'to wear (on the body): ichidan (着ます)'), ('教える', 'おしえる', 'to teach, tell: ichidan (教えます)'),
    ('行く', 'いく', 'to go: godan (行きます; て-form 行って)'), ('書く', 'かく', 'to write: godan (書きます)'),
    ('話す', 'はなす', 'to speak: godan (話します)'), ('飲む', 'のむ', 'to drink: godan (飲みます)'),
    ('買う', 'かう', 'to buy: godan (買います)'), ('待つ', 'まつ', 'to wait: godan (待ちます)'),
    ('帰る', 'かえる', 'to go home: godan, though it ends in える (帰ります)'),
    ('入る', 'はいる', 'to enter: godan, though it ends in いる (入ります)'),
    ('知る', 'しる', 'to know: godan (知ります; 知っています, I know)'),
    ('切る', 'きる', 'to cut: godan (切ります), unlike 着る, to wear'),
    ('する', 'する', 'to do: irregular (します); makes verbs from nouns: 勉強する'),
    ('来る', 'くる', 'to come: irregular (来ます きます, 来ない こない)'),
]


def verbs_reference():
    return _simple_table('Common Japanese verbs by group',
                         'Ichidan verbs (る-verbs) drop る: 食べる → 食べます. Godan verbs (う-verbs) change their last '
                         'sound: 書く → 書きます. Only する and 来る are irregular. A verb ending in いる or える is '
                         'usually ichidan, but some are godan: 帰る → 帰ります, not 帰ます.',
                         ['Verb', 'Reading', 'Meaning and group'], VERB_ROWS, 'Verbs in DangoChains puzzles')



ADJECTIVE_ROWS = [
    ('大きい', 'おおきい', 'big: い-adjective'), ('小さい', 'ちいさい', 'small: い'), ('高い', 'たかい', 'tall; expensive: い'),
    ('安い', 'やすい', 'cheap: い'), ('新しい', 'あたらしい', 'new: い'), ('古い', 'ふるい', 'old (things, not people): い'),
    ('暑い', 'あつい', 'hot (weather): い'), ('寒い', 'さむい', 'cold (weather): い'), ('難しい', 'むずかしい', 'difficult: い'),
    ('いい', 'いい', 'good: い, irregular (よくない, よかった)'), ('甘い', 'あまい', 'sweet: い'), ('辛い', 'からい', 'spicy: い'),
    ('静か', 'しずか', 'quiet: な-adjective (静かな部屋)'), ('有名', 'ゆうめい', 'famous: な'), ('便利', 'べんり', 'convenient: な'),
    ('元気', 'げんき', 'well, lively: な'), ('きれい', 'きれい', 'pretty; clean: な, though it ends in い'),
    ('嫌い', 'きらい', 'disliked: な, though it ends in い'),
]


def adjectives_reference():
    return _simple_table('い-adjectives and な-adjectives',
                         'い-adjectives change their ending: 高い → 高くない (not expensive) → 高かった (was expensive). '
                         'な-adjectives take な before a noun (静かな部屋, a quiet room) and change with です and じゃない. '
                         'A few な-adjectives end in い (きれい, 嫌い), and いい is irregular.',
                         ['Adjective', 'Reading', 'Meaning and type'], ADJECTIVE_ROWS, 'Adjectives in DangoChains puzzles')



LOVE_ROWS = [
    ('好き', 'すき', 'to like; to love. 好きです is the classic confession'), ('大好き', 'だいすき', 'to love, like a lot'),
    ('愛してる', 'あいしてる', '"I love you": strong, and rare in everyday speech'), ('愛', 'あい', 'love (deep, lasting)'),
    ('恋', 'こい', 'romantic love, being in love'), ('恋人', 'こいびと', 'sweetheart, partner'),
    ('彼氏', 'かれし', 'boyfriend'), ('彼女', 'かのじょ', 'girlfriend; she'), ('片思い', 'かたおもい', 'a one-sided crush'),
    ('初恋', 'はつこい', 'first love'), ('一目惚れ', 'ひとめぼれ', 'love at first sight'),
    ('告白', 'こくはく', 'confessing your feelings (asking someone out)'), ('付き合う', 'つきあう', 'to go out with, to date'),
    ('デート', 'デート', 'a date'), ('結婚', 'けっこん', 'marriage; 結婚する, to get married'),
]


def love_reference():
    return _simple_table('Saying "I love you" in Japanese, and other love words',
                         'Japanese rarely says 愛してる out loud. 好き and 大好き do most of the work, and a relationship '
                         'usually starts with a 告白: 好きです、付き合ってください (I like you; will you go out with me?). '
                         '恋 is falling in love; 愛 is the deeper, lasting kind.',
                         ['Word', 'Reading', 'Meaning'], LOVE_ROWS, 'Love words in DangoChains puzzles')


TOPIC_EXTRAS = {'counters': counters_reference, 'keigo': keigo_reference, 'onomatopoeia': onomatopoeia_reference,
                'special-readings': special_readings_reference, 'palindromes': palindromes_reference,
                'collocations': collocations_reference, 'food': food_reference,
                'family': family_reference, 'body-parts': body_parts_reference, 'clothes': clothes_reference,
                'wasei-eigo': wasei_reference, 'idioms': idioms_reference, 'weather': weather_reference,
                'school': school_reference, 'opposites': opposites_reference, 'loanwords': loanwords_reference,
                'english-from-japanese': english_from_japanese_reference, 'abbreviations': abbreviations_reference,
                'animals': animals_reference, 'kanji-readings': kanji_readings_reference,
                'two-readings': two_readings_reference, 'false-friends': false_friends_reference,
                'seasons': seasons_reference, 'house': house_reference, 'town': town_reference,
                'sports-music': sports_music_reference, 'jobs': jobs_reference,
                'travel': travel_reference, 'time': time_reference, 'money': money_reference,
                'festivals': festivals_reference, 'health': health_reference,
                'numbers': numbers_reference, 'colors': colors_reference,
                'feelings': feelings_reference, 'countries': countries_reference, 'plants': plants_reference,
                'greetings': greetings_reference, 'days-months': days_months_reference,
                'verbs': verbs_reference, 'adjectives': adjectives_reference,
                'love': love_reference}


# Other-language versions (hand-written pages in _pages/{es,pt}-*.md, meanings in that language); hreflang both ways.
LANG_PAGES = {'plants': [('es', '/es/flores-en-japones/', 'Flores en japonés')],
              'greetings': [('es', '/es/saludos-en-japones/', 'Saludos en japonés')],
              'numbers': [('es', '/es/numeros-en-japones/', 'Números en japonés'),
                          ('pt', '/pt/numeros-em-japones/', 'Números em japonês')],
              'colors': [('es', '/es/colores-en-japones/', 'Colores en japonés'),
                         ('pt', '/pt/cores-em-japones/', 'Cores em japonês')],
              'days-months': [('es', '/es/dias-de-la-semana-en-japones/', 'Días de la semana y meses en japonés')],
              'love': [('es', '/es/te-amo-en-japones/', 'Te amo en japonés'),
                       ('pt', '/pt/eu-te-amo-em-japones/', 'Eu te amo em japonês')],
              'family': [('es', '/es/familia-en-japones/', 'La familia en japonés')],
              'food': [('es', '/es/comida-en-japones/', 'Comida en japonés'), ('pt', '/pt/comida-em-japones/', 'Comida em japonês')],
              'body-parts': [('es', '/es/partes-del-cuerpo-en-japones/', 'Partes del cuerpo en japonés')]}


def topic_page(slug, groups):
    _, _, title, h1, intro = next(t for t in TOPICS if t[0] == slug)
    words = [w for _, _, c, _ in groups for w in c['words']]
    # Lead with the topic's own first sentence: it's what a searcher sees first in the snippet
    # (the generic "N groups of Japanese words…" opener read the same on every page).
    desc = (intro.split('. ')[0].rstrip('.') + '. '
            + ('A reference table plus ' if slug in TOPIC_EXTRAS else '')
            + f'{len(groups)} word groups with kana, romaji and English meanings. Examples: '
            + '、'.join(dict.fromkeys(words[:6])) + '.')
    alts = LANG_PAGES.get(slug, [])
    extra = ('alternates:\n' + ''.join(f'  - lang: {l}\n    url: {u}\n' for l, u, _ in alts)) if alts else ''
    body = [front_matter(title, desc, extra), '{% raw %}', STYLE,
            f'<h1>{e(h1)}</h1>', f'<p>{e(intro)} Every group comes from a past DangoChains puzzle; '
            f'{len(groups)} so far, newest first.</p>']
    for l, u, label in alts:
        body.append(f'<p lang="{l}">{"En español" if l == "es" else "Em português"}: <a href="{u}" target="_self">{e(label)}</a></p>')
    if slug in TOPIC_EXTRAS:
        body.append(TOPIC_EXTRAS[slug]())
    for date, tier, c, readings in groups:
        name_jp = c.get('nameJp')
        head = e(c['name']) + (f' <span lang="ja">（{e(name_jp)}）</span>' if name_jp else '')
        body.append(f'<h2 class="st-group">{head}</h2>')
        body.append(group_table(c, readings))
        d = dt.date.fromisoformat(date)
        body.append(f'<p class="st-src">From the {TIER_NAMES[tier]} board of '
                    f'<a href="/study/{date}/#{tier}" target="_self">{e(short_date(d))}, {d.year}</a></p>')
    body += ['<p><a href="/study/topics/" target="_self">All topics</a> · <a href="/study/" target="_self">All past puzzles</a></p>',
             CTA, '{% endraw %}']
    return '\n'.join(body) + '\n'


def topics_index(topics):
    title = 'Japanese vocabulary lists by topic: numbers, colors, food, family, verbs and more'
    desc = ('Japanese vocabulary by topic with readings and English meanings: numbers, colors, days and months, family, '
            'food, animals, clothes, flowers, verbs, adjectives, greetings, counters, keigo, idioms and more.')
    body = [front_matter(title, desc), '{% raw %}', STYLE, '<h1>Japanese vocabulary by topic</h1>',
            '<p>Every group from past DangoChains puzzles, sorted by the kind of trick it plays. Each word has its '
            'reading and an English meaning.</p>', '<ul class="st-topics">']
    for slug, _, title_t, h1, _ in TOPICS:
        if topics.get(slug):
            body.append(f'<li><a href="/study/topics/{slug}/" target="_self">{e(h1)}</a> ({len(topics[slug])} groups)</li>')
    body += ['</ul>', '<p><b>By JLPT level:</b> <a href="/study/jlpt/" target="_self">N5 to N1 word lists</a></p>',
             '<p><b>Start here:</b> <a href="/japanese-words/" target="_self">64 basic Japanese words</a> · '
             '<a href="/phrases/" target="_self">30 basic Japanese phrases</a> · '
             '<a href="/hiragana-chart/" target="_self">hiragana chart</a> · <a href="/katakana-chart/" target="_self">katakana chart</a> · '
             '<a href="/japanese-particles/" target="_self">particles</a> · '
             '<a href="/beautiful-japanese-words/" target="_self">beautiful words</a> · '
             '<a href="/cute-japanese-words/" target="_self">cute words</a> · '
             '<a href="/japanese-slang/" target="_self">slang</a> · '
             '<a href="/cat-in-japanese/" target="_self">cat</a> · <a href="/dog-in-japanese/" target="_self">dog</a> · '
             '<a href="/moon-in-japanese/" target="_self">moon</a> · <a href="/friend-in-japanese/" target="_self">friend</a> · '
             '<a href="/dragon-in-japanese/" target="_self">dragon</a> · <a href="/japanese-last-names/" target="_self">last names</a></p>',
             CTA, '{% endraw %}']
    return '\n'.join(body) + '\n'


# ---------- JLPT pages (/study/jlpt/ and /study/jlpt/n5/ .. n1/) ----------
# Words from past boards (same lag as the topic pages) matched to Jonathan Waller's JLPT level
# estimates (scripts/data/jlpt-waller.tsv, CC BY). A word counts only when its spelling is in the list
# and the list's reading agrees with the puzzle's, so a homograph never gets another word's level.
JLPT_FILE = os.path.join(ROOT, 'scripts', 'data', 'jlpt-waller.tsv')
JLPT_LEVELS = [5, 4, 3, 2, 1]
JLPT_SOURCE = ('<p><small>The JLPT publishes no official vocabulary list. Levels are estimates from Jonathan Waller\'s '
               '<a href="http://www.tanos.co.uk/jlpt/">JLPT Resources</a> (CC BY), matched to past DangoChains words by '
               'spelling and reading. Meanings are short glosses written for each puzzle.</small></p>')


def _norm_reading(r):
    return re.sub(r'[()（）〜~・\s.]', '', r or '')


def _hira(text):
    return ''.join(chr(ord(ch) - 0x60) if 'ァ' <= ch <= 'ヶ' else ch for ch in text)


def load_jlpt():
    """{word: [(reading, level)]} from the TSV."""
    table = {}
    if not os.path.exists(JLPT_FILE):
        return table
    with open(JLPT_FILE, encoding='utf-8') as f:
        for line in f:
            if line.startswith('#') or not line.strip():
                continue
            word, reading, level = line.rstrip('\n').split('\t')
            table.setdefault(word, []).append((_norm_reading(reading), int(level)))
    return table


def jlpt_level(word, reading, table):
    entries = table.get(word)
    if not entries:
        return None
    want = _hira(_norm_reading(reading))
    levels = {lvl for r, lvl in entries if _hira(r) == want}
    return max(levels) if levels else None  # max = easiest (N5 = 5)


def collect_jlpt(days, through, table):
    """{level: {word: dict(reading, meaning, date, tier, count)}}, newest sighting kept."""
    cutoff = (dt.date.fromisoformat(through) - dt.timedelta(days=TOPIC_LAG_DAYS - 1)).isoformat()
    found = {lvl: {} for lvl in JLPT_LEVELS}
    for date in sorted(days, reverse=True):
        if date >= cutoff:
            continue
        for tier in TIERS:
            if tier not in days[date]:
                continue
            puzzle, readings = days[date][tier]
            if puzzle.get('replayOf'):
                continue
            for c in puzzle['categories']:
                glosses = c.get('glosses') or [''] * len(c['words'])
                for w, g in zip(c['words'], glosses):
                    r = kana(w, readings.get(w))
                    lvl = jlpt_level(w, r, table)
                    if lvl is None:
                        continue
                    hit = found[lvl].get(w)
                    if hit:
                        hit['count'] += 1
                    else:
                        found[lvl][w] = {'reading': r, 'meaning': g or '', 'date': date, 'tier': tier, 'count': 1}
    return found


def jlpt_nav(current=None):
    links = []
    for lvl in JLPT_LEVELS:
        label = f'N{lvl}'
        links.append(f'<b>{label}</b>' if lvl == current else f'<a href="/study/jlpt/n{lvl}/" target="_self">{label}</a>')
    return '<p class="st-jlpt-nav">JLPT levels: ' + ' · '.join(links) + ' · <a href="/study/jlpt/" target="_self">All</a></p>'


def jlpt_page(lvl, words):
    items = sorted(words.items(), key=lambda kv: (_hira(kv[1]['reading']), kv[0]))
    n = len(items)
    title = f'JLPT N{lvl} vocabulary: {n} words with readings and meanings'
    examples = '、'.join(w for w, _ in items[:6])
    desc = (f'{n} JLPT N{lvl} words from DangoChains daily Japanese puzzles, each with its reading, an English meaning '
            f'and the puzzle it appeared in. Examples: {examples}.')
    body = [front_matter(title, desc), '{% raw %}', STYLE,
            f'<h1>JLPT N{lvl} words in DangoChains puzzles</h1>',
            f'<p>{n} words estimated at JLPT N{lvl} that have appeared on past DangoChains boards, with their readings and '
            'English meanings. Each links to the day it was played, where you can try the whole board and see how the '
            'groups worked. <a href="/play/" target="_self">Today\'s puzzles</a> mix words from every level.</p>',
            jlpt_nav(lvl),
            '<table class="st-table"><thead><tr><th>Word</th><th>Reading</th><th>Meaning</th><th>Played</th></tr></thead><tbody>']
    for w, h in items:
        d = dt.date.fromisoformat(h['date'])
        seen = (f'<a href="/study/{h["date"]}/#{h["tier"]}" target="_self">{e(short_date(d))}, {d.year}</a>'
                + (f' <small>+{h["count"] - 1} more</small>' if h['count'] > 1 else ''))
        reading = h['reading'] if h['reading'] != w else ''
        body.append(f'<tr><td lang="ja">{e(w)}</td>{reading_td(reading)}<td>{e(h["meaning"])}</td><td>{seen}</td></tr>')
    body += ['</tbody></table>', jlpt_nav(lvl), JLPT_SOURCE, CTA, '{% endraw %}']
    return '\n'.join(body) + '\n'


def jlpt_index(found):
    total = sum(len(v) for v in found.values())
    title = 'JLPT vocabulary by level, N5 to N1, from DangoChains puzzles'
    desc = (f'{total} Japanese words from DangoChains daily puzzles sorted by estimated JLPT level, N5 to N1, '
            'with readings and English meanings.')
    body = [front_matter(title, desc), '{% raw %}', STYLE, '<h1>JLPT vocabulary by level</h1>',
            f'<p>{total} words from past DangoChains boards, sorted by estimated JLPT level. Each list has readings, '
            'English meanings and a link to the puzzle the word appeared in.</p>', '<ul class="st-topics">']
    for lvl in JLPT_LEVELS:
        if found.get(lvl):
            body.append(f'<li><a href="/study/jlpt/n{lvl}/" target="_self">JLPT N{lvl} words</a> ({len(found[lvl])})</li>')
    body += ['</ul>', '<p><a href="/study/topics/" target="_self">Vocabulary by topic</a> · '
             '<a href="/study/" target="_self">All past puzzles</a></p>', JLPT_SOURCE, CTA, '{% endraw %}']
    return '\n'.join(body) + '\n'


def render(through):
    days = load_feed(through)
    dates = sorted(d for d in days if d <= through)
    files = {os.path.join(OUT, 'index.html'): hub_page(dates)}
    for i, date in enumerate(dates):
        prev_date = dates[i - 1] if i else None
        next_date = dates[i + 1] if i + 1 < len(dates) else None
        files[os.path.join(OUT, date, 'index.html')] = day_page(date, days[date], prev_date, next_date)
    topics = collect_topics(days, through)
    files[os.path.join(OUT, 'topics', 'index.html')] = topics_index(topics)
    for slug, groups in topics.items():
        if groups:
            files[os.path.join(OUT, 'topics', slug, 'index.html')] = topic_page(slug, groups)
    jlpt = collect_jlpt(days, through, load_jlpt())
    if any(jlpt.values()):
        files[os.path.join(OUT, 'jlpt', 'index.html')] = jlpt_index(jlpt)
        for lvl, words in jlpt.items():
            if words:
                files[os.path.join(OUT, 'jlpt', f'n{lvl}', 'index.html')] = jlpt_page(lvl, words)
    return files


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--through', help='last date to publish (default: yesterday, America/New_York)')
    ap.add_argument('--check', action='store_true', help='exit 1 if any page is missing or stale; write nothing')
    a = ap.parse_args()
    through = a.through or (dt.datetime.now(ZoneInfo('America/New_York')).date() - dt.timedelta(days=1)).isoformat()
    files = render(through)
    stale = []
    for path, text in files.items():
        old = open(path, encoding='utf-8').read() if os.path.exists(path) else None
        if old != text:
            stale.append(path)
            if not a.check:
                os.makedirs(os.path.dirname(path), exist_ok=True)
                with open(path, 'w', encoding='utf-8') as f:
                    f.write(text)
    # Never publish a day after `through` (e.g. after a clock or argument mistake).
    extra = [d for d in os.listdir(OUT) if len(d) == 10 and d[4] == '-' and d > through] if os.path.isdir(OUT) else []
    for d in extra:
        print(f'warning: study/{d}/ is after --through {through}; remove it by hand', file=sys.stderr)
    print(f'{sum(1 for f in files if os.path.basename(os.path.dirname(f))[:2] == "20")} day pages through {through}; {len(stale)} {"stale" if a.check else "written"}')
    if a.check and stale:
        sys.exit(1)


if __name__ == '__main__':
    main()
