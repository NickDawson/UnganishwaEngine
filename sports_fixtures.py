"""Admin-only API-Football daily snapshots. Browser reads never spend provider quota."""
from datetime import date, datetime, timedelta, timezone
import json
import hashlib
import os
import secrets
import time

import click
import requests
import sports_providers as feeds
from flask import abort, flash, has_request_context, redirect, render_template, request, url_for

from sports_directory import clean, normalize
from football_statistics import register_stats
from sports_settings import register_settings
from football_squads import register_squads
from sports_daily import register_daily
from football_odds import register_odds, parse_odds, save_odds

ENDPOINT = 'https://v3.football.api-sports.io/fixtures'
DOMESTIC = {'tanzania': ('ligi kuu bara', 'premier league'), 'kenya': ('fkf premier league', 'premier league'),
            'uganda': ('premier league',), 'england': ('premier league',), 'spain': ('la liga',),
            'italy': ('serie a',), 'germany': ('bundesliga',), 'france': ('ligue 1',)}
INTERNATIONAL = {'caf champions league', 'caf confederation cup', 'africa cup of nations',
                 'africa cup of nations - qualification', 'uefa champions league'}
GROUPS = ('All', 'Live', 'Upcoming', 'Finished', 'Other')


def group(code):
    if code in ('1H','HT','2H','ET','BT','P','LIVE'):
        return 'Live'
    if code in ('FT','AET','PEN','AWD','WO'):
        return 'Finished'
    if code in ('NS','TBD'):
        return 'Upcoming'
    return 'Other'


def positive(key, default):
    value = os.getenv(key, '').strip()
    return int(value) if value.isascii() and value.isdigit() and 0 < len(value) <= 7 and int(value) else default


EPL_ID = '39'


def included(league):
    if str(league['id']) == EPL_ID:
        return True
    ids = os.getenv('FOOTBALL_LEAGUE_IDS','').strip()
    if ids:
        return str(league['id']) in {v.strip() for v in ids.split(',')}
    name = normalize(league['name'])
    return name in INTERNATIONAL or name in DOMESTIC.get(normalize(league['country']), ())


class SyncError(Exception):
    pass


def provider_id(value):
    if type(value) is not int or value <= 0:
        raise ValueError('Invalid provider ID')
    return str(value)


def register_fixtures(app, bp, room, zone, preview):
    sql = room.sql

    def lock(db):
        sql(db, 'SELECT pg_advisory_xact_lock(916703)' if room.postgres else 'BEGIN IMMEDIATE')

    with room.db() as db:
        lock(db)
        sql(db, """CREATE TABLE IF NOT EXISTS football_ids (
            kind TEXT NOT NULL, external_id TEXT NOT NULL, entity_id TEXT NOT NULL UNIQUE REFERENCES sports_entities(id),
            PRIMARY KEY(kind,external_id))""")
        sql(db, """CREATE TABLE IF NOT EXISTS football_fixtures (
            id TEXT PRIMARY KEY, day TEXT NOT NULL, kickoff TEXT NOT NULL,
            competition TEXT NOT NULL REFERENCES sports_entities(id),
            home TEXT NOT NULL REFERENCES sports_entities(id), away TEXT NOT NULL REFERENCES sports_entities(id),
            code TEXT NOT NULL, description TEXT NOT NULL, elapsed INTEGER,
            home_goals INTEGER, away_goals INTEGER, updated TEXT NOT NULL)""")
        sql(db, 'CREATE INDEX IF NOT EXISTS fixture_history ON football_fixtures(competition,code,kickoff)')
        sql(db, 'CREATE INDEX IF NOT EXISTS football_day ON football_fixtures(day,kickoff)')
        sql(db, 'CREATE TABLE IF NOT EXISTS football_usage (day TEXT PRIMARY KEY, calls INTEGER NOT NULL)')
        sql(db, 'CREATE TABLE IF NOT EXISTS football_sync (day TEXT PRIMARY KEY, updated TEXT NOT NULL)')

    def entity(db, kind, item, region, prefix=''):
        external = prefix + (item['id'] if prefix == 'od:' else provider_id(item['id']))
        mapped = sql(db, 'SELECT entity_id FROM football_ids WHERE kind=? AND external_id=?',
                     (kind,external)).fetchone()
        if mapped:
            return mapped['entity_id']
        name = clean(item['name'])
        # A competition's country is not necessarily a club's home country.
        candidates = sql(db, """SELECT e.* FROM sports_entities e WHERE e.kind=? AND sport_key='football'
                         AND region_key=? AND e.archived=0 AND NOT EXISTS
                         (SELECT 1 FROM football_ids f WHERE f.entity_id=e.id)""", (kind,normalize(region)))
        matches = [r['id'] for r in candidates if normalize(name) in
                   {r['name_key'], *(normalize(v) for v in json.loads(r['aliases']))}]
        if len(matches) == 1:
            key = matches[0]
        else:
            key = secrets.token_hex(16)
            if sql(db, """SELECT id FROM sports_entities WHERE kind=? AND name_key=? AND
                        region_key=? AND sport_key='football'""", (kind,normalize(name),normalize(region))).fetchone():
                region = f'Unverified #{external}'
            sql(db, """INSERT INTO sports_entities
                (id,kind,name,region,sport,name_key,region_key,sport_key,aliases,archived)
                VALUES (?,?,?,?,'Football',?,?,'football','[]',0)""",
                (key,kind,name,region,normalize(name),normalize(region)))
        sql(db, 'INSERT INTO football_ids VALUES (?,?,?)', (kind,external,key))
        return key

    def store(db, item, day, updated):
        fixture, league = item['fixture'], item['league']
        kickoff = datetime.fromisoformat(fixture['date'].replace('Z','+00:00'))
        if not kickoff.tzinfo or kickoff.astimezone(zone).date() != day:
            raise ValueError('Wrong date')
        status = fixture['status']
        region = clean(league['country'])
        code = item.get('fd_code')
        prefix = 'od:' if item.get('sport') else 'fd:' if code else ''
        competition = entity(db, 'competitions', league, region, prefix)
        if normalize(region) in ('world','africa','europe') or normalize(league['name']) in INTERNATIONAL:
            region = 'Unverified'
        home, away = [entity(db, 'teams', item['teams'][side], region, prefix) for side in ('home','away')]
        if home == away:
            raise ValueError('Duplicate team')
        for team in (home,away):
            sql(db, 'INSERT INTO sports_memberships VALUES (?,?) ON CONFLICT DO NOTHING', (team,competition))
        fixture_id = (f"od:{item['sport']}:{fixture['id']}" if item.get('sport')
                      else provider_id(fixture['id']))
        if code:
            fixture_id = f'fd:{code}:{fixture_id}'
        numbers = [status.get('elapsed'), item['goals']['home'], item['goals']['away']]
        if any(v is not None and (type(v) is not int or not 0 <= v <= 999) for v in numbers):
            raise ValueError('Invalid match statistics')
        sql(db, """INSERT INTO football_fixtures
            (id,day,kickoff,competition,home,away,code,description,elapsed,home_goals,away_goals,updated)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET
            day=excluded.day,kickoff=excluded.kickoff,competition=excluded.competition,
            home=excluded.home,away=excluded.away,code=excluded.code,description=excluded.description,
            elapsed=excluded.elapsed,home_goals=excluded.home_goals,away_goals=excluded.away_goals,
            updated=excluded.updated WHERE football_fixtures.updated<=excluded.updated""",
            (fixture_id, day.isoformat(), kickoff.astimezone(timezone.utc).isoformat(),
             competition, home, away, clean(status['short'],12), clean(status['long']), *numbers, updated))

        return fixture_id

    get_key = register_settings(bp, room)

    def fetch_page(path, params, key):
        if not key:
            raise SyncError('Connect API-Football in Sports Intelligence → Settings.')
        now = datetime.now(timezone.utc)
        with room.db() as db:
            used = sql(db, """INSERT INTO football_usage(day,calls) VALUES (?,1)
                ON CONFLICT(day) DO UPDATE SET calls=football_usage.calls+1 WHERE football_usage.calls<?""",
                (now.date().isoformat(), positive('FOOTBALL_DAILY_LIMIT', 90))).rowcount
            if not used:
                raise SyncError('Local daily request limit reached. The counter resets at 00:00 UTC.')
        try:
            endpoint = 'https://v3.football.api-sports.io/odds' if path == '/odds' else ENDPOINT + path
            response = requests.get(endpoint, params=params,
                                    headers={'x-apisports-key':key}, timeout=(4,25), allow_redirects=False)
            if response.status_code != 200:
                raise SyncError(f'API-Football returned HTTP {response.status_code}. Check access and quota.')
            data = response.json()
            paging = data.get('paging',{})
            pages = paging.get('total',1)
            errors = data.get('errors')
            if isinstance(errors, dict) and errors.get('access'):
                if 'suspend' in str(errors['access']).lower():
                    raise SyncError('Account suspended. Check the API-Football dashboard.')
                raise SyncError('Access denied. Check account status and API key.')
            if isinstance(errors, dict) and errors.get('plan'):
                raise SyncError('Provider declined this request under your API-Football plan. Check date and season access.')
            if isinstance(errors, dict) and ('rateLimit' in errors or 'requests' in errors):
                raise SyncError('API-Football request limit reached. Check your provider quota before retrying.')
            if (data.get('errors') or type(pages) is not int or not 0 <= pages <= (10 if path=='/odds' else 1)
                    or paging.get('current',1) != params.get('page',1)):
                raise SyncError('Provider declined or returned an incomplete request. Check plan and season access.')
            rows = data['response']
            if not isinstance(rows,list) or len(rows) != data.get('results'):
                raise ValueError('Invalid results')
            return rows, now.isoformat(), pages
        except requests.RequestException:
            raise SyncError('Could not reach API-Football. Previous data was retained.') from None
        except (ValueError,KeyError,AttributeError,TypeError,OverflowError):
            raise SyncError('Unexpected football data. Previous data was retained.') from None

    def fetch(path, params):
        if str(params.get('fixture','')).startswith(('fd:', 'od:')):
            raise SyncError('This feature requires an API-Football fixture.')
        key = get_key()
        rows, stamp, pages = fetch_page(path,params,key)
        for page in range(2,pages+1):
            more, _, total = fetch_page(path,dict(params,page=page),key)
            if total != pages or not more:
                raise SyncError('Incomplete response. Previous data was retained.')
            rows.extend(more)
        return rows, stamp

    load_odds = register_odds(bp, room, zone, fetch, SyncError, positive, get_key)
    sync_followed = register_stats(bp, room, fetch, SyncError, positive, get_key)

    def identity(kickoff, home, away):
        return kickoff, feeds.team(home), feeds.team(away)

    def current_games(db, day):
        return sql(db, """SELECT f.*,h.name AS home_name,a.name AS away_name
            FROM football_fixtures f JOIN football_sync s ON s.day=f.day AND s.updated=f.updated
            JOIN sports_entities h ON h.id=f.home JOIN sports_entities a ON a.id=f.away
            WHERE f.day=?""", (day,)).fetchall()

    def international(day, sport, schedule=False):
        token = get_key('odds')
        if not token:
            raise SyncError('Connect The Odds API in Sports settings.')
        try:
            leagues = (feeds.schedule_leagues(token, int(time.monotonic() // 600))
                       if schedule else feeds.international_leagues(token))
            if not sport:
                return leagues
            if sport not in leagues:
                raise SyncError('Choose an active football league.')
            now = datetime.now(timezone.utc)
            events = list(feeds.international_events(token, sport, day, zone, now, schedule))
            if schedule and not events:
                return 0
            if not events:
                raise SyncError(f'No upcoming games offered for {leagues[sport]} on {day} EAT.')
            stamp = now.isoformat()
            with room.db() as db:
                lock(db)
                sql(db, 'INSERT INTO football_sync VALUES (?,?) ON CONFLICT DO NOTHING',
                    (day.isoformat(),stamp))
                snapshot = sql(db,'SELECT updated FROM football_sync WHERE day=?',
                               (day.isoformat(),)).fetchone()['updated']
                existing = {identity(r['kickoff'],r['home_name'],r['away_name']):r
                            for r in current_games(db, day.isoformat())}
                for event, kickoff in events:
                    match = existing.get(identity(kickoff,event['home_team'],event['away_team']))
                    if not match or match['id'].startswith('od:'):
                        teams = {}
                        for side in ('home','away'):
                            name = clean(event[side+'_team'])
                            uid = hashlib.sha256((sport+'|'+normalize(name)).encode()).hexdigest()[:24]
                            teams[side] = dict(id=uid,name=name)
                        item = dict(sport=sport,teams=teams,goals=dict(home=None,away=None),
                            league=dict(id=sport,name=leagues[sport],country='International'),
                            fixture=dict(id=event['id'],date=kickoff,status=(
                                dict(short='NS',long='Not started') if kickoff > stamp
                                else dict(short='UNK',long='Kickoff passed, status unconfirmed'))))
                        key = store(db,item,day,snapshot)
                        match = sql(db,'SELECT * FROM football_fixtures WHERE id=?',(key,)).fetchone()
                    if schedule:
                        continue
                    books = parse_odds(feeds.event_prices(event,match['id']),match['id'])
                    if books:
                        save_odds(sql,db,match,stamp,books)
            if schedule:
                return len(events)
            return f'{leagues[sport]} · {len(events)} upcoming matches on {day} EAT.'
        except feeds.FeedError as exc:
            raise SyncError(str(exc)) from None
        except (ValueError,KeyError,TypeError,AttributeError):
            raise SyncError('Unexpected international match data. Check the league and date.') from None

    def sync(day, check_epl=False):
        params = {'date':day.isoformat(),'timezone':'Africa/Dar_es_Salaam'}
        updated = datetime.now(timezone.utc).isoformat()
        selected = []
        errors = []
        succeeded = False
        fd_key = get_key('fd')
        try:
            if fd_key:
                try:
                    selected = feeds.fixtures(fd_key, day, zone)
                    succeeded = True
                except feeds.FeedError as exc:
                    errors.append(str(exc))
            covered = {feeds.LEAGUES[r['fd_code']][0] for r in selected}
            if get_key() or not fd_key:
                try:
                    rows, _ = fetch('', params)
                    primary = [r for r in rows if included(r['league'])
                               and str(r['league']['id']) not in covered]
                    if check_epl and EPL_ID not in covered and not any(
                            str(r['league']['id']) == EPL_ID for r in primary):
                        season = day.year if day.month >= 7 else day.year - 1
                        extra, _ = fetch('', dict(params, league=EPL_ID, season=season))
                        primary.extend(r for r in extra if str(r['league']['id']) == EPL_ID)
                    selected.extend(primary)
                    succeeded = True
                except SyncError as exc:
                    errors.append('API-Football: ' + str(exc))
            if not succeeded or (errors and not selected):
                raise SyncError(' '.join(errors))
            if errors:
                app.logger.warning('Partial fixture sync: %s', ' '.join(errors))
                if has_request_context() and request.endpoint in ('sports.fixtures', 'sports.scores'):
                    category = 'fixture-sync' if request.endpoint == 'sports.fixtures' else 'score-error'
                    flash('Partial sync. ' + ' '.join(errors), category)
            with room.db() as db:
                lock(db)
                # A normal refresh must not hide manually imported international games.
                extras = [r for r in current_games(db, day.isoformat())
                          if r['id'].startswith('od:') and r['kickoff'] > updated]
                seen = {}
                for row in selected:
                    stored_id = store(db,row,day,updated)
                    if extras:
                        start = datetime.fromisoformat(row['fixture']['date'].replace('Z','+00:00'))
                        seen[identity(start.astimezone(timezone.utc).isoformat(),
                                      row['teams']['home']['name'],row['teams']['away']['name'])] = stored_id
                for game in extras:
                    replacement = seen.get(identity(game['kickoff'],game['home_name'],game['away_name']))
                    if replacement:
                        prices = sql(db,'SELECT * FROM football_odds WHERE fixture_id=? AND kickoff=?',
                                     (game['id'],game['kickoff'])).fetchone()
                        if prices:
                            match = sql(db,'SELECT * FROM football_fixtures WHERE id=?',(replacement,)).fetchone()
                            save_odds(sql,db,match,prices['updated'],json.loads(prices['payload']))
                    else:
                        sql(db,'UPDATE football_fixtures SET updated=? WHERE id=? AND updated=?',
                            (updated,game['id'],game['updated']))
                sql(db, """INSERT INTO football_sync VALUES (?,?) ON CONFLICT(day)
                    DO UPDATE SET updated=excluded.updated WHERE football_sync.updated<=excluded.updated""",
                    (day.isoformat(),updated))
            if check_epl and EPL_ID not in covered and not any(str(r['league']['id']) == EPL_ID for r in selected):
                flash(f'0 EPL matches for {day} from connected providers.', 'fixture-sync')
            return len(selected)
        except (ValueError,KeyError,AttributeError,TypeError,OverflowError):
            raise SyncError('Unexpected football data. Previous data was retained.') from None

    load_squad = register_squads(room, fetch, SyncError)
    def connected():
        return bool(get_key('fd') or get_key())

    run_daily = register_daily(app, bp, room, zone, preview, sync, SyncError, connected, load_odds, load_squad, get_key, international)

    @bp.route('/fixtures', methods=['GET','POST'])
    def fixtures():
        today = datetime.now(zone).date()
        try:
            day = date.fromisoformat(request.form.get('day', request.args.get('day',today.isoformat())))
            dates = [(day+timedelta(days=n)).isoformat() for n in (-1,1)]
        except (ValueError,OverflowError):
            abort(400)
        selected = request.args.get('status','All')
        competition = request.form.get('competition', request.args.get('competition',''))
        if selected not in GROUPS:
            abort(400)
        error = None
        if request.method == 'POST':
            try:
                selected = "All"
                count = sync(day, check_epl=competition == "epl")
                if competition == "epl":
                    flash(f'Sync saved {count} fixtures across all competitions for {day}.', 'fixture-sync')
                return redirect(url_for('sports.fixtures',day=day.isoformat(),status=selected,competition=competition))
            except SyncError as exc:
                error = str(exc)
        with room.db() as db:
            epl = sql(db, "SELECT entity_id FROM football_ids WHERE kind='competitions' AND external_id=?",
                      (EPL_ID,)).fetchone()
            snapshot = sql(db,'SELECT updated FROM football_sync WHERE day=?',(day.isoformat(),)).fetchone()
            usage = sql(db,'SELECT calls FROM football_usage WHERE day=?',
                        (datetime.now(timezone.utc).date().isoformat(),)).fetchone()
            rows = sql(db, """SELECT f.*,c.name AS league,c.region,h.name AS home_name,v.name AS away_name
                       FROM football_fixtures f JOIN sports_entities c ON f.competition=c.id
                       JOIN sports_entities h ON f.home=h.id JOIN sports_entities v ON f.away=v.id
                       JOIN football_sync s ON f.day=s.day AND f.updated=s.updated
                       WHERE f.day=? ORDER BY c.region,c.name,f.kickoff,f.id""", (day.isoformat(),)).fetchall()
        leagues = {r['competition']:r['region']+' · '+r['league'] for r in rows}
        epl_key = epl['entity_id'] if epl else None
        epl_keys = {r['competition'] for r in rows if r['id'].startswith(('fd:PL:', 'od:soccer_epl:'))}
        if epl_key:
            epl_keys.add(epl_key)
        for league_key in epl_keys:
            leagues.pop(league_key, None)
        leagues['epl'] = 'England · Premier League (EPL)'
        if competition in epl_keys:
            competition = 'epl'
        if competition == 'epl':
            rows = [r for r in rows if r['competition'] in epl_keys]
        elif competition:
            rows = [r for r in rows if r['competition']==competition]
        counts = {k:sum(group(r['code'])==k for r in rows) for k in GROUPS}
        counts['All'] = len(rows)
        games = [dict(r, category=group(r['code'])) for r in rows
                 if selected=='All' or group(r['code'])==selected]
        return render_template('sports_fixtures.html', games=games, counts=counts, selected=selected,
                               leagues=leagues, competition=competition, day=day.isoformat(), dates=dates,
                               today=today.isoformat(), snapshot=snapshot, used=usage['calls'] if usage else 0,
                               limit=positive('FOOTBALL_DAILY_LIMIT',90), error=error,
                               configured=connected(), fd=bool(get_key('fd')))

    @app.cli.command('sports-fixtures')
    @click.option('--day', type=click.DateTime(formats=['%Y-%m-%d']))
    @click.option('--watch', is_flag=True)
    def collect(day, watch):
        """Import a day once or follow today's fixtures with a daily request budget."""
        if day and watch:
            raise click.UsageError('Use either --day or --watch.')
        if not watch and not connected():
            raise click.ClickException('Connect API-Football or Football-Data.org in Sports settings.')
        previous = None
        while True:
            if watch and not connected():
                try:
                    click.echo(run_daily())
                except Exception:
                    app.logger.exception('Could not check saved fixtures for the daily image.')
                time.sleep(60)
                continue
            current = day.date() if day else datetime.now(zone).date()
            days = [current]
            if watch:
                # Late kickoffs can finish on the following EAT day.
                yesterday = current - timedelta(days=1)
                if previous != current or datetime.now(zone).hour < 3:
                    days.append(yesterday)
                if previous != current:
                    days.append(current+timedelta(days=1))
                previous = current
            for target in days:
                try:
                    click.echo(f'{target}: {sync(target)} fixtures')
                    if watch:
                        sync_followed(target)
                except SyncError as exc:
                    if not watch:
                        raise click.ClickException(str(exc)) from exc
                    click.echo(str(exc), err=True)
                    break
            if not watch:
                return
            try:
                click.echo(run_daily())
            except Exception:
                app.logger.exception('Daily sports automation failed. Retrying on the next fixture cycle.')
            time.sleep(max(60,positive('FOOTBALL_SYNC_SECONDS',1200)))
