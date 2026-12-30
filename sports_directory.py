"""Admin directory and name resolution for approved sports reports."""
import json
import secrets
import unicodedata

from flask import abort, redirect, render_template, request, url_for

KINDS = {'teams': 'Team', 'competitions': 'Competition'}


def normalize(value):
    return ' '.join(unicodedata.normalize('NFKC', value).casefold().split())


def clean(value, limit=120):
    value = ' '.join(value.split())
    if not value or len(value) > limit or chr(0) in value:
        raise ValueError(f'Enter a value between 1 and {limit} characters.')
    return value


def register_directory(bp, room):
    sql = room.sql
    with room.db() as db:
        if room.postgres:
            sql(db, 'SELECT pg_advisory_xact_lock(916703)')
        else:
            sql(db, 'BEGIN IMMEDIATE')
        sql(db, """CREATE TABLE IF NOT EXISTS sports_entities (
            id TEXT PRIMARY KEY, kind TEXT NOT NULL, name TEXT NOT NULL, region TEXT NOT NULL,
            sport TEXT NOT NULL, name_key TEXT NOT NULL, region_key TEXT NOT NULL,
            sport_key TEXT NOT NULL, aliases TEXT NOT NULL, archived INTEGER NOT NULL,
            version INTEGER NOT NULL DEFAULT 1, UNIQUE(kind,sport_key,region_key,name_key))""")
        sql(db, """CREATE TABLE IF NOT EXISTS sports_memberships (
            team_id TEXT NOT NULL REFERENCES sports_entities(id),
            competition_id TEXT NOT NULL REFERENCES sports_entities(id),
            PRIMARY KEY(team_id,competition_id))""")
        sql(db, """CREATE TABLE IF NOT EXISTS sports_name_choices (
            revision TEXT NOT NULL, kind TEXT NOT NULL, mention TEXT NOT NULL,
            entity_id TEXT NOT NULL REFERENCES sports_entities(id), reviewer TEXT NOT NULL,
            PRIMARY KEY(revision,kind,mention))""")

    def records(db):
        entities = {}
        for r in sql(db, 'SELECT * FROM sports_entities ORDER BY name_key,region_key'):
            entities[r['id']] = dict(r, aliases=json.loads(r['aliases']), links=[])
        for link in sql(db, 'SELECT team_id,competition_id FROM sports_memberships'):
            team, competition = link['team_id'], link['competition_id']
            entities[team]['links'].append(competition)
            entities[competition]['links'].append(team)
        return entities

    def directory(kind):
        term = request.args.get('q', '').strip()[:120]
        archived = request.args.get('archived') == '1'
        with room.db() as db:
            entities = records(db)
        rows = [r for r in entities.values() if r['kind'] == kind and bool(r['archived']) == archived
                and any(normalize(term) in normalize(field) for field in
                        [r['name'], r['region'], r['sport'], *r['aliases']])]
        pages = max(1, (len(rows)+19)//20)
        page = min(pages, max(1, request.args.get('page', 1, type=int)))
        return render_template('sports_directory.html', kind=kind, label=KINDS[kind], entities=entities,
                               rows=rows[(page-1)*20:page*20], total=len(rows), page=page, pages=pages,
                               term=term, archived=archived)

    @bp.get('/teams')
    def teams():
        return directory('teams')

    @bp.get('/competitions')
    def competitions():
        return directory('competitions')

    @bp.route('/directory/<kind>/new', methods=['GET','POST'])
    @bp.route('/directory/<kind>/<key>/edit', methods=['GET','POST'])
    def entity(kind, key=None):
        if kind not in KINDS:
            abort(404)
        error = None
        with room.db() as db:
            if request.method == 'POST':
                if room.postgres:
                    sql(db, 'SELECT pg_advisory_xact_lock(916703)')
                else:
                    sql(db, 'BEGIN IMMEDIATE')
            entities = records(db)
            old = entities.get(key)
            if key and (not old or old['kind'] != kind):
                abort(404)
            data = old or dict(name=request.args.get('name','')[:120], sport='Football',
                               region='', aliases=[], links=[], archived=0)
            if request.method == 'POST':
                form = request.form
                if old and old['version'] != form.get('version', type=int):
                    abort(409, 'This record has changed. Reload before editing.')
                data = dict(name=form.get('name',''), region=form.get('region',''),
                            sport=form.get('sport',''), aliases=form.get('aliases','').splitlines(),
                            links=form.getlist('links'), archived=int('archived' in form))
                try:
                    name, region, sport = (clean(data[k]) for k in ('name','region','sport'))
                    aliases = {}
                    for alias in data['aliases']:
                        if alias.strip():
                            aliases.setdefault(normalize(alias), clean(alias))
                    aliases.pop(normalize(name), None)
                    if len(aliases) > 30:
                        raise ValueError('Use at most 30 aliases.')
                    links = set(data['links']) if kind == 'teams' else set(old['links'] if old else [])
                    for target in links:
                        other = entities.get(target)
                        if not other or other['kind'] == kind or other['sport_key'] != normalize(sport):
                            raise ValueError('Link only teams and competitions in the same sport.')
                        if other['archived'] and (not old or target not in old['links']):
                            raise ValueError('Restore archived records before linking them.')
                    fields = (name, region, sport, normalize(name), normalize(region), normalize(sport),
                              json.dumps(list(aliases.values()), ensure_ascii=False), data['archived'])
                    if sql(db, """SELECT id FROM sports_entities WHERE kind=? AND name_key=?
                           AND region_key=? AND sport_key=? AND id<>?""",
                           (kind, *fields[3:6], key or '')).fetchone():
                        raise ValueError('This name already exists for that sport and region. Check archived records too.')
                except ValueError as exc:
                    error = str(exc)
                else:
                    if old:
                        changed = sql(db, """UPDATE sports_entities SET name=?,region=?,sport=?,name_key=?,
                            region_key=?,sport_key=?,aliases=?,archived=?,version=version+1 WHERE id=? AND version=?""",
                            (*fields, key, old['version'])).rowcount
                        if not changed:
                            abort(409)
                    else:
                        key = secrets.token_hex(16)
                        if not sql(db, """INSERT INTO sports_entities
                            (id,kind,name,region,sport,name_key,region_key,sport_key,aliases,archived)
                            VALUES (?,?,?,?,?,?,?,?,?,?) ON CONFLICT DO NOTHING""", (key, kind, *fields)).rowcount:
                            abort(409)
                    if kind == 'teams':
                        sql(db, 'DELETE FROM sports_memberships WHERE team_id=?', (key,))
                        for target in links:
                            sql(db, 'INSERT INTO sports_memberships VALUES (?,?)', (key, target))
                    return redirect(url_for('sports.'+kind, archived=data['archived']))
            sports = room.taxonomy.children(db, 'Sports')
            reports = sql(db, """SELECT DISTINCT a.id,a.title,a.created_at FROM sports_name_choices c
                    JOIN sports_analysis r ON r.revision=c.revision
                    JOIN newsroom_articles a ON a.id=r.article_id AND a.version=r.article_version
                    WHERE c.entity_id=? AND r.state='Approved' AND a.topic='Sports' AND a.status<>'rejected'
                    ORDER BY a.created_at DESC LIMIT 10""", (key,)).fetchall() if old else []
        return render_template('sports_entity.html', kind=kind, label=KINDS[kind], old=old,
                               data=data, error=error, entities=entities, sports=sports, reports=reports)

    @bp.post('/directory/resolve/<article_id>')
    def resolve(article_id):
        kind, mention, key = (request.form.get(k) for k in ('kind','mention','entity_id'))
        if kind not in KINDS:
            abort(400)
        with room.db() as db:
            row = sql(db, """SELECT r.payload,r.revision FROM sports_analysis r JOIN newsroom_articles a
                   ON a.id=r.article_id AND a.version=r.article_version WHERE a.id=? AND a.topic='Sports'
                   AND a.status<>'rejected' AND r.state='Approved' AND r.revision=?""",
                   (article_id, request.form.get('revision'))).fetchone()
            if not row or mention not in json.loads(row['payload'])[kind]:
                abort(409)
            params = (row['revision'], kind, mention)
            if not key:
                sql(db, 'DELETE FROM sports_name_choices WHERE revision=? AND kind=? AND mention=?', params)
            else:
                if not sql(db, 'SELECT id FROM sports_entities WHERE id=? AND kind=? AND archived=0',
                           (key, kind)).fetchone():
                    abort(400)
                sql(db, """INSERT INTO sports_name_choices VALUES (?,?,?,?,?)
                     ON CONFLICT(revision,kind,mention) DO UPDATE SET
                     entity_id=excluded.entity_id,reviewer=excluded.reviewer""",
                    (*params, key, room.current_user()['username']))
        return redirect(url_for('sports.analysis', article=article_id))

    def resolve_reports(items):
        approved = [r for r in items if r['label']=='Approved']
        if not approved:
            return {}
        with room.db() as db:
            active = {k:r for k,r in records(db).items() if not r['archived']}
            ids = [r['revision'] for r in approved]
            marks = ','.join('?' for _ in ids)
            choices = {(r['revision'],r['kind'],r['mention']):r['entity_id'] for r in sql(
                db, f'SELECT * FROM sports_name_choices WHERE revision IN ({marks})', ids)}
        index = {}
        for key, r in active.items():
            for alias in [r['name'], *r['aliases']]:
                index.setdefault((r['kind'],normalize(alias)), set()).add(key)
        for row in approved:
            row['matches'] = []
            for kind in KINDS:
                for name in row['facts'][kind]:
                    candidates = index.get((kind,normalize(name)), set())
                    choice = choices.get((row['revision'], kind, name))
                    if choice:
                        match = active.get(choice)
                        status = 'Confirmed' if match else 'Archived'
                    elif len(candidates)==1:
                        match = active[next(iter(candidates))]
                        status = 'Suggested'
                    else:
                        match = None
                        status = 'Ambiguous' if candidates else 'Unmatched'
                    row['matches'].append(dict(kind=kind,name=name,match=match,status=status,choice=choice))
        return active

    return resolve_reports
