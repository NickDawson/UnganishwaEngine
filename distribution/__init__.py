"""Unganishwa Studio routes, versioned persistence and delivery workflow."""
import base64
from datetime import datetime, timedelta, timezone
import hashlib
import hmac
from io import BytesIO
import json
import os
from pathlib import Path
import re
import subprocess
from urllib.parse import urlencode
from uuid import uuid4
from zipfile import ZipFile
from zoneinfo import ZoneInfo

import requests
from flask import (Blueprint, abort, current_app, flash, jsonify, redirect, render_template,
                   request, send_file, url_for)

from editorial import now
from . import channels, content, intelligence, media


SECTIONS = {'feed': 'News Feed', 'trending': 'Trending News', 'content': 'AI Content Studio',
            'creative': 'Creative Studio', 'review': 'Editorial Review', 'calendar': 'Content Calendar',
            'accounts': 'Social Accounts', 'publishing': 'Publishing Center',
            'analytics': 'Analytics', 'settings': 'Settings'}
DRAFT_STATES = ('draft', 'rejected', 'approved', 'failed', 'scheduled', 'ready')
POST_COLUMNS = """p.id, p.article_id, p.article_version, p.campaign, p.platform, p.language,
    p.format, p.status, p.version, p.created_at, p.due_at, p.next_attempt, p.attempts, p.mode,
    p.destination, p.remote_id, p.error, p.published_at, p.reach, p.engagement,
    a.title, a.country, a.topic, a.source, a.status AS article_status, a.version AS current_article_version,
    a.social_summary, EXISTS (SELECT 1 FROM studio_assets s WHERE s.post_id = p.id) AS has_asset"""
POST_JOIN = ' FROM studio_posts p JOIN newsroom_articles a ON a.id = p.article_id '


class Studio:
    def __init__(self, app, room, site):
        self.room, self.sql, self.site = room, room.sql, site
        self.timezone = ZoneInfo(os.environ.get('STUDIO_TIMEZONE', 'Africa/Dar_es_Salaam'))
        self.migrate()
        bp = Blueprint('studio', __name__, url_prefix='/admin/studio')
        bp.before_request(self.staff)
        bp.add_url_rule('/', view_func=self.dashboard, defaults={'section': 'feed'})
        bp.add_url_rule('/view/<section>', endpoint='section', view_func=self.dashboard)
        bp.add_url_rule('/posts/new', view_func=self.create, methods=['POST'])
        bp.add_url_rule('/posts/<post_id>', view_func=self.detail)
        bp.add_url_rule('/posts/<post_id>/actions', view_func=self.update, methods=['POST'])
        bp.add_url_rule('/posts/<post_id>/asset', view_func=self.asset)
        bp.add_url_rule('/campaigns', view_func=self.campaign, methods=['POST'])
        bp.add_url_rule('/api/trends', view_func=self.trends_api)
        bp.add_url_rule('/api/posts/<post_id>', view_func=self.post_api)
        app.register_blueprint(bp)

    def migrate(self):
        with self.room.db() as db:
            if self.room.postgres:
                self.sql(db, 'SELECT pg_advisory_xact_lock(916701)')
            else:
                self.sql(db, 'BEGIN IMMEDIATE')
            self.sql(db, '''CREATE TABLE IF NOT EXISTS studio_schema (
                version TEXT PRIMARY KEY, applied_at TEXT NOT NULL)''')
            applied = {row['version'] for row in self.sql(db, 'SELECT version FROM studio_schema').fetchall()}
            for path in sorted(Path(__file__).with_name('migrations').glob('*.sql')):
                if path.stem in applied:
                    continue
                for statement in path.read_text().split(';'):
                    if statement.strip():
                        self.sql(db, statement)
                self.sql(db, 'INSERT INTO studio_schema VALUES (?, ?)', (path.stem, now()))
            self.sql(db, '''INSERT INTO studio_campaigns VALUES ('daily-news', 'Daily News', ?)
                            ON CONFLICT (slug) DO NOTHING''', (now(),))

    def staff(self):
        if self.room.current_user()['role'] not in ('admin', 'editor'):
            abort(403)

    def scope(self, alias):
        user = self.room.current_user()
        if user['role'] == 'admin':
            return '1 = 1', ()
        countries = user['countries']
        topics = user['categories']
        if not countries or not topics:
            return '1 = 0', ()
        return (f"{alias}.country IN ({','.join('?' for _ in countries)}) AND "
                f"{alias}.topic IN ({','.join('?' for _ in topics)})", tuple(countries + topics))

    def article(self, article_id):
        with self.room.db() as db:
            row = self.sql(db, 'SELECT * FROM newsroom_articles WHERE id = ?', (article_id,)).fetchone()
        if not row:
            abort(404)
        if not self.room.can_access(self.room.current_user(), row):
            abort(403)
        return dict(row)

    def posts(self, db, predicate, params=(), *, order='p.created_at DESC', limit=100):
        scope, scoped = self.scope('a')
        query = f'SELECT {POST_COLUMNS}' + POST_JOIN + f'WHERE ({predicate}) AND ({scope}) ORDER BY {order} LIMIT ?'
        return [dict(row) for row in self.sql(db, query, (*params, *scoped, limit)).fetchall()]

    def post(self, db, post_id, include_copy=True):
        rows = self.posts(db, 'p.id = ?', (post_id,), limit=1)
        if not rows:
            abort(404)
        post = rows[0]
        if include_copy:
            draft = self.sql(db, 'SELECT copy, image, credit, version FROM studio_posts WHERE id = ?',
                             (post_id,)).fetchone()
            if draft['version'] != post['version']:
                abort(409, 'This draft changed. Reload and try again.')
            post.update(draft)
            post['copy'] = json.loads(post['copy'])
        return post

    def track_link(self, post):
        params = {'utm_source': post['platform'], 'utm_medium': 'social',
                  'utm_campaign': post['campaign'], 'utm_content': post['id']}
        if post['language'] == 'sw':
            params['language'] = 'Kiswahili'
        return f"{self.site}/story/{post['article_id']}?{urlencode(params)}"

    def ranked(self, collapse=True):
        scope, params = self.scope('a')
        with self.room.db() as db:
            story_id = request.args.get('article')
            selection = ' AND a.id = ?' if story_id else ''
            if story_id:
                params = (*params, story_id)
            rows = self.sql(db, f"""SELECT a.id, a.title, a.source, a.country, a.topic, a.link, a.published,
                a.created_at, a.social_summary FROM newsroom_articles a
                WHERE a.status = 'published' AND ({scope}){selection}
                ORDER BY a.created_at DESC, a.id LIMIT 500""", params).fetchall()
        # Keep source text and normalized URL tokens internal to the ranking process.
        return intelligence.rank(rows, request.args.get('country'), request.args.get('topic'), collapse=collapse)

    def trends_api(self):
        public_fields = ('id', 'title', 'source', 'country', 'topic', 'score', 'signal', 'duplicates')
        return jsonify(stories=[{key: row[key] for key in public_fields} for row in self.ranked()[:75]])

    def post_api(self, post_id):
        with self.room.db() as db:
            post = self.post(db, post_id)
        fields = ('id', 'article_id', 'platform', 'language', 'format', 'copy',
                  'status', 'version', 'due_at', 'published_at', 'has_asset')
        return jsonify({**{key: post[key] for key in fields}, 'link': self.track_link(post)})

    def dashboard(self, section):
        if section not in SECTIONS:
            abort(404)
        rows, campaigns, ranked, stats = [], [], [], None
        if section in ('feed', 'trending'):
            ranked = self.ranked(collapse=section == 'trending')
            if section == 'feed':
                ranked.sort(key=lambda row: row['created_at'], reverse=True)
            ranked = ranked[:75]
        with self.room.db() as db:
            if section in ('feed', 'trending', 'settings'):
                campaigns = self.sql(db, 'SELECT * FROM studio_campaigns ORDER BY name').fetchall()
            if section in ('content', 'creative', 'review', 'calendar', 'publishing'):
                where = {
                    'content': '1 = 1', 'creative': '1 = 1',
                    'review': "p.status IN ('draft', 'approved', 'rejected')",
                    'calendar': 'p.due_at IS NOT NULL',
                    'publishing': "p.status IN ('scheduled','ready','sending','published','failed','uncertain')",
                }[section]
                order = 'p.due_at DESC' if section == 'calendar' else 'p.created_at DESC'
                rows = self.posts(db, where, order=order)
            if section == 'analytics':
                stats = self.analytics(db)
        return render_template('studio_dashboard.html', sections=SECTIONS, section=section,
                               rows=rows, campaigns=campaigns, stories=ranked, stats=stats,
                               platforms=content.PLATFORMS, languages=content.LANGUAGES,
                               formats=content.FORMATS, countries=self.room.countries, topics=self.room.categories,
                               accounts={key: [label for lang, label in content.LANGUAGES.items()
                                               if channels.configuration(key, lang)] for key in content.PLATFORMS},
                               local=self.local, live=os.getenv('STUDIO_LIVE_PUBLISHING') == '1')

    def local(self, value):
        return datetime.fromisoformat(value).astimezone(self.timezone).strftime('%d %b %Y, %H:%M %Z') if value else '—'

    def detail(self, post_id):
        with self.room.db() as db:
            post = self.post(db, post_id)
            events = self.sql(db, '''SELECT * FROM studio_events WHERE post_id = ?
                                   ORDER BY created_at DESC LIMIT 100''', (post_id,)).fetchall()
        link = self.track_link(post)
        return render_template('studio_detail.html', post=post, events=events,
                               article=self.article(post['article_id']), link=link,
                               publish_copy=content.post_text(post['copy'], link) if post['copy'] else '',
                               sections=SECTIONS, fields=content.FIELDS, platforms=content.PLATFORMS,
                               languages=content.LANGUAGES, local=self.local, timezone=str(self.timezone),
                               direct=bool(self.direct_account(post)), editable=post['status'] in DRAFT_STATES)

    def event(self, db, post_id, actor, action, detail=''):
        self.sql(db, 'INSERT INTO studio_events VALUES (?, ?, ?, ?, ?, ?)',
                 (uuid4().hex, post_id, actor, action, detail, now()))

    def campaign(self):
        if self.room.current_user()['role'] != 'admin':
            abort(403)
        slug, name = request.form.get('slug', ''), request.form.get('name', '').strip()
        if not re.fullmatch(r'[a-z0-9][a-z0-9-]{0,59}', slug) or not 1 <= len(name) <= 100:
            abort(400, 'Enter a valid campaign slug and name.')
        with self.room.db() as db:
            changed = self.sql(db, 'INSERT INTO studio_campaigns VALUES (?, ?, ?) ON CONFLICT (slug) DO NOTHING',
                               (slug, name, now())).rowcount
            if not changed:
                abort(409, 'This campaign slug already exists.')
        return redirect(url_for('studio.section', section='settings'), code=303)

    def create(self):
        article = self.article(request.form.get('article_id'))
        if article['status'] != 'published' or not article['social_summary']:
            abort(409, 'Publish a public share summary in the newsroom before creating a distribution draft.')
        platform, language, kind, campaign = (request.form.get(key) for key in
                                              ('platform', 'language', 'format', 'campaign'))
        if (platform not in content.PLATFORMS or language not in content.LANGUAGES or
                kind not in content.FORMATS):
            abort(400, 'Select a supported platform, language and format.')
        post_id = uuid4().hex
        with self.room.db() as db:
            if not self.sql(db, 'SELECT slug FROM studio_campaigns WHERE slug = ?', (campaign,)).fetchone():
                abort(400, 'Select an existing campaign.')
            self.sql(db, '''INSERT INTO studio_posts (id, article_id, article_version, campaign, platform,
                            language, format, copy, status, version, created_at)
                            VALUES (?, ?, ?, ?, ?, ?, ?, '{}', 'draft', 1, ?)''',
                     (post_id, article['id'], article['version'], campaign, platform, language, kind, now()))
            self.event(db, post_id, self.room.current_user()['username'], 'created')
        return redirect(url_for('studio.detail', post_id=post_id), code=303)

    def change(self, db, post, actor, action, values, detail='', require_current=False):
        assignments = ', '.join(f'{column} = ?' for column in values)
        source = '''AND EXISTS (SELECT 1 FROM newsroom_articles a WHERE a.id = studio_posts.article_id
                    AND a.version = studio_posts.article_version AND a.status = 'published'
                    AND a.social_summary IS NOT NULL AND a.social_summary <> '')''' if require_current else ''
        changed = self.sql(db, f'''UPDATE studio_posts SET {assignments}, version = version + 1
                               WHERE id = ? AND version = ? {source}''',
                           (*values.values(), post['id'], post['version'])).rowcount
        if changed:
            self.event(db, post['id'], actor, action, detail)
        return changed

    @staticmethod
    def source_current(post):
        return (post['article_status'] == 'published' and bool(post['social_summary']) and
                post['article_version'] == post['current_article_version'])

    def update(self, post_id):
        with self.room.db() as db:
            post = self.post(db, post_id)
        if request.form.get('version', type=int) != post['version']:
            abort(409, 'This draft changed. Reload it before submitting again.')
        action = request.form.get('action')
        context = {'asset': None, 'clear_asset': False, 'detail': ''}
        try:
            values = self.transition(post, action, context)
        except (ValueError, requests.RequestException, KeyError, TypeError, AttributeError,
                OSError, ImportError, subprocess.SubprocessError) as exc:
            if isinstance(exc, ValueError) and action != 'generate':
                flash(str(exc))
            else:
                flash('The operation could not finish. Check the Studio runtime or enter copy manually.')
            return redirect(url_for('studio.detail', post_id=post_id), code=303)
        with self.room.db() as db:
            if not self.change(db, post, self.room.current_user()['username'], action, values, context['detail'],
                               require_current=action in ('render', 'approve', 'schedule')
                               or (action == 'confirm' and post['status'] == 'ready')):
                abort(409, 'This draft changed. Reload it before submitting again.')
            if context['clear_asset']:
                self.sql(db, 'DELETE FROM studio_assets WHERE post_id = ?', (post_id,))
            if context['asset']:
                payload, mime, filename = context['asset']
                self.sql(db, '''INSERT INTO studio_assets VALUES (?, ?, ?, ?)
                    ON CONFLICT (post_id) DO UPDATE SET content = excluded.content, mime = excluded.mime,
                    filename = excluded.filename''', (post_id, base64.b64encode(payload).decode('ascii'), mime, filename))
        return redirect(url_for('studio.detail', post_id=post_id), code=303)

    def direct_account(self, post):
        if post['platform'] == 'youtube' and post['format'] != 'video':
            return None
        return channels.configuration(post['platform'], post['language'])

    def transition(self, post, action, context):
        state = post['status']
        if action in ('save', 'generate', 'image', 'render', 'reject', 'reopen') and state not in DRAFT_STATES:
            abort(409, 'This draft is already in delivery or has been published.')
        reset = dict(status='draft', due_at=None, next_attempt=None, attempts=0, mode='manual',
                     destination=None, error=None)
        if action in ('save', 'generate'):
            article = self.article(post['article_id'])
            if article['status'] != 'published' or not article['social_summary']:
                abort(409, 'The public story must be available before drafting a post.')
            if action == 'generate':
                if not article['summary'].strip():
                    raise ValueError('A source excerpt is required for AI generation.')
                copy = content.generate(article, post['platform'], post['language'])
            else:
                copy = content.validate({key: request.form.get(key) for key in content.FIELDS}, post['platform'])
            context['clear_asset'] = True
            return dict(reset, copy=json.dumps(copy, ensure_ascii=False), article_version=article['version'])
        if action == 'image':
            upload = request.files.get('image')
            context['clear_asset'] = True
            if not upload or not upload.filename:
                if request.form.get('remove_image') != '1':
                    raise ValueError('Choose an image or remove the existing image.')
                return dict(reset, image=None, credit=None)
            credit = request.form.get('credit', '').strip()
            if request.form.get('rights') != '1' or not 1 <= len(credit) <= 100:
                raise ValueError('Confirm distribution rights and enter the image credit.')
            context['detail'] = f'Rights attested by editor. Credit: {credit}'
            return dict(reset, image=media.normalize_image(upload), credit=credit)
        if action == 'render':
            if not post['copy'] or not self.source_current(post):
                abort(409, 'Save current source-grounded copy first.')
            context['asset'] = media.render(post, post['copy'])
            return reset
        if action in ('reject', 'reopen'):
            if action == 'reject':
                reason = request.form.get('note', '').strip()
                if not 1 <= len(reason) <= 500:
                    raise ValueError('Enter a rejection reason.')
                context['detail'] = reason
            return dict(reset, status='rejected' if action == 'reject' else 'draft')
        if action == 'approve' and state == 'draft':
            if not self.source_current(post) or not post['copy'] or not post['has_asset']:
                abort(409, 'Save and render current copy before approval.')
            if request.form.get('verified') != '1':
                raise ValueError('Confirm that you reviewed the source, copy and creative.')
            return {'status': 'approved'}
        if action == 'schedule' and state == 'approved':
            if not self.source_current(post):
                abort(409, 'The story changed. Review and approve a fresh draft.')
            local = datetime.strptime(request.form.get('due_at', ''), '%Y-%m-%dT%H:%M')
            due = local.replace(tzinfo=self.timezone).astimezone(timezone.utc).isoformat()
            mode = request.form.get('mode')
            config = self.direct_account(post)
            if mode not in ('manual', 'direct') or (mode == 'direct' and not config):
                raise ValueError('Choose assisted publishing or authorize a live account.')
            return dict(status='scheduled', mode=mode, due_at=due, next_attempt=due,
                        destination=config.binding if mode == 'direct' else None)
        if action == 'confirm' and (state == 'ready' or
                state == 'uncertain' and self.room.current_user()['role'] == 'admin'):
            if state == 'ready' and not self.source_current(post):
                abort(409, 'The story changed. Review and approve a fresh draft.')
            reference = request.form.get('reference', '').strip()
            if not 1 <= len(reference) <= 250:
                raise ValueError('Enter the platform post URL or message reference.')
            return dict(status='published', remote_id=reference, published_at=now(), error=None)
        if action == 'resolve' and state == 'uncertain' and self.room.current_user()['role'] == 'admin':
            if request.form.get('verified') != '1':
                raise ValueError('Confirm that you checked the platform for delivery.')
            return dict(status='failed', next_attempt=None, error='Administrator verified that no post was delivered.')
        if action == 'metrics' and state == 'published':
            values = {key: request.form.get(key, type=int) for key in ('reach', 'engagement')}
            if any(value is None or not 0 <= value <= 2_147_483_647 for value in values.values()):
                raise ValueError('Enter non-negative reach and engagement totals.')
            return values
        abort(409, 'This action is unavailable in the current state.')

    def asset(self, post_id):
        with self.room.db() as db:
            self.post(db, post_id, include_copy=False)
            row = self.sql(db, 'SELECT * FROM studio_assets WHERE post_id = ?', (post_id,)).fetchone()
        if not row:
            abort(404)
        data = BytesIO(base64.b64decode(row['content']))
        slide = request.args.get('slide', type=int)
        mime, filename = row['mime'], row['filename']
        download = request.args.get('download') == '1' or mime == 'application/zip'
        if slide is not None:
            if mime != 'application/zip' or not 1 <= slide <= 3:
                abort(404)
            filename = f'{slide:02d}.png'
            with ZipFile(data) as archive:
                data = BytesIO(archive.read(filename))
            mime, download = 'image/png', False
        response = send_file(data, mimetype=mime, download_name=filename, as_attachment=download)
        response.headers['Cache-Control'] = 'no-store'
        response.headers['X-Content-Type-Options'] = 'nosniff'
        return response

    def record_visit(self, article_id, args, visitor):
        post_id = args.get('utm_content', '')
        if not visitor or not re.fullmatch(r'[0-9a-f]{32}', post_id):
            return
        with self.room.db() as db:
            found = self.sql(db, '''SELECT id FROM studio_posts WHERE id = ? AND article_id = ? AND platform = ?
                AND campaign = ? AND status IN ('published', 'ready', 'sending', 'uncertain')''',
                             (post_id, article_id, args.get('utm_source'), args.get('utm_campaign'))).fetchone()
            if found and args.get('utm_medium') == 'social':
                day = datetime.now(self.timezone).date().isoformat()
                pseudonym = hmac.new(str(current_app.secret_key).encode(), f'{day}:{visitor}'.encode(),
                                     hashlib.sha256).hexdigest()
                self.sql(db, '''INSERT INTO studio_visits VALUES (?, ?, ?, ?)
                    ON CONFLICT (post_id, day, visitor) DO NOTHING''', (uuid4().hex, post_id, day, pseudonym))

    def analytics(self, db):
        scope, params = self.scope('a')
        since = (datetime.now(timezone.utc) - timedelta(days=90)).isoformat()
        rows = self.sql(db, '''SELECT p.id, p.platform, p.campaign, p.format, p.language, p.status,
            p.copy, p.published_at, p.reach, p.engagement, a.topic, a.title,
            (SELECT COUNT(*) FROM studio_visits v WHERE v.post_id = p.id) AS visits
            ''' + POST_JOIN + f' WHERE p.created_at >= ? AND ({scope})', (since, *params)).fetchall()
        campaigns, patterns = {}, {}
        for row in rows:
            aggregate = campaigns.setdefault(row['campaign'], dict(visits=0, published=0, failed=0,
                                                                     reach=0, engagement=0, measured=0))
            aggregate['visits'] += row['visits']
            aggregate['failed'] += row['status'] in ('failed', 'uncertain')
            if row['status'] != 'published':
                continue
            aggregate['published'] += 1
            if row['reach'] is not None:
                aggregate['reach'] += row['reach']
                aggregate['engagement'] += row['engagement']
                aggregate['measured'] += 1
            hook = json.loads(row['copy']).get('hook', '')
            hour = datetime.fromisoformat(row['published_at']).astimezone(self.timezone).hour
            hour = f'{hour // 3 * 3:02d}:00–{hour // 3 * 3 + 2:02d}:59'
            for dimension, label in (('Category', row['topic']), ('Format', row['format']),
                                     ('Local time', hour),
                                     ('Hook opening', ' '.join(hook.split()[:3]).casefold())):
                if not label:
                    continue
                bucket = patterns.setdefault((row['platform'], row['language'], dimension, label), [0, 0])
                bucket[0] += row['visits']
                bucket[1] += 1
        recommendations = {}
        for (platform, language, dimension, label), (visits, posts) in patterns.items():
            key = (platform, language, dimension)
            if posts >= 3 and visits > 0:
                average = visits / posts
                previous = recommendations.get(key)
                if not previous or (average, posts, label) > (previous[1], previous[2], previous[0]):
                    recommendations[key] = (label, average, posts)
        performance = sorted((row for row in rows if row['status'] == 'published'),
                             key=lambda row: (row['visits'], row['published_at']), reverse=True)[:30]
        return dict(campaigns=sorted(campaigns.items()), performance=performance,
                    recommendations=sorted(recommendations.items()))

    def run_due(self, limit=30):
        """Claim with compare-and-swap and never replay an ambiguous external send."""
        checked = now()
        with self.room.db() as db:
            rows = self.sql(db, """SELECT id FROM studio_posts
                WHERE status IN ('scheduled', 'sending') AND next_attempt <= ?
                ORDER BY next_attempt, id LIMIT ?""", (checked, limit)).fetchall()
        for row in rows:
            with self.room.db() as db:
                current = self.sql(db, 'SELECT ' + POST_COLUMNS + ', p.copy' + POST_JOIN + """
                    WHERE p.id = ? AND p.status IN ('scheduled', 'sending') AND p.next_attempt <= ?
                """, (row['id'], checked)).fetchone()
                if not current:
                    continue
                post = dict(current)
                if post['status'] == 'sending':
                    self.change(db, post, 'worker', 'uncertain', dict(status='uncertain', next_attempt=None,
                                error='Worker stopped before recording the delivery result.'))
                    continue
                if not self.source_current(post):
                    self.change(db, post, 'worker', 'failed', dict(status='failed', next_attempt=None,
                                error='The source changed or is no longer visible. Review again.'))
                    continue
                if post['mode'] == 'manual':
                    self.change(db, post, 'worker', 'ready', dict(status='ready', next_attempt=None),
                                require_current=True)
                    continue
                attempts = post['attempts'] + 1
                claim_until = (datetime.now(timezone.utc) + timedelta(minutes=5)).isoformat()
                if not self.change(db, post, 'worker', 'sending',
                                   dict(status='sending', next_attempt=claim_until, attempts=attempts),
                                   require_current=True):
                    continue
            post['version'] += 1
            payload = None
            if post['platform'] == 'youtube':
                with self.room.db() as db:
                    asset = self.sql(db, "SELECT content FROM studio_assets WHERE post_id = ? AND mime = 'video/mp4'",
                                     (post['id'],)).fetchone()
                if asset:
                    payload = base64.b64decode(asset['content'])
            try:
                remote_id = channels.deliver(post, json.loads(post['copy']), self.track_link(post), payload)
            except channels.DeliveryError as exc:
                state = 'scheduled' if exc.state == 'retry' and attempts < 5 else (
                    'failed' if exc.state == 'retry' else exc.state)
                retry = (datetime.now(timezone.utc) + timedelta(seconds=min(86400, exc.delay * 2**(attempts - 1)))
                         ).isoformat() if state == 'scheduled' else None
                values = dict(status=state, error=str(exc), next_attempt=retry)
                action = 'retry scheduled' if retry else state
            else:
                values = dict(status='published', remote_id=remote_id, published_at=now(),
                              next_attempt=None, error=None)
                action = 'published'
            with self.room.db() as db:
                self.change(db, post, 'worker', action, values, values.get('error') or '')
        return len(rows)
