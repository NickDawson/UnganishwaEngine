"""Read-only decimal market comparisons from API-Football pre-match odds."""
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation
import json
import re
import sports_providers as feeds

from flask import abort, redirect, render_template, request, url_for

MARKETS = {'1x2': ('1X2', ['Home', 'Draw', 'Away']),
           'totals': ('Over / Under', ['Over', 'Under']),
           'btts': ('Both teams to score (BTTS)', ['Yes', 'No']),
           'double': ('Double Chance', ['1X', '12', 'X2'])}
TYPES = {'match winner':'1x2', '1x2':'1x2', 'goals over/under':'totals', 'over/under':'totals',
         'both teams score':'btts', 'both teams to score':'btts', 'double chance':'double'}
DOUBLE = {'home/draw':'1X', 'draw/home':'1X', 'home/away':'12', 'away/home':'12',
          'draw/away':'X2', 'away/draw':'X2', '1x':'1X', '12':'12', 'x2':'X2'}


def parse_odds(records, key):
    books = {}
    for record in records:
        if str(record['fixture']['id']) != key:
            raise ValueError('Fixture mismatch')
        stamp = record.get('update')
        if stamp:
            stamp = datetime.fromisoformat(stamp.replace('Z','+00:00'))
            if not stamp.tzinfo:
                raise ValueError('Missing provider timezone')
        for book in record['bookmakers']:
            if not isinstance(book['name'], str) or not book['name'].strip():
                raise ValueError('Invalid bookmaker')
            for bet in book['bets']:
                market = TYPES.get(bet['name'].strip().casefold())
                if not market:
                    continue
                for entry in bet['values']:
                    value = entry['value'].strip()
                    line = ''
                    if market == 'totals':
                        match = re.fullmatch(r'(Over|Under)\s+(\d{1,2}(?:\.\d{1,2})?)',value,re.I)
                        if not match:
                            continue
                        value = match[1].title()
                        line = format(Decimal(match[2]).normalize(), 'f')
                    elif market == 'double':
                        value = DOUBLE.get(value.replace(' ','').lower())
                    else:
                        value = value.title()
                    if value not in MARKETS[market][1] or entry.get('odd') is None:
                        continue
                    raw = str(entry['odd'])
                    if not re.fullmatch(r'\d{1,7}(?:\.\d{1,6})?',raw) or Decimal(raw) <= 1:
                        continue
                    saved = books.setdefault(str(book['id']), dict(name=book['name'], markets={},
                                              updated=stamp.isoformat() if stamp else None))
                    saved['markets'].setdefault(market,{}).setdefault(line,{})[value] = raw
    return sorted(books.values(), key=lambda b:b['name'].casefold())


def register_odds(bp, room, zone, fetch, sync_error, positive, get_key):
    sql = room.sql
    with room.db() as db:
        if room.postgres:
            sql(db,'SELECT pg_advisory_xact_lock(916703)')
        sql(db, """CREATE TABLE IF NOT EXISTS football_odds (
            fixture_id TEXT PRIMARY KEY REFERENCES football_fixtures(id),
            home TEXT NOT NULL, away TEXT NOT NULL, kickoff TEXT NOT NULL,
            updated TEXT NOT NULL, payload TEXT NOT NULL)""")

    def load_odds(match):
        key = match['id']
        token = get_key('odds')
        fd = key.startswith(('fd:', 'od:'))
        sport = None
        if key.startswith('od:'):
            sport = key.split(':')[1]
        elif fd:
            sport = feeds.LEAGUES[key.split(':')[1]][1]
        elif token:
            with room.db() as db:
                league = sql(db, '''SELECT i.external_id FROM football_ids i JOIN football_fixtures f
                             ON f.competition=i.entity_id WHERE f.id=?''', (key,)).fetchone()
            if league:
                sport = next((name for external,name in feeds.LEAGUES.values()
                              if external == league['external_id']), None)
        books = []
        if token and sport:
            try:
                books = parse_odds(feeds.prices(token, sport, match), key)
                stamp = datetime.now(timezone.utc).isoformat()
            except feeds.FeedError as exc:
                if fd or not get_key():
                    raise sync_error(str(exc)) from None
            except (KeyError, AttributeError, ValueError, TypeError, InvalidOperation):
                raise sync_error('Unexpected data from The Odds API.') from None
        if not books and not fd and get_key():
            records, stamp = fetch('/odds',{'fixture':key})
            books = parse_odds(records,key)
        elif not token and fd:
            raise sync_error('Connect The Odds API in Sports settings to estimate this match.')
        if not books:
            raise sync_error('No supported markets returned. Any earlier snapshot is shown below.')
        if datetime.now(timezone.utc) >= datetime.fromisoformat(match['kickoff']):
            raise sync_error('Kickoff reached. The previous snapshot was retained.')
        with room.db() as db:
            save_odds(sql, db, match, stamp, books)

    @bp.route('/odds',methods=['GET','POST'])
    def odds():
        try:
            day = date.fromisoformat(request.args.get('day',datetime.now(zone).date().isoformat()))
        except ValueError:
            abort(400)
        now = datetime.now(timezone.utc)
        with room.db() as db:
            matches = sql(db, """SELECT f.id,f.code,f.kickoff,f.home,f.away,c.name AS league,
                      h.name AS home_name,v.name AS away_name,o.updated,o.payload
                      FROM football_fixtures f JOIN sports_entities h ON h.id=f.home
                      JOIN sports_entities v ON v.id=f.away JOIN sports_entities c ON c.id=f.competition
                      JOIN football_sync s ON s.day=f.day AND s.updated=f.updated
                      LEFT JOIN football_odds o ON o.fixture_id=f.id AND o.home=f.home
                          AND o.away=f.away AND o.kickoff=f.kickoff
                      WHERE f.day=? ORDER BY f.kickoff,f.id""",(day.isoformat(),)).fetchall()
        key = request.args.get('fixture')
        match = next((m for m in matches if m['id']==key),None) if key else None
        if not key and matches:
            match = next((m for m in matches if m['code']=='NS' and m['kickoff']>now.isoformat()),matches[0])
        eligible = match and match['code']=='NS' and datetime.fromisoformat(match['kickoff'])>now
        error = None
        if request.method=='POST':
            if not eligible or not key or request.form.get('fixture')!=key:
                abort(400)
            try:
                load_odds(match)
                return redirect(url_for('sports.odds', day=day.isoformat(),fixture=key))
            except sync_error as exc:
                error = str(exc)
            except (KeyError,AttributeError,ValueError,TypeError,InvalidOperation):
                error = 'Unexpected odds response. Any earlier snapshot was retained.'
        with room.db() as db:
            usage = sql(db,'SELECT calls FROM football_usage WHERE day=?',(now.date().isoformat(),)).fetchone()
        books = json.loads(match['payload']) if match and match['payload'] else []
        lines = sorted({line for b in books for line in b['markets'].get('totals',{})}, key=Decimal)
        return render_template('football_odds.html', matches=matches, match=match, day=day.isoformat(),
                               eligible=eligible, books=books, lines=lines, markets=MARKETS, error=error,
                               configured=bool(get_key('odds') or (get_key() and not (match and match['id'].startswith(('fd:', 'od:'))))), alternative=bool(get_key('odds')), used=usage['calls'] if usage else 0,
                               limit=positive('FOOTBALL_DAILY_LIMIT',90))

    return load_odds


def save_odds(sql, db, match, stamp, books):
    sql(db, """INSERT INTO football_odds VALUES (?,?,?,?,?,?)
        ON CONFLICT(fixture_id) DO UPDATE SET home=excluded.home,away=excluded.away,
        kickoff=excluded.kickoff,updated=excluded.updated,payload=excluded.payload
        WHERE football_odds.updated<=excluded.updated""",
        (match['id'],match['home'],match['away'],match['kickoff'],stamp,json.dumps(books)))
