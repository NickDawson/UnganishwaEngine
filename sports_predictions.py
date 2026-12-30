"""Private daily projections and immutable pre-kickoff selection slips."""
from datetime import date, datetime, timedelta, timezone
import hashlib
import json
import secrets

from flask import abort, redirect, render_template, request, send_file, url_for

from prediction_engine import MODEL, MIN_LEAGUE, MIN_TEAM, compare, forecast, grade, match_model


def register_predictions(bp, room, zone):
    sql = room.sql
    with room.db() as db:
        if room.postgres:
            sql(db, 'SELECT pg_advisory_xact_lock(916703)')
        sql(db, """CREATE TABLE IF NOT EXISTS prediction_slips (
            id TEXT PRIMARY KEY, day TEXT NOT NULL, created TEXT NOT NULL,
            author TEXT NOT NULL, model TEXT NOT NULL, picks TEXT NOT NULL)""")
        sql(db, 'CREATE INDEX IF NOT EXISTS slips_day ON prediction_slips(day,created)')

    def preview(db, day, book_name, now):
        games = sql(db, """SELECT f.id,f.kickoff,f.home,f.away,f.competition,c.name AS league,
                h.name AS home_name,v.name AS away_name,o.payload,o.updated AS odds_time
                FROM football_fixtures f JOIN football_sync s ON s.day=f.day AND s.updated=f.updated
                JOIN sports_entities c ON c.id=f.competition JOIN sports_entities h ON h.id=f.home
                JOIN sports_entities v ON v.id=f.away LEFT JOIN football_odds o ON o.fixture_id=f.id
                AND o.home=f.home AND o.away=f.away AND o.kickoff=f.kickoff AND o.updated<?
                WHERE f.day=? AND f.code='NS' AND f.kickoff>? ORDER BY f.kickoff,f.id""",
                (now.isoformat(),day,now.isoformat())).fetchall()
        cache, names, output = {}, set(), []
        for game in games:
            league = game['competition']
            if league not in cache:
                cache[league] = sql(db, """SELECT f.home,f.away,f.home_goals,f.away_goals
                    FROM football_fixtures f JOIN football_sync s ON s.day=f.day AND s.updated=f.updated
                    WHERE f.competition=? AND f.code='FT' AND f.kickoff>=? AND f.kickoff<?
                    AND f.home_goals IS NOT NULL AND f.away_goals IS NOT NULL
                    ORDER BY f.kickoff DESC,f.id""",
                    (league,(now-timedelta(days=365)).isoformat(),now.isoformat())).fetchall()
            if book_name is None:
                squad = sql(db, '''SELECT payload FROM football_squads WHERE fixture_id=?
                    AND home=? AND away=? AND kickoff=?''',
                    (game['id'], game['home'], game['away'], game['kickoff'])).fetchone()
                model = match_model(cache[league], game['home'], game['away'],
                                    json.loads(game['payload'] or '[]'),
                                    json.loads(squad['payload']) if squad else None)
                output.append(dict({k:game[k] for k in game.keys() if k not in ('payload','odds_time')},
                                   model=model))
                continue
            model = forecast(cache[league], game['home'], game['away'])
            books = json.loads(game['payload'] or '[]')
            names.update(b['name'] for b in books)
            if book_name:
                books = [b for b in books if b['name']==book_name]
            book = max(books, key=lambda b: sum(c['reference'] is not None for c in compare(
                model,b)) if 'probabilities' in model else 0, default={})
            details = {k:game[k] for k in game.keys() if k!='payload'}
            details.update(book=book.get('name'), quoted=book.get('updated'), model=model)
            choices = {}
            if 'probabilities' in model:
                for option in compare(model,book):
                    pick = dict(details,**option)
                    token = hashlib.sha256(json.dumps(pick,sort_keys=True).encode()).hexdigest()
                    choices[token] = pick
            output.append(dict(details, choices=choices))
        return output, sorted(names)

    @bp.route('/predictions',methods=['GET','POST'])
    def predictions():
        now = datetime.now(timezone.utc)
        try:
            day = date.fromisoformat(request.args.get('day',now.astimezone(zone).date().isoformat())).isoformat()
        except ValueError:
            abort(400)
        book = request.args.get('book','')[:160]
        with room.db() as db:
            games, books = preview(db,day,book,now)
            if request.method=='POST':
                options = {token:p for game in games for token,p in game['choices'].items()}
                tokens = [value for key,value in request.form.items(multi=True) if key.startswith('pick-') and value]
                if not 1 <= len(tokens) <= 50:
                    abort(400,'Choose between 1 and 50 matches.')
                if any(t not in options for t in tokens):
                    abort(409,'A match, price or projection changed. Reload and review your selections.')
                picks = sorted([options[t] for t in tokens],key=lambda p:p['kickoff'])
                if len({p['id'] for p in picks})!=len(picks):
                    abort(400,'Only one selection per match is allowed.')
                stamp = datetime.now(timezone.utc).isoformat()
                if any(p['kickoff']<=stamp for p in picks):
                    abort(409,'Kickoff has passed.')
                key = secrets.token_hex(12)
                sql(db,'INSERT INTO prediction_slips VALUES (?,?,?,?,?,?)',
                    (key,day,stamp,room.current_user()['username'],MODEL,json.dumps(picks)))
                return redirect(url_for('sports.slip',key=key),code=303)
            saved = sql(db,'SELECT id,day,created,author FROM prediction_slips WHERE day=? ORDER BY created DESC',
                        (day,)).fetchall()
            recent = sql(db,'SELECT id,day,created FROM prediction_slips WHERE day<>? ORDER BY created DESC LIMIT 5',
                         (day,)).fetchall()
        return render_template('predictions.html', games=games, day=day, books=books, book=book,
                               saved=saved,recent=recent,model=MODEL,min_team=MIN_TEAM,min_league=MIN_LEAGUE)

    @bp.get('/predictions/slips/<key>')
    def slip(key):
        with room.db() as db:
            record = sql(db,'SELECT * FROM prediction_slips WHERE id=?',(key,)).fetchone()
            if not record:
                abort(404)
            picks = json.loads(record['picks'])
            marks = ','.join('?' for _ in picks)
            results = {r['id']:r for r in sql(db,f"""SELECT f.* FROM football_fixtures f
                JOIN football_sync s ON s.day=f.day AND s.updated=f.updated WHERE f.id IN ({marks})""",
                [p['id'] for p in picks])}
        for p in picks:
            p['status'],p['score'] = grade(p,results.get(p['id']))
        if request.args.get('format')=='pdf':
            from prediction_pdf import render_slip
            response = send_file(render_slip(record,picks,zone),mimetype='application/pdf',as_attachment=True,
                                 download_name=f"Unganishwa-{record['day']}-{key[:6]}.pdf")
            response.headers['Cache-Control']='private, no-store'
            return response
        return render_template('prediction_slip.html',record=record,picks=picks)

    return preview
