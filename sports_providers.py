"""Adapters for the two optional feeds. Keep provider IDs and credentials separate."""
from datetime import datetime, timedelta, timezone
from functools import lru_cache
import re
import time
import unicodedata

import requests

FD = 'https://api.football-data.org/v4'
ODDS = 'https://api.the-odds-api.com/v4/sports'
ENV = {'football': 'API_FOOTBALL_KEY', 'fd': 'FOOTBALL_DATA_KEY', 'odds': 'ODDS_API_KEY'}
NAMES = {'football': 'API-Football', 'fd': 'Football-Data.org', 'odds': 'The Odds API'}
# Football-Data competition code -> API-Football competition ID and Odds API sport.
LEAGUES = {
    'PL': ('39', 'soccer_epl'), 'ELC': ('40', 'soccer_efl_champ'),
    'PD': ('140', 'soccer_spain_la_liga'), 'SA': ('135', 'soccer_italy_serie_a'),
    'BL1': ('78', 'soccer_germany_bundesliga'), 'FL1': ('61', 'soccer_france_ligue_one'),
    'PPL': ('94', 'soccer_portugal_primeira_liga'), 'DED': ('88', 'soccer_netherlands_eredivisie'),
    'BSA': ('71', 'soccer_brazil_campeonato'), 'CL': ('2', 'soccer_uefa_champs_league'),
    'WC': ('1', 'soccer_fifa_world_cup'), 'EC': ('4', 'soccer_uefa_european_championship'),
}
STATUS = {'SCHEDULED':'NS', 'TIMED':'NS', 'IN_PLAY':'LIVE', 'PAUSED':'HT',
          'FINISHED':'FT', 'SUSPENDED':'SUSP', 'POSTPONED':'PST', 'CANCELLED':'CANC',
          'AWARDED':'AWD', 'EXTRA_TIME':'ET', 'PENALTY_SHOOTOUT':'P'}


class FeedError(Exception):
    pass


class DateRequestError(FeedError):
    pass


def read(provider, key, path, **params):
    name = NAMES[provider]
    headers = {}
    if provider == 'fd':
        headers['X-Auth-Token'] = key
        url = FD + path
    else:
        params['apiKey'] = key
        url = ODDS + path
    try:
        response = requests.get(url, params=params, headers=headers, timeout=(4, 12), allow_redirects=False)
        if provider == 'fd' and response.status_code == 400:
            try:
                reason = response.json().get('message')
            except (ValueError, AttributeError):
                reason = None
            if not isinstance(reason, str) or not reason.strip():
                reason = 'Request rejected. Check date filters and subscription access.'
            reason = ' '.join(reason.replace(key, '[redacted]').split())[:180]
            raise DateRequestError(f'{name} HTTP 400 ({params.get("dateFrom", "matches")}): {reason}')
        if response.status_code != 200:
            hint = {401:'check key or credits', 403:'check plan and access',
                    429:'request limit reached', 404:'market unavailable'}.get(response.status_code, 'try later')
            raise FeedError(f'{name} HTTP {response.status_code}: {hint}.')
        data = response.json()
        if provider == 'fd':
            data = data['matches']
        if not isinstance(data, list):
            raise ValueError
        return data
    except (requests.RequestException, ValueError, TypeError, KeyError):
        # Requests exceptions can contain a URL with the Odds API key.
        raise FeedError(f'{name} unavailable or returned invalid data.') from None


def verify(provider, key):
    try:
        read(provider, key, '/matches' if provider == 'fd' else '/')
    except FeedError as exc:
        return str(exc)


def fixtures(key, day, zone):
    # EAT midnight is on the previous UTC date. Restrict the response locally too.
    previous = day - timedelta(days=1)
    try:
        games = read('fd', key, '/matches', dateFrom=previous.isoformat(),
                     dateTo=(day+timedelta(days=1)).isoformat())
    except DateRequestError:
        # A local day spans two UTC dates. Only publish a complete snapshot.
        games = read('fd', key, '/matches', dateFrom=day.isoformat(), dateTo=(day+timedelta(days=1)).isoformat())
        games += read('fd', key, '/matches', dateFrom=previous.isoformat(), dateTo=day.isoformat())
        games = list({game['id']: game for game in games}.values())
    result = []
    for game in games:
        start = datetime.fromisoformat(game['utcDate'].replace('Z','+00:00'))
        if not start.tzinfo:
            raise ValueError
        if start.astimezone(zone).date() != day:
            continue
        league = game['competition']
        code = league.get('code')
        if code not in LEAGUES:
            continue
        home, away = game['homeTeam'], game['awayTeam']
        if not home.get('id') or not away.get('id'):
            continue  # knockout slots awaiting qualification
        state = game['status']
        score = game['score']
        goals = score.get('regularTime') if score.get('duration') in ('EXTRA_TIME','PENALTY_SHOOTOUT') else score['fullTime']
        result.append(dict(fixture=dict(id=game['id'], date=game['utcDate'],
                           status=dict(short=STATUS.get(state,'UNK'), long=state.replace('_',' ').title())),
                           league=dict(id=league['id'], name=league['name'], country=game['area']['name']),
                           teams=dict(home=home,away=away), goals=goals or {'home':None,'away':None},
                           fd_code=code))
    return result


def team(value):
    name = unicodedata.normalize('NFKD', value.casefold())
    name = ''.join(c for c in name if not unicodedata.combining(c))
    words = re.findall('[a-z0-9]+', name)
    clean = ' '.join(w for w in words if w not in {'fc','afc','cf','ac','sc','fk','club','calcio','sv','vfl'})

    return {'tottenham hotspur':'tottenham', 'wolverhampton wanderers':'wolves',
            'brighton hove albion':'brighton', 'brighton and hove albion':'brighton',
            'newcastle united':'newcastle', 'west ham united':'west ham',
            'manchester utd':'manchester united', 'man utd':'manchester united',
            'internazionale milano':'inter', 'inter milan':'inter',
            'paris saint germain':'psg', 'bayern munchen':'bayern munich'}.get(clean, clean)


@lru_cache(maxsize=32)
def market_page(key, sport, bucket):
    return read('odds', key, '/' + sport + '/odds', regions='uk', markets='h2h,totals', oddsFormat='decimal')


def prices(key, sport, match):
    events = market_page(key, sport, int(time.monotonic() // 300))
    kickoff = datetime.fromisoformat(match['kickoff'])
    names = (team(match['home_name']), team(match['away_name']))
    hits = [e for e in events if all(names) and (team(e['home_team']), team(e['away_team'])) == names
            and datetime.fromisoformat(e['commence_time'].replace('Z','+00:00')) == kickoff]
    if len(hits) != 1:
        return []
    return event_prices(hits[0], match['id'])


def event_prices(event, fixture_id):
    labels = {event['home_team']:'Home', event['away_team']:'Away', 'Draw':'Draw'}
    books = []
    for book in event['bookmakers']:
        bets = []
        for market in book['markets']:
            if market['key'] == 'h2h':
                bets.append(dict(name='1x2',values=[dict(value=labels[o['name']],odd=o['price'])
                            for o in market['outcomes'] if o['name'] in labels]))
            elif market['key'] == 'totals':
                bets.append(dict(name='Over/Under',values=[dict(value=f"{o['name']} {o['point']}",odd=o['price'])
                            for o in market['outcomes']]))
        books.append(dict(id=book['key'],name=book['title'],bets=bets))
    return [dict(fixture=dict(id=fixture_id),bookmakers=books)]


def international_leagues(key):
    return {sport['key']: sport['title'] for sport in read('odds', key, '/')
            if sport.get('active') and not sport.get('has_outrights')
            and re.fullmatch(r'soccer_[a-z0-9_]+', sport['key'])}


@lru_cache(maxsize=8)
def schedule_leagues(key, bucket):
    return international_leagues(key)


def international_events(key, sport, day, zone, now, schedule=False):
    if schedule:
        midnight = datetime.combine(day, datetime.min.time(), zone).astimezone(timezone.utc)
        events = read('odds', key, '/' + sport + '/events',
                      commenceTimeFrom=midnight.strftime('%Y-%m-%dT%H:%M:%SZ'),
                      commenceTimeTo=(midnight+timedelta(days=1, seconds=-1)).strftime('%Y-%m-%dT%H:%M:%SZ'))
    else:
        events = market_page(key, sport, int(time.monotonic() // 300))
    for event in events:
        start = datetime.fromisoformat(event['commence_time'].replace('Z', '+00:00'))
        if (not schedule and start <= now) or start.astimezone(zone).date() != day:
            continue
        if event['sport_key'] != sport or not re.fullmatch('[a-zA-Z0-9-]+', event['id']):
            raise ValueError('Unexpected event')
        yield event, start.astimezone(timezone.utc).isoformat()
