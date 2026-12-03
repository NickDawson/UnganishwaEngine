"""Subcategory storage, article tags and administration."""
from datetime import datetime, timezone
from uuid import uuid4

from flask import Blueprint, abort, redirect, render_template, request, url_for

from categorization import matches
from taxonomy import AUTO_CUES, CANONICAL, LABELS, PRIMARY, SPECS, slugify


class NewsTaxonomy:
    def __init__(self, app, room):
        self.room, self.sql = room, room.sql
        with room.db() as db:
            if room.postgres:
                self.sql(db, 'SELECT pg_advisory_xact_lock(916702)')
            else:
                self.sql(db, 'BEGIN IMMEDIATE')
            self.sql(db, """CREATE TABLE IF NOT EXISTS news_subcategories (
                id TEXT PRIMARY KEY, parent TEXT NOT NULL, slug TEXT NOT NULL,
                en TEXT NOT NULL, sw TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN ('active', 'inactive', 'archived')),
                UNIQUE(parent, slug))""")
            self.sql(db, """CREATE TABLE IF NOT EXISTS news_article_subcategories (
                article_id TEXT NOT NULL REFERENCES newsroom_articles(id) ON DELETE CASCADE,
                subcategory_id TEXT NOT NULL REFERENCES news_subcategories(id),
                PRIMARY KEY(article_id, subcategory_id))""")
            self.sql(db, """CREATE INDEX IF NOT EXISTS news_subcategory_articles
                ON news_article_subcategories(subcategory_id, article_id)""")
            self.sql(db, """CREATE TABLE IF NOT EXISTS news_taxonomy_audit (
                id TEXT PRIMARY KEY, subcategory_id TEXT NOT NULL, actor TEXT NOT NULL,
                action TEXT NOT NULL, detail TEXT NOT NULL, created_at TEXT NOT NULL)""")
            for parent, spec in SPECS.items():
                for entry in spec.split('|'):
                    en, sw = entry.split('/')
                    slug = slugify(en)
                    self.sql(db, """INSERT INTO news_subcategories VALUES (?, ?, ?, ?, ?, 'active')
                        ON CONFLICT (parent, slug) DO NOTHING""",
                             (f'{CANONICAL[parent]}/{slug}', parent, slug, en, sw))
        bp = Blueprint('taxonomy_admin', __name__, url_prefix='/admin/taxonomy')
        bp.add_url_rule('/', view_func=self.manage, methods=['GET', 'POST'])
        app.register_blueprint(bp)

    def children(self, db, parent=None, include_inactive=False):
        conditions, parameters = [], []
        if parent:
            conditions.append('parent = ?')
            parameters.append(parent)
        if not include_inactive:
            conditions.append("status = 'active'")
        where = ' WHERE ' + ' AND '.join(conditions) if conditions else ''
        return [dict(row) for row in self.sql(db, 'SELECT * FROM news_subcategories' + where +
                                             ' ORDER BY en, id', parameters).fetchall()]

    def taxonomy(self):
        with self.room.db() as db:
            children = self.children(db)
        return [dict(id=code, key=key, slug=slug, en=en, sw=sw,
                     children=[item for item in children if item['parent'] == key])
                for code, key, slug, en, sw in PRIMARY]

    def tags(self, db, article_id):
        rows = self.sql(db, 'SELECT subcategory_id FROM news_article_subcategories WHERE article_id = ?',
                        (article_id,)).fetchall()
        return {row['subcategory_id'] for row in rows}

    def replace(self, db, article_id, selected):
        self.sql(db, 'DELETE FROM news_article_subcategories WHERE article_id = ?', (article_id,))
        for value in sorted(selected):
            self.sql(db, 'INSERT INTO news_article_subcategories VALUES (?, ?)', (article_id, value))

    def auto_tag(self, db, article_id, parent, title, summary):
        evidence = f'{title} {summary}'
        selected = {row['id'] for row in self.children(db, parent)
                    if any(matches(cue, evidence) for cue in AUTO_CUES.get(row['slug'], ()))}
        if selected:
            self.replace(db, article_id, selected)

    def manage(self):
        user = self.room.current_user()
        if user['role'] != 'admin':
            abort(403)
        with self.room.db() as db:
            if request.method == 'POST':
                values = {key: request.form.get(key, '').strip() for key in ('id', 'parent', 'en', 'sw', 'status')}
                if not 1 <= len(values['en']) <= 100 or not 1 <= len(values['sw']) <= 100:
                    abort(400, 'Enter English and Kiswahili names.')
                status = values['status']
                if status not in ('active', 'inactive', 'archived'):
                    abort(400, 'Choose a valid subcategory status.')
                if values['id']:
                    previous = self.sql(db, 'SELECT * FROM news_subcategories WHERE id = ?',
                                        (values['id'],)).fetchone()
                    if previous is None:
                        abort(404)
                    self.sql(db, 'UPDATE news_subcategories SET en = ?, sw = ?, status = ? WHERE id = ?',
                             (values['en'], values['sw'], status, values['id']))
                    detail = (f"{previous['en']} / {previous['sw']} ({previous['status']}) → "
                              f"{values['en']} / {values['sw']} ({status})")
                    action = 'updated'
                else:
                    parent = values['parent']
                    slug = slugify(values['en'])
                    if parent not in SPECS or not slug:
                        abort(400, 'Choose a category and an English name with letters or digits.')
                    values['id'] = f'{CANONICAL[parent]}/{slug}'
                    created = self.sql(db, """INSERT INTO news_subcategories VALUES (?, ?, ?, ?, ?, ?)
                        ON CONFLICT (parent, slug) DO NOTHING""",
                                       (values['id'], parent, slug, values['en'], values['sw'], status))
                    if not created.rowcount:
                        abort(409, 'A subcategory already uses that URL in this category.')
                    detail = f"{values['en']} / {values['sw']} ({status})"
                    action = 'created'
                self.sql(db, 'INSERT INTO news_taxonomy_audit VALUES (?, ?, ?, ?, ?, ?)',
                         (uuid4().hex, values['id'], user['username'], action, detail,
                          datetime.now(timezone.utc).isoformat()))
                return redirect(url_for('taxonomy_admin.manage'), code=303)
            rows = self.children(db, include_inactive=True)
            history = self.sql(db, 'SELECT * FROM news_taxonomy_audit ORDER BY created_at DESC LIMIT 30').fetchall()
        return render_template('newsroom_taxonomy.html', categories=PRIMARY, labels=LABELS,
                               subcategories=rows, history=history)
