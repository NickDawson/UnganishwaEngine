"""Match announced starters to their ratings in each club's previous fixture."""
from datetime import datetime, timezone
import json


def starter_form(lineups, team, players):
    lineup = next((r for r in lineups if str(r['team']['id']) == team), None)
    starters = {r['player']['id'] for r in lineup['startXI']} if lineup else set()
    if len(starters) != 11 or None in starters:
        return None
    ratings = {}
    for row in players:
        if str(row['team']['id']) != team:
            continue
        for entry in row['players']:
            key = entry['player']['id']
            stats = entry['statistics']
            if key in starters and stats:
                rating = stats[0]['games'].get('rating')
                if rating is not None and 0 < float(rating) <= 10:
                    ratings[key] = float(rating)
    if len(ratings) >= 6:
        return dict(mean=round(sum(ratings.values()) / len(ratings), 2), count=len(ratings))


def register_squads(room, fetch, error):
    sql = room.sql
    with room.db() as db:
        if room.postgres:
            sql(db,'SELECT pg_advisory_xact_lock(916703)')
        sql(db, """CREATE TABLE IF NOT EXISTS football_squads (
            fixture_id TEXT PRIMARY KEY REFERENCES football_fixtures(id) ON DELETE CASCADE,
            home TEXT NOT NULL, away TEXT NOT NULL, kickoff TEXT NOT NULL, payload TEXT NOT NULL)""")

    def load(match):
        previous = {}
        with room.db() as db:
            for side in ('home', 'away'):
                team = match[side]
                row = sql(db, """SELECT f.id, t.external_id FROM football_fixtures f
                    JOIN football_sync s ON s.day=f.day AND s.updated=f.updated
                    JOIN football_ids t ON t.entity_id=?
                    WHERE (f.home=? OR f.away=?) AND f.code='FT' AND f.kickoff<?
                    ORDER BY f.kickoff DESC LIMIT 1""",
                    (team, team, team, datetime.now(timezone.utc).isoformat())).fetchone()
                if not row:
                    raise error('Previous results needed for both teams before checking starters.')
                previous[side] = row
        lineups, _ = fetch('/lineups', {'fixture':match['id']})
        if not lineups:
            raise error('Starting lineups unavailable. Try closer to kickoff.')
        cache, summary = {}, {}
        for side, row in previous.items():
            key = row['id']
            if key not in cache:
                cache[key], _ = fetch('/players', {'fixture':key})
            form = starter_form(lineups, row['external_id'], cache[key])
            if not form:
                raise error('Need a confirmed XI and at least six rated starters per team.')
            summary[side] = form
        if datetime.now(timezone.utc).isoformat() >= match['kickoff']:
            raise error('Kickoff has passed.')
        with room.db() as db:
            sql(db, """INSERT INTO football_squads VALUES (?,?,?,?,?)
                ON CONFLICT(fixture_id) DO UPDATE SET home=excluded.home, away=excluded.away,
                kickoff=excluded.kickoff, payload=excluded.payload""",
                (match['id'],match['home'],match['away'],match['kickoff'],json.dumps(summary)))
    return load
