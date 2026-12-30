"""Admin views over the newsroom sports topic."""
from datetime import date, datetime, timedelta, timezone

from sports_analysis import register_analysis
from sports_directory import register_directory
from sports_fixtures import register_fixtures
from sports_predictions import register_predictions
from flask import Blueprint, abort, render_template, request

BASE = " FROM newsroom_articles a WHERE a.topic='Sports'"
TAG = """EXISTS (SELECT 1 FROM news_article_subcategories t
         JOIN news_subcategories s ON s.id=t.subcategory_id
         WHERE t.article_id=a.id AND s.parent='Sports' {})"""
ANY = TAG.format('')
FOOTBALL = TAG.format("AND s.slug='football'")
OTHER = f'({ANY} AND NOT {FOOTBALL})'


def register_sports(app, room, zone):
    bp = Blueprint('sports', __name__, url_prefix='/admin/sports')
    sql = room.sql

    def start(day):
        return datetime.combine(day, datetime.min.time(), zone).astimezone(timezone.utc).isoformat()

    @bp.get('')
    def overview():
        today = datetime.now(zone).date()
        days = [today - timedelta(days=n) for n in reversed(range(7))]
        with room.db() as db:
            totals = sql(db, f"""SELECT COUNT(*) AS total,
                COUNT(CASE WHEN {FOOTBALL} THEN 1 END) AS football,
                COUNT(CASE WHEN NOT {ANY} THEN 1 END) AS untagged""" + BASE).fetchone()
            # UTC range comparisons work for both SQLite and PostgreSQL text timestamps.
            buckets = ', '.join(f'COUNT(CASE WHEN created_at>=? AND created_at<? THEN 1 END) AS d{i}'
                                for i in range(7))
            bounds = [start(d) for day in days for d in (day, day + timedelta(days=1))]
            counts = sql(db, 'SELECT ' + buckets + BASE + ' AND created_at>=? AND created_at<?',
                         [*bounds, bounds[0], bounds[-1]]).fetchone()
            trend = [(day, counts[f'd{i}']) for i, day in enumerate(days)]
            editions = sql(db, 'SELECT country, COUNT(*) AS n' + BASE +
                           ' GROUP BY country ORDER BY n DESC, country').fetchall()
            sources = sql(db, 'SELECT source, COUNT(*) AS n' + BASE +
                          ' GROUP BY source ORDER BY n DESC, source LIMIT 10').fetchall()
        return render_template('sports_overview.html', totals=totals, trend=trend,
                               peak=max(1, *[n for _, n in trend]), countries=room.countries,
                               editions=editions, sources=sources)

    @bp.get('/news')
    def inbox():
        filters = {k: request.args.get(k, '') for k in ('country', 'source', 'day', 'sport', 'q')}
        filters['q'] = filters['q'].strip()[:200]
        query, params = BASE, []
        for key in ('country', 'source'):
            if filters[key]:
                query += f' AND a.{key}=?'
                params.append(filters[key])
        if filters['day']:
            try:
                day = date.fromisoformat(filters['day'])
                params.extend([start(day), start(day + timedelta(days=1))])
            except (ValueError, OverflowError):
                abort(400, 'Choose a valid date.')
            query += ' AND a.created_at>=? AND a.created_at<?'
        if filters['q']:
            query += ' AND (LOWER(a.title) LIKE ? OR LOWER(a.summary) LIKE ? OR LOWER(a.source) LIKE ?)'
            params.extend(['%' + filters['q'].lower() + '%'] * 3)
        if filters['sport'] == '_untagged':
            query += ' AND NOT ' + ANY
        elif filters['sport'] == '_other':
            query += ' AND ' + OTHER
        elif filters['sport']:
            query += ' AND ' + TAG.format('AND s.slug=?')
            params.append(filters['sport'])
        with room.db() as db:
            sports = room.taxonomy.children(db, 'Sports', include_inactive=True)
            sources = sql(db, 'SELECT DISTINCT source' + BASE + ' ORDER BY source').fetchall()
            total = sql(db, 'SELECT COUNT(*) AS n' + query, params).fetchone()['n']
            pages = max(1, (total + 19) // 20)
            page = min(pages, max(1, request.args.get('page', 1, type=int)))
            rows = sql(db, 'SELECT id,title,source,country,created_at,status' + query +
                       ' ORDER BY a.created_at DESC, a.id LIMIT 20 OFFSET ?',
                       [*params, (page - 1) * 20]).fetchall()
            tags = {row['id']: [] for row in rows}
            if tags:
                marks = ','.join('?' for _ in tags)
                for tag in sql(db, f"""SELECT t.article_id,s.en FROM news_article_subcategories t
                        JOIN news_subcategories s ON s.id=t.subcategory_id
                        WHERE s.parent='Sports' AND t.article_id IN ({marks}) ORDER BY s.en""", list(tags)):
                    tags[tag['article_id']].append(tag['en'])
        return render_template('sports_inbox.html', countries=room.countries, rows=rows, tags=tags,
                               sports=sports, sources=sources, filters=filters, total=total, page=page, pages=pages)

    resolve_reports = register_directory(bp, room)
    register_analysis(app, bp, room, resolve_reports)
    preview = register_predictions(bp, room, zone)
    register_fixtures(app, bp, room, zone, preview)
    app.register_blueprint(bp)
