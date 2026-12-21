#!/usr/bin/env python3
"""Refresh GamerXTube's data.json from YouTube using yt-dlp (no API key).

    pip install -U yt-dlp
    python3 scripts/refresh.py            # writes data.json next to index.html

What it does
  1. Featured channel (@ps5gameplaystation453): name, avatar, subscriber count,
     latest uploads and the most viewed of its recent uploads.
  2. For every game in GAMES (written in Twitch-rank order; games with no Twitch rank go last, then by Steam rank): searches YouTube, drops Shorts / reuploads / spam /
     off-topic results, fetches full metadata for the strongest candidates and
     ranks them by views, likes, like/view ratio, recency and comment activity.
     The top 10 per game (max 2 per channel) get their top comments fetched
     (comment_sort=top) and the best short, clean one is kept.
Only values YouTube actually returns are stored; missing fields are omitted.
"""
import json, math, os, re, sys, time, datetime as dt
from concurrent.futures import ThreadPoolExecutor
import yt_dlp

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, 'data.json')
CHANNEL = 'https://www.youtube.com/@ps5gameplaystation453'
PER_GAME = 10
WORKERS = 6

# Trending games (chosen 2026-12-21). Sources: TwitchTracker most watched games, last 7 days (twitchtracker.com/games;
# non-game categories like Just Chatting, IRL and Special Events skipped) and Steam Weekly Top Sellers (week of Dec 8-15, 2026,
# the latest published) (store.steampowered.com/charts/topsellers/global/) + Steam Most Played.
# Ranks are TwitchTracker's overall chart positions (including non-game categories).
GAMES = [
    {'id': 'poe2', 'name': 'Path of Exile 2', 'short': 'PoE 2', 'why': 'Twitch #2 (93k avg viewers, last 7 days; #1 among games) · Steam weekly top sellers #1 · Steam most played #4',
     'queries': ['Path of Exile 2 gameplay', 'Path of Exile 2 best builds 2026', 'Path of Exile 2 highlights'], 'match': [r'path of exile 2', r'\bpoe ?2\b'],
     'exclude': r'cinematic|\bsong\b|soundtrack|trailer reaction'},
    {'id': 'gtav', 'name': 'Grand Theft Auto V', 'short': 'GTA V', 'why': 'Twitch #3 (84k avg) · Steam most played #16 · Steam weekly top sellers #14',
     'queries': ['GTA 5 gameplay', 'GTA V best moments', 'GTA 5 RP 2026'], 'match': [r'\bgta\b', r'grand theft auto'],
     'exclude': r'^(?!.*(?:gta\s*(?:5|v)\b|grand theft auto\s*(?:5|v)\b)).*(?:gta\s*(?:6|vi)\b|grand theft auto\s*(?:6|vi)\b)|gta\s*(?:6|vi)\b.*\bvs\.?\b|\bvs\.?\b.*gta\s*(?:6|vi)\b|compilation|thug life|best of 20\d\d|top \d+ |funny moments|best moments ever',
     'min_upload': '20250101'},
    {'id': 'gta6', 'name': 'Grand Theft Auto VI', 'short': 'GTA VI', 'why': 'Twitch #4 (64k avg)',
     'queries': ['GTA 6 gameplay', 'GTA VI best moments', 'GTA 6 highlights'], 'match': [r'gta ?(6|vi)\b', r'grand theft auto (6|vi)\b']},
    {'id': 'wow', 'name': 'World of Warcraft', 'short': 'WoW', 'why': 'Twitch #5 (63k avg)',
     'queries': ['World of Warcraft gameplay', 'World of Warcraft best moments 2026', 'World of Warcraft raid'], 'match': [r'world of warcraft', r'\bwow\b'],
     'exclude': r'wow!|\bwow\b (so|that|what)|mobile|cinematic',
     'min_upload': '20250601'},
    {'id': 'lol', 'name': 'League of Legends', 'short': 'LoL', 'why': 'Twitch #6 (62k avg)',
     'queries': ['League of Legends gameplay', 'League of Legends best plays 2026', 'League of Legends highlights'], 'match': [r'league of legends', r'\blol\b', r'\bworlds\b', r'\blck\b', r'faker'],
     'exclude': r'wild rift|music video|\bft\.|cinematic|\bsong\b|arcane'},
    {'id': 'fortnite', 'name': 'Fortnite', 'short': 'Fortnite', 'why': 'Twitch #7 (52k avg)',
     'queries': ['Fortnite gameplay', 'Fortnite best moments 2026', 'Fortnite chapter'], 'match': [r'fortnite'],
     'min_upload': '20250601'},
    {'id': 'cs2', 'name': 'Counter-Strike 2', 'short': 'CS2', 'why': 'Twitch #8 (50k avg; category "Counter-Strike") · Steam most played #1 · Steam weekly top sellers #3',
     'queries': ['Counter-Strike 2 highlights', 'CS2 best plays 2026', 'CS2 gameplay'], 'match': [r'counter[- ]?strike', r'\bcs2\b', r'\bcs ?go\b', r'\bcs\b']},
    {'id': 'valorant', 'name': 'VALORANT', 'short': 'VALORANT', 'why': 'Twitch #9 (46k avg)',
     'queries': ['Valorant highlights', 'Valorant best plays 2026', 'Valorant gameplay'], 'match': [r'valorant', r'\bvct\b']},
    {'id': 'dota2', 'name': 'Dota 2', 'short': 'Dota 2', 'why': 'Twitch #10 (41k avg) · Steam most played #3 · Steam weekly top sellers #5',
     'queries': ['Dota 2 highlights', 'Dota 2 best plays 2026', 'Dota 2 gameplay'], 'match': [r'\bdota\b']},
    {'id': 'robrun', 'name': 'ROB RUN', 'short': 'ROB RUN', 'why': 'Twitch #12 (36k avg) · Steam most played #5 · Steam weekly top sellers #7',
     'queries': ['ROB RUN gameplay', 'ROB RUN best moments', 'ROB RUN highlights'], 'match': [r'rob ?run']},
]
TRENDING_SOURCES = [
    {'name': 'TwitchTracker: most watched games on Twitch, last 7 days', 'url': 'https://twitchtracker.com/games', 'checked': '2026-12-21'},
    {'name': 'Steam Weekly Top Sellers (week of Dec 8-15, 2026)', 'url': 'https://store.steampowered.com/charts/topsellers/global/', 'checked': '2026-12-21'},
    {'name': 'Steam Most Played', 'url': 'https://store.steampowered.com/charts/mostplayed', 'checked': '2026-12-21'},
]

TWITCH_RE = re.compile(r'Twitch\s*#(\d+)', re.I)
STEAM_RE = re.compile(r'Steam(?: most played)?\s*#(\d+)', re.I)


def parse_ranks(game):
    """Pull numeric Twitch / Steam ranks from explicit fields or the 'why' text."""
    why = game.get('why') or ''
    tw = game.get('twitch_rank')
    if tw is None:
        m = TWITCH_RE.search(why)
        tw = int(m.group(1)) if m else None
    st = game.get('steam_rank')
    if st is None:
        m = STEAM_RE.search(why)
        st = int(m.group(1)) if m else None
    return tw, st


def sort_games(games):
    """List games by Twitch rank ascending; no Twitch rank goes last, then by Steam rank."""
    def key(g):
        tw, st = parse_ranks(g)
        return (tw if tw is not None else 10**9, st if st is not None else 10**9, (g.get('name') or '').lower())
    out = []
    for g in sorted(games, key=key):
        tw, st = parse_ranks(g)
        if tw is not None:
            g['twitch_rank'] = tw
        else:
            g.pop('twitch_rank', None)
        if st is not None:
            g['steam_rank'] = st
        else:
            g.pop('steam_rank', None)
        out.append(g)
    return out


SPAM = re.compile(r'(#shorts?\b|\bshorts?\b|free v-?bucks|v-?bucks generator|\bhack(s|ed)?\b|cheat(s|ing)?\b|aimbot|mod ?menu|giveaway|\bglitch\b.*\bmoney\b|money glitch|reupload|re-upload|\bnot mine\b|\bcredit to\b|\bsub ?4 ?sub\b|\bfree skins?\b|\bscam\b|\b(asmr)\b|\bunlock all\b|\bdownload (link|free)\b|\bapk\b|\bmobile\b.*\bdownload\b|\bfake\b)', re.I)
BAD_COMMENT = re.compile(r'((.)\2{5,}|like this comment|every like|for every like|\blikes? if\b|\binvest(ing)? in this\b|uninstall|\bcrap\b|f\*+|\bshit|\bfuck|https?://|www\.|\.com\b|\bsub(scribe)? to me\b|check (out )?my channel|\bmy channel\b|first!?$|\bwho.s (here|watching) in\b|telegram|whatsapp|\bcrypto\b|@\w+\s*$)', re.I)


def ydl(extra=None):
    o = {'quiet': True, 'no_warnings': True, 'skip_download': True, 'ignoreerrors': True, 'socket_timeout': 30}
    o.update(extra or {})
    return yt_dlp.YoutubeDL(o)


def flat(url):
    with ydl({'extract_flat': 'in_playlist'}) as y:
        return y.extract_info(url, download=False) or {}


def full(vid, comments=False):
    extra = {}
    if comments:
        extra = {'getcomments': True, 'extractor_args': {'youtube': {'comment_sort': ['top'], 'max_comments': ['40', '40', '0', '0']}}}
    for attempt in range(3):
        try:
            with ydl(extra) as y:
                info = y.extract_info('https://www.youtube.com/watch?v=' + vid, download=False)
            if info:
                return info
        except Exception as e:  # noqa
            print('  retry', vid, e, file=sys.stderr)
        time.sleep(2 + attempt * 3)
    return None


def iso(d):
    return f'{d[:4]}-{d[4:6]}-{d[6:]}' if d and len(d) == 8 else None


def age_days(d):
    try:
        return max(1, (dt.date.today() - dt.date(int(d[:4]), int(d[4:6]), int(d[6:]))).days)
    except Exception:
        return None


def score(v):
    """Rank by reach (views), approval (likes and like/view ratio), discussion and freshness."""
    views, likes = v.get('view_count') or 0, v.get('like_count') or 0
    if views <= 0:
        return -1
    ratio = likes / views if likes else 0
    age = age_days(v.get('upload_date') or '') or 3650
    s = math.log10(views + 1) * 1.0 + math.log10(likes + 1) * 1.2 + min(ratio, 0.12) * 25
    s += math.log10((v.get('comment_count') or 0) + 1) * 0.3
    s += 3.0 * math.exp(-age / 240)          # prefer the last few months; classics only if far stronger
    return round(s, 3)


def pick_comment(info):
    best = None
    owner = info.get('channel_id')
    for c in info.get('comments') or []:
        if c.get('parent') not in (None, 'root'):
            continue
        t = re.sub(r'\s+', ' ', (c.get('text') or '')).strip()
        if len(t) < 18 or len(t) > 220 or BAD_COMMENT.search(t):
            continue
        if c.get('author_id') == owner:
            continue
        if len(t.split()) < 4 or sum(ch.isalpha() for ch in t) < len(t) * 0.5:
            continue
        lk = c.get('like_count') or 0
        if best is None or lk > best['likes']:
            best = {'text': t, 'author': c.get('author') or '', 'likes': lk}
    if best and not best['likes']:
        best.pop('likes')
    return best


def video_record(info, with_comment=True):
    r = {'id': info['id'], 'title': info.get('title'), 'channel': info.get('channel') or info.get('uploader'),
         'channel_url': info.get('channel_url') or info.get('uploader_url'), 'channel_handle': info.get('uploader_id'),
         'views': info.get('view_count'), 'likes': info.get('like_count'), 'comments': info.get('comment_count'),
         'uploaded': iso(info.get('upload_date')), 'duration': info.get('duration'),
         'thumb': f"https://i.ytimg.com/vi/{info['id']}/hqdefault.jpg"}
    if with_comment:
        c = pick_comment(info)
        if c:
            r['top_comment'] = c
    return {k: v for k, v in r.items() if v not in (None, '')}


def is_ok_candidate(e, game):
    t = (e.get('title') or '')
    url = e.get('url') or ''
    if '/shorts/' in url or SPAM.search(t):
        return False
    d = e.get('duration')
    if d is not None and d < 120:          # skip Shorts and tiny clips
        return False
    if e.get('live_status') in ('is_live', 'is_upcoming'):
        return False
    if game.get('exclude') and re.search(game['exclude'], t, re.I):
        return False
    up = e.get('upload_date')
    if game.get('min_upload') and up and up < game['min_upload']:   # optional per-game freshness cutoff
        return False
    return any(re.search(p, t, re.I) for p in game['match'])


def curate(game):
    print('==', game['name'], flush=True)
    cands = {}
    for q in game['queries']:
        res = flat('ytsearch40:' + q)
        for e in res.get('entries') or []:
            if e and e.get('id') and is_ok_candidate(e, game):
                cands.setdefault(e['id'], e)
    pool = sorted(cands.values(), key=lambda e: -(e.get('view_count') or 0))[:30]
    with ThreadPoolExecutor(WORKERS) as ex:
        infos = [i for i in ex.map(lambda e: full(e['id']), pool) if i]
    good = []
    for i in infos:
        if game.get('min_upload') and (i.get('upload_date') or '99999999') < game['min_upload']:
            continue
        if game.get('exclude') and re.search(game['exclude'], i.get('title') or '', re.I):
            continue
        if (i.get('duration') or 0) < 120 or i.get('was_live') and (i.get('duration') or 0) > 6 * 3600:
            continue
        if SPAM.search(i.get('title') or '') or SPAM.search((i.get('description') or '')[:300]) and 'reupload' in (i.get('description') or '').lower():
            continue
        if not i.get('view_count') or (i.get('like_count') is not None and i['view_count'] > 5000 and i['like_count'] / i['view_count'] < 0.002):
            continue  # likes hidden-ish or suspiciously low approval
        i['_score'] = score(i)
        good.append(i)
    good.sort(key=lambda i: -i['_score'])
    chosen, per_ch = [], {}
    for i in good:
        ch = i.get('channel_id')
        if per_ch.get(ch, 0) >= 2:
            continue
        per_ch[ch] = per_ch.get(ch, 0) + 1
        chosen.append(i)
        if len(chosen) == PER_GAME:
            break
    with ThreadPoolExecutor(WORKERS) as ex:
        detailed = list(ex.map(lambda i: full(i['id'], comments=True) or i, chosen))
    out = []
    for i, d in zip(chosen, detailed):
        rec = video_record(d)
        rec['score'] = i['_score']
        out.append(rec)
    print('   ', len(cands), 'candidates ->', len(good), 'clean ->', len(out), 'picked', flush=True)
    g = {k: game[k] for k in ('id', 'name', 'short', 'why') if k in game}
    tw, st = parse_ranks(game)
    if tw is not None:
        g['twitch_rank'] = tw
    if st is not None:
        g['steam_rank'] = st
    g['queries'] = game['queries']
    g['videos'] = out
    return g


def channel():
    print('== featured channel', flush=True)
    res = flat(CHANNEL + '/videos')
    entries = [e for e in (res.get('entries') or []) if e and e.get('id')][:60]
    avatar = None
    for t in res.get('thumbnails') or []:
        if t.get('id') == 'avatar_uncropped' or (t.get('width') or 0) >= 176:
            avatar = t['url']
            break
    long_ones = [e for e in entries if (e.get('duration') or 0) > 60]   # skip Shorts
    latest = long_ones[:5]
    popular = [e for e in sorted(long_ones, key=lambda e: -(e.get('view_count') or 0)) if e not in latest][:5]
    ids = [e['id'] for e in latest + popular]
    with ThreadPoolExecutor(WORKERS) as ex:
        infos = [i for i in ex.map(lambda v: full(v, comments=True), ids) if i]
    vids = [video_record(i) for i in infos]
    subs = res.get('channel_follower_count')
    if subs is None:   # the flat channel listing sometimes omits it; take it from a video's metadata
        subs = next((i.get('channel_follower_count') for i in infos if i.get('channel_follower_count') is not None), None)
    for v in vids:
        v['tag'] = []
        if v['id'] in [e['id'] for e in latest]:
            v['tag'].append('latest')
        if v['id'] in [e['id'] for e in popular]:
            v['tag'].append('popular')
    return {
        'name': res.get('channel') or res.get('uploader'), 'handle': res.get('uploader_id'), 'url': CHANNEL,
        'channel_id': res.get('channel_id'), 'subscribers': subs,
        'avatar': avatar, 'description': (res.get('description') or '').strip().split('\n')[0][:160] or None,
        'videos': vids,
    }


def main():
    only = sys.argv[1:]
    data = {}
    if os.path.exists(OUT):
        with open(OUT) as f:
            data = json.load(f)
    if not only or 'channel' in only:
        data['channel'] = channel()
    old = {g['id']: g for g in data.get('games', [])}
    games = []
    # Always walk and write games in Twitch-rank order so the site list stays sorted.
    for game in sort_games(list(GAMES)):
        if only and game['id'] not in only and old.get(game['id']):
            kept = dict(old[game['id']])
            kept['why'] = game.get('why', kept.get('why'))
            tw, st = parse_ranks(game)
            if tw is not None:
                kept['twitch_rank'] = tw
            else:
                kept.pop('twitch_rank', None)
            if st is not None:
                kept['steam_rank'] = st
            else:
                kept.pop('steam_rank', None)
            games.append(kept)
            continue
        games.append(curate(game))
    data['games'] = sort_games(games)
    data['trending_sources'] = TRENDING_SOURCES
    data['generated'] = dt.datetime.now(dt.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
    data['method'] = ('yt-dlp search + metadata; Shorts (<2 min), live/upcoming, reuploads, spam and off-topic titles removed; '
                      'ranked by log(views), log(likes), like/view ratio, comment count and recency; max 2 videos per channel; '
                      'top comment = most-liked clean top-level comment from YouTube\'s "Top comments" sort.')
    with open(OUT, 'w') as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    print('wrote', OUT)


if __name__ == '__main__':
    main()
