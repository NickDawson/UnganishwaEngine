"""Private, on-demand statistics for fixtures already imported by API-Football."""
from datetime import datetime, timezone
import json
import math
import logging
import os

from flask import abort, redirect, render_template, request, url_for

METRICS = {
    'Ball Possession': 'Possession', 'expected_goals': 'Expected goals (xG)',
    'Total Shots': 'Shots', 'Shots on Goal': 'Shots on target',
    'Shots off Goal': 'Shots off target', 'Blocked Shots': 'Blocked shots',
    'Shots insidebox': 'Shots inside box', 'Shots outsidebox': 'Shots outside box',
    'Corner Kicks': 'Corners', 'Offsides': 'Offsides', 'Fouls': 'Fouls',
    'Yellow Cards': 'Yellow cards', 'Red Cards': 'Red cards',
    'Goalkeeper Saves': 'Saves', 'Total passes': 'Passes',
    'Passes accurate': 'Accurate passes', 'Passes %': 'Pass accuracy',
}
PERCENT = {'Ball Possession', 'Passes %'}
ELIGIBLE = ('1H','HT','2H','ET','BT','P','LIVE','FT','AET','PEN')
FINAL = ('FT','AET','PEN')


def parse_stats(rows, match):
    result = {}
    for row in rows:
        team = str(row['team']['id'])
        if team not in (match['home_id'], match['away_id']) or team in result:
            raise ValueError('Unexpected team')
        values = {}
        for entry in row['statistics']:
            name, value = entry['type'], entry['value']
            if name not in METRICS or value is None:
                continue
            if name in PERCENT and isinstance(value, str):
                value = value.strip().removesuffix('%')
            number = float(value)
            if (isinstance(value, bool) or not math.isfinite(number) or number < 0 or
                    (name in PERCENT and number > 100) or
                    (name not in PERCENT and name != 'expected_goals' and not number.is_integer())):
                raise ValueError('Invalid statistic')
            values[name] = number
        result[team] = values
    return result


def comparison(data, match):
    for key, label in METRICS.items():
        pair = [data.get(match[field], {}).get(key) for field in ('home_id','away_id')]
        def display(number):
            if number is None:
                return '—'
            if key == 'expected_goals':
                return f'{number:.2f}'
            return f'{number:g}' + ('%' if key in PERCENT else '')
        share = 100 * pair[0] / sum(pair) if None not in pair and sum(pair) else None
        yield dict(label=label, home=display(pair[0]), away=display(pair[1]), share=share)


def register_stats(bp, room, fetch, sync_error, positive):
    sql = room.sql
    with room.db() as db:
        if room.postgres:
            sql(db, 'SELECT pg_advisory_xact_lock(916703)')
        sql(db, """CREATE TABLE IF NOT EXISTS football_statistics (
            fixture_id TEXT PRIMARY KEY REFERENCES football_fixtures(id),
            home_id TEXT NOT NULL, away_id TEXT NOT NULL, payload TEXT NOT NULL,
            updated TEXT NOT NULL, stage TEXT NOT NULL)""")
        sql(db, """CREATE TABLE IF NOT EXISTS football_follow (
            fixture_id TEXT PRIMARY KEY REFERENCES football_fixtures(id))""")

    def read(db, key):
        return sql(db, """SELECT f.*,h.name AS home_name,v.name AS away_name,c.name AS league,
            hi.external_id AS home_id,vi.external_id AS away_id,s.updated AS stats_time,
            s.payload,s.stage,w.fixture_id AS following FROM football_fixtures f
            JOIN sports_entities h ON h.id=f.home JOIN sports_entities v ON v.id=f.away
            JOIN sports_entities c ON c.id=f.competition
            JOIN football_ids hi ON hi.entity_id=f.home JOIN football_ids vi ON vi.entity_id=f.away
            LEFT JOIN football_statistics s ON s.fixture_id=f.id AND s.home_id=hi.external_id AND s.away_id=vi.external_id
            LEFT JOIN football_follow w ON w.fixture_id=f.id WHERE f.id=?""", (key,)).fetchone()

    def update(match):
        rows, stamp = fetch('/statistics', {'fixture': match['id']})
        try:
            data = parse_stats(rows, match)
        except (ValueError, TypeError, KeyError, OverflowError, AttributeError):
            raise sync_error('Invalid statistics received. The previous snapshot was retained.') from None
        if not any(data.values()):
            raise sync_error('Statistics unavailable for this match. Any previous snapshot was retained.')
        with room.db() as db:
            sql(db, """INSERT INTO football_statistics (fixture_id,home_id,away_id,payload,updated,stage)
                VALUES (?,?,?,?,?,?) ON CONFLICT(fixture_id) DO UPDATE SET
                home_id=excluded.home_id,away_id=excluded.away_id,payload=excluded.payload,
                updated=excluded.updated,stage=excluded.stage WHERE football_statistics.updated<=excluded.updated""",
                (match['id'], match['home_id'], match['away_id'], json.dumps(data), stamp, match['code']))
            if match['code'] in FINAL:
                sql(db, 'DELETE FROM football_follow WHERE fixture_id=?', (match['id'],))

    @bp.route('/fixtures/<key>/statistics', methods=['GET','POST'])
    def statistics(key):
        with room.db() as db:
            match = read(db, key)
        if not match:
            abort(404)
        error = None
        if request.method == 'POST':
            action = request.form.get('action')
            try:
                if action == 'sync' and match['code'] in ELIGIBLE:
                    update(match)
                elif action == 'follow' and match['code'] in (*ELIGIBLE, 'NS','TBD') and match['code'] not in FINAL:
                    with room.db() as db:
                        sql(db, 'INSERT INTO football_follow VALUES (?) ON CONFLICT DO NOTHING', (key,))
                elif action == 'stop':
                    with room.db() as db:
                        sql(db, 'DELETE FROM football_follow WHERE fixture_id=?', (key,))
                else:
                    abort(400)
                return redirect(url_for('sports.statistics',key=key))
            except sync_error as exc:
                error = str(exc)
        with room.db() as db:
            usage = sql(db, 'SELECT calls FROM football_usage WHERE day=?',
                        (datetime.now(timezone.utc).date().isoformat(),)).fetchone()
        data = json.loads(match['payload'] or '{}')
        return render_template('football_statistics.html', match=match, rows=list(comparison(data,match)),
                               error=error, eligible=match['code'] in ELIGIBLE,
                               can_follow=match['code'] in (*ELIGIBLE, 'NS','TBD') and match['code'] not in FINAL,
                               configured=bool(os.getenv('API_FOOTBALL_KEY','').strip()),
                               used=usage['calls'] if usage else 0, limit=positive('FOOTBALL_DAILY_LIMIT',90))

    def sync_followed(day):
        with room.db() as db:
            keys = sql(db, """SELECT w.fixture_id FROM football_follow w
                JOIN football_fixtures f ON f.id=w.fixture_id
                JOIN football_sync s ON s.day=f.day AND s.updated=f.updated
                WHERE f.day=? ORDER BY f.kickoff""", (day.isoformat(),)).fetchall()
        for row in keys:
            with room.db() as db:
                match = read(db, row['fixture_id'])
            if match and match['following'] and match['code'] in ELIGIBLE:
                try:
                    update(match)
                except sync_error as exc:
                    if match['code'] in FINAL:
                        with room.db() as db:
                            sql(db, 'DELETE FROM football_follow WHERE fixture_id=?', (match['id'],))
                    logging.getLogger(__name__).warning('Match %s: %s', match['id'], exc)
    return sync_followed
