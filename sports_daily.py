"""Daily admin-only prediction archive and bounded historical fixture imports."""
from datetime import date, datetime, timedelta, timezone
from io import BytesIO
import json
import secrets

import click
from flask import abort, flash, redirect, render_template, request, send_file, url_for

from prediction_engine import match_options, exact_score, MODEL, MIN_LEAGUE, MIN_TEAM


def select_picks(games, limit):
    picks = []
    for game in games:
        if 'home_rate' not in game['model']:
            continue
        label, probability = exact_score(game['model'])
        picks.append(dict(game, code='score', market='Correct score', label=label,
                          probability=probability, odd=None, reference=None, gap=None))
    picks.sort(key=lambda p: (-p['probability'], p['kickoff'], p['id']))
    return sorted(picks[:limit], key=lambda p: p['kickoff'])


def register_daily(app, bp, room, zone, preview, sync, sync_error, get_key, load_odds, load_squad, credentials, international):
    sql = room.sql

    def lock(db):
        sql(db, 'SELECT pg_advisory_xact_lock(916704)' if room.postgres else 'BEGIN IMMEDIATE')

    with room.db() as db:
        lock(db)
        sql(db, """CREATE TABLE IF NOT EXISTS daily_config (
            id INTEGER PRIMARY KEY, enabled INTEGER NOT NULL, run_at TEXT NOT NULL,
            market TEXT NOT NULL, pick_limit INTEGER NOT NULL, history_limit INTEGER NOT NULL, last_run TEXT)""")
        sql(db, """INSERT INTO daily_config VALUES (1,1,'07:00','score',6,5,NULL) ON CONFLICT DO NOTHING""")
        sql(db, "UPDATE daily_config SET market='score' WHERE market<>'score'")
        sql(db, """CREATE TABLE IF NOT EXISTS daily_reports (
            day TEXT PRIMARY KEY, slip_id TEXT UNIQUE REFERENCES prediction_slips(id),
            checked TEXT NOT NULL, message TEXT NOT NULL, document BYTEA)""")
        sql(db, """CREATE TABLE IF NOT EXISTS history_attempts (
            utc_day TEXT NOT NULL, target TEXT NOT NULL, message TEXT NOT NULL,
            PRIMARY KEY(utc_day,target))""")

    def config(db):
        return dict(sql(db,'SELECT * FROM daily_config WHERE id=1').fetchone())

    def history(now, limit):
        today = now.astimezone(zone).date()
        utc_day = now.date().isoformat()
        # Skip dates already fetched after 03:00 EAT the next day. A pre-match
        # snapshot alone does not prove that the day's final scores were captured.
        with room.db() as db:
            known = {r['day']:r['updated'] for r in sql(db,
                     'SELECT day,updated FROM football_sync WHERE day>=?',
                     ((today-timedelta(days=365)).isoformat(),))}
            attempts = {r['target'] for r in sql(db,'SELECT target FROM history_attempts WHERE utc_day=?',(utc_day,))}
        for age in range(1,366):
            if len(attempts) >= limit:
                break
            target = today-timedelta(days=age)
            stamp = target.isoformat()
            cutoff = datetime.combine(target+timedelta(days=1),datetime.min.time(),timezone.utc)
            if now < cutoff or stamp in attempts or known.get(stamp,'') >= cutoff.isoformat():
                continue
            with room.db() as db:
                lock(db)
                count = sql(db,'SELECT COUNT(*) AS n FROM history_attempts WHERE utc_day=?',(utc_day,)).fetchone()['n']
                if count >= limit:
                    break
                claimed = sql(db,"""INSERT INTO history_attempts VALUES (?,?,'Started')
                                    ON CONFLICT DO NOTHING""",(utc_day,stamp)).rowcount
            if not claimed:
                continue
            attempts.add(stamp)
            failed = False
            try:
                count = sync(target)
                message = f'{count} fixtures'
            except sync_error as exc:
                failed = True
                message = str(exc)
            with room.db() as db:
                sql(db,'UPDATE history_attempts SET message=? WHERE utc_day=? AND target=?',
                    (message,utc_day,stamp))
            if failed:
                return message

    def generate(force=False):
        with room.db() as db:
            lock(db)
            now = datetime.now(timezone.utc)
            local = now.astimezone(zone)
            day = local.date().isoformat()
            cfg = config(db)
            if room.postgres:
                # Keep the fixture snapshot stable until the slip and image commit.
                sql(db,'SELECT pg_advisory_xact_lock(916703)')
            old = sql(db,'SELECT slip_id FROM daily_reports WHERE day=?',(day,)).fetchone()
            if old and old['slip_id']:
                return 'Already saved'
            if not force and (not cfg['enabled'] or local.strftime('%H:%M') < cfg['run_at']):
                return 'Waiting for schedule'
            games, _ = preview(db,day,None,now)
            picks = select_picks(games,cfg['pick_limit'])
            key, document = None, None
            if picks:
                key = secrets.token_hex(12)
                record = dict(id=key,day=day,created=now.isoformat(),model=MODEL)
                pending = [dict(p,status='Pending',score='—') for p in picks]
                from prediction_image import render_slip
                document = render_slip(record,pending,zone).getvalue()
                finished = datetime.now(timezone.utc)
                if finished.astimezone(zone).date()!=local.date() or picks[0]['kickoff']<=finished.isoformat():
                    return 'Kickoff or date changed. Retry on the next cycle.'
                sql(db,'INSERT INTO prediction_slips VALUES (?,?,?,?,?,?)',
                    (key,day,record['created'],'Daily automation',MODEL,json.dumps(picks)))
                noun = 'pick' if len(picks)==1 else 'picks'
                message = f"{len(picks)} {noun} · Correct score"
            elif not games:
                message = 'No upcoming fixtures in the saved schedule.'
            else:
                message = f'Insufficient history for all {len(games)} scheduled matches.'
            sql(db, """INSERT INTO daily_reports VALUES (?,?,?,?,?)
                ON CONFLICT(day) DO UPDATE SET slip_id=excluded.slip_id, checked=excluded.checked,
                message=excluded.message,document=excluded.document WHERE daily_reports.slip_id IS NULL""",
                (day,key,now.isoformat(),message,document))
            return message

    def run():
        with room.db() as db:
            cfg = config(db)
        if cfg['history_limit'] and get_key():
            history(datetime.now(timezone.utc), cfg['history_limit'])
        message = generate()
        with room.db() as db:
            sql(db,'UPDATE daily_config SET last_run=? WHERE id=1',(datetime.now(timezone.utc).isoformat(),))
        return message

    @app.cli.command('sports-daily')
    def once():
        """Run the scheduled history and prediction pass once using saved fixtures."""
        click.echo(run())

    @bp.route('/scores', methods=['GET','POST'])
    def scores():
        now = datetime.now(timezone.utc)
        today = now.astimezone(zone).date().isoformat()
        try:
            day = date.fromisoformat(request.form.get('day', request.args.get('day', today))).isoformat()
        except ValueError:
            abort(400)
        connected = bool(get_key())
        leagues = {}
        odds_connected = bool(credentials('odds'))
        mode = request.args.get('mode')
        if request.method == 'POST' and mode == 'schedule':
            if day < today:
                abort(400)
            sport = request.form.get('sport')
            try:
                result = international(date.fromisoformat(day), sport, schedule=True)
                return {'count': result} if sport else {'leagues': list(result)}
            except sync_error as exc:
                return {'error': str(exc)}, 503
        if request.method == 'POST' and mode in ('leagues','international'):
            if day < today:
                abort(400)
            try:
                sport = request.form.get('sport') if mode == 'international' else None
                if mode == 'international' and not sport:
                    abort(400)
                result = international(date.fromisoformat(day), sport)
                if sport:
                    flash(result, 'score-ok')
                    return redirect(url_for('sports.scores', day=day), code=303)
                leagues = result
                if not leagues:
                    flash('No active football leagues returned by The Odds API.', 'score-error')
            except sync_error as exc:
                flash(str(exc), 'score-error')
        elif request.method == 'POST':
            if not connected and not (odds_connected and request.form.get('fixture')):
                return redirect(url_for('sports.settings'), code=303)
            if day < today:
                abort(400)
            fixture = request.form.get('fixture')
            batch = request.form.get('action') == 'estimate-batch'
            if batch and not fixture:
                abort(400)
            try:
                if fixture:
                    with room.db() as db:
                        games, _ = preview(db,day,None,now)
                    match = next((g for g in games if g['id']==fixture),None)
                    if batch:
                        if not match or 'home_rate' in match['model']:
                            return '', 204
                        load_odds(match)
                        return '', 204
                    if not match:
                        flash('This match is no longer available.', 'score-error')
                    else:
                        if request.form.get('action') == 'squad':
                            load_squad(match)
                        else:
                            load_odds(match)
                    return redirect(url_for('sports.scores',day=day),code=303)
                count = sync(date.fromisoformat(day))
                if count:
                    with room.db() as db:
                        limit = config(db)['history_limit']
                    error = history(now, limit)
                    if error:
                        flash(error, 'score-error')
                    if day == today:
                        try:
                            generate()
                        except Exception:
                            app.logger.exception('Daily image failed for %s', day)
                            flash('Image unavailable. Showing saved match data.', 'score-error')
            except sync_error as exc:
                if batch:
                    if str(exc).startswith('No supported markets'):
                        return '', 204
                    return {'error':str(exc)}, 503
                flash(str(exc), 'score-error')
            except Exception:
                app.logger.exception('Score import failed for %s', day)
                if batch:
                    return {'error':'Could not import this match.'}, 500
                flash('Import failed. Showing the last saved fixtures.', 'score-error')
            return redirect(url_for('sports.scores', day=day), code=303)

        games = []
        paused = False
        reason = None
        with room.db() as db:
            row = sql(db, """SELECT p.id,p.picks FROM daily_reports d
                JOIN prediction_slips p ON p.id=d.slip_id WHERE d.day=?""", (day,)).fetchone()
            picks = json.loads(row['picks']) if row else []
            key = row['id'] if picks and picks[0]['code']=='score' else None
            games, _ = preview(db,day,None,now)
            upcoming = {g['id'] for g in games}
            started = sql(db, '''SELECT f.id,f.kickoff,c.name AS league,h.name AS home_name,a.name AS away_name
                FROM football_fixtures f JOIN football_sync s ON s.day=f.day AND s.updated=f.updated
                JOIN sports_entities c ON c.id=f.competition JOIN sports_entities h ON h.id=f.home
                JOIN sports_entities a ON a.id=f.away
                WHERE f.day=? AND f.kickoff<=? AND f.id LIKE ? ORDER BY f.kickoff''',
                (day,now.isoformat(),'od:%')).fetchall()
            if key:
                # Keep the archived image immutable while showing refreshed upcoming games.
                live = select_picks(games,len(games))
                refreshed = {p['id'] for p in live}
                picks = [p for p in picks if p['id'] not in refreshed] + live
                picks.sort(key=lambda p:p['kickoff'])
            else:
                cfg = config(db)
                picks = select_picks(games,len(games))
                if not picks:
                    if day < today:
                        reason = 'No score predictions were saved for this date.'
                    elif games:
                        reason = (f'Waiting for results from {MIN_LEAGUE} league matches, including '
                                  f'{MIN_TEAM} per team, with goals recorded for both sides.')
                        paused = not cfg['history_limit']
                        if paused:
                            reason = 'Historical results import is disabled.'
                    elif not sql(db,'SELECT 1 FROM football_sync WHERE day=?',(day,)).fetchone():
                        reason = 'Fixtures have not been loaded for this date.'
                    elif sql(db,'''SELECT 1 FROM football_fixtures f JOIN football_sync s
                            ON s.day=f.day AND s.updated=f.updated WHERE f.day=?''',(day,)).fetchone():
                        reason = 'No matches left to predict for this date. Try another date.'
                    else:
                        reason = 'No fixtures found in the selected leagues. Try another date.'
        selected = {p['id'] for p in picks}
        started = [g for g in started if g['id'] not in selected]
        pending = [g for g in games if g['id'] not in selected and 'home_rate' not in g['model']]
        for pick in picks:
            pick['options'] = match_options(pick)
            pick['upcoming'] = pick['id'] in upcoming
        for pick in picks + pending:
            pick['time'] = datetime.fromisoformat(pick['kickoff']).astimezone(zone).strftime('%H:%M')
        if request.args.get('format') == 'png':
            from prediction_image import render_slip
            current = [dict(p,status='Pending',score='—') for p in picks if p['upcoming']]
            if not current:
                abort(404)
            record = dict(id='preview', day=day, created=now.isoformat(), model=MODEL)
            response = send_file(render_slip(record,current,zone), mimetype='image/png',
                                 as_attachment=True, download_name=f'Upcoming-{day}.png')
            response.headers['Cache-Control'] = 'private, no-store'
            return response
        return render_template('sports_scores.html',day=day,picks=picks,key=key,
                               reason=reason, started=started, today=today, connected=connected, can_sync=day>=today,
                               paused=paused, pending=pending, api_football=bool(credentials()),
                               leagues=leagues, odds_connected=odds_connected, fd=bool(credentials('fd')))

    @bp.route('/daily',methods=['GET','POST'])
    def daily():
        if request.method == 'POST':
            action = request.form.get('action')
            if action == 'save':
                market = request.form.get('market')
                limit = request.form.get('pick_limit',type=int)
                budget = request.form.get('history_limit',type=int)
                try:
                    run_at = datetime.strptime(request.form.get('run_at',''),'%H:%M').strftime('%H:%M')
                except ValueError:
                    abort(400)
                if (market != 'score' or limit is None or not 1<=limit<=50 or
                        budget is None or not 0<=budget<=30):
                    abort(400)
                with room.db() as db:
                    sql(db, """UPDATE daily_config SET enabled=?,run_at=?,market=?,pick_limit=?,
                            history_limit=? WHERE id=1""",
                        (int('enabled' in request.form),run_at,market,limit,budget))
            elif action == 'generate':
                generate(force=True)
            else:
                abort(400)
            return redirect(url_for('sports.daily'),code=303)
        now = datetime.now(timezone.utc)
        today = now.astimezone(zone).date().isoformat()
        with room.db() as db:
            cfg = config(db)
            current = sql(db,'SELECT slip_id,checked,message FROM daily_reports WHERE day=?',(today,)).fetchone()
            attempts = sql(db,'SELECT target,message FROM history_attempts WHERE utc_day=? ORDER BY target DESC',
                           (now.date().isoformat(),)).fetchall()
            total = sql(db,'SELECT COUNT(*) AS n FROM daily_reports WHERE slip_id IS NOT NULL').fetchone()['n']
            pages = max(1,(total+19)//20)
            page = min(pages,max(request.args.get('page',1,type=int),1))
            archive = sql(db,"""SELECT day,slip_id,checked,message FROM daily_reports
                          WHERE slip_id IS NOT NULL ORDER BY day DESC LIMIT 20 OFFSET ?""",((page-1)*20,)).fetchall()
            results = sql(db,"""SELECT COUNT(*) AS n FROM football_fixtures f JOIN football_sync s
                ON s.day=f.day AND s.updated=f.updated WHERE f.code='FT' AND f.kickoff>=? AND f.kickoff<?
                AND f.home_goals IS NOT NULL AND f.away_goals IS NOT NULL""",
                ((now-timedelta(days=365)).isoformat(),now.isoformat())).fetchone()['n']
        return render_template('sports_daily.html',cfg=cfg,today=today,current=current,attempts=attempts,
                               archive=archive,results=results,pages=pages,page=page,
                               connected=bool(get_key()),last_run=cfg['last_run'])

    @bp.get('/daily/<key>/original.png')
    def original(key):
        with room.db() as db:
            row = sql(db,'SELECT day,document FROM daily_reports WHERE slip_id=?',(key,)).fetchone()
        if not row:
            abort(404)
        document = BytesIO(bytes(row['document']))
        if document.getvalue().startswith(b'%PDF'):
            # Rebuild legacy downloads from their frozen picks without altering the archive.
            from prediction_image import render_slip
            with room.db() as db:
                slip = sql(db,'SELECT * FROM prediction_slips WHERE id=?',(key,)).fetchone()
            document = render_slip(slip,json.loads(slip['picks']),zone)
        response = send_file(document,mimetype='image/png',as_attachment=True,
                             download_name=f"Unganishwa-daily-{row['day']}.png")
        response.headers['Cache-Control']='private, no-store'
        return response

    return run
