from datetime import datetime, timedelta, timezone
from importlib.util import module_from_spec, spec_from_file_location
from io import BytesIO
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch
from urllib.parse import urlsplit
from zipfile import ZipFile

from PIL import Image

from distribution import channels, content, intelligence, media
from editorial import now


COPY = {
    'hook': 'What changed for local businesses?',
    'headline': 'Tanzania opens a new market in Dar es Salaam',
    'summary': 'The new market includes stalls for local vendors.',
    'caption': 'A new market in Dar es Salaam includes space for local vendors.',
    'hashtags': '#DarEsSalaam #Business',
    'cta': 'Read the full story',
    'script': 'A new market in Dar es Salaam includes stalls for local vendors.',
}


class StudioTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        directory = TemporaryDirectory()
        cls.addClassCleanup(directory.cleanup)
        secret = patch.dict(os.environ, {'UNGANISHWA_DATA_DIR': directory.name, 'DATABASE_URL': '',
                                         'FLASK_SECRET_KEY': 'studio-testing', 'UNGANISHWA_ADMIN_KEY': 'owner-password',
                                         'STUDIO_LIVE_PUBLISHING': '0'})
        secret.start()
        cls.addClassCleanup(secret.stop)
        spec = spec_from_file_location('studio_test_app', Path(__file__).resolve().parents[1] / 'app.py')
        cls.module = module_from_spec(spec)
        sys.modules[spec.name] = cls.module
        cls.addClassCleanup(sys.modules.pop, spec.name)
        spec.loader.exec_module(cls.module)
        cls.app, cls.studio = cls.module.app, cls.module.studio
        cls.app.config['TESTING'] = True

    def setUp(self):
        self.client = self.app.test_client()
        self.room = self.studio.room
        with self.room.db() as db:
            for table in ('studio_visits', 'studio_assets', 'studio_events', 'studio_posts', 'news_article_subcategories',
                          'newsroom_articles', 'newsroom_users'):
                self.room.sql(db, f'DELETE FROM {table}')
            for country, key in (('tanzania', 'a'), ('kenya', 'b')):
                self.room.sql(db, """INSERT INTO newsroom_articles
                  (id, source, country, title, summary, link, published, topic, status,
                  version, created_at, updated_at, social_summary)
                  VALUES (?, ?, ?, ?, ?, ?, ?, 'Business', 'published', 1, ?, ?, ?)""",
                  (key * 64, 'Publisher', country, COPY['headline'], COPY['summary'],
                   f'https://example.com/{key}', now(), now(), now(), COPY['summary']))
        self.login()

    def login(self, username='admin', password='owner-password'):
        self.client = self.app.test_client()
        self.client.get('/admin/login')
        response = self.client.post('/admin/login',
                                    data={'username': username, 'password': password, 'csrf_token': self.token()})
        self.assertEqual(response.status_code, 302)

    def token(self):
        with self.client.session_transaction() as session:
            return session['csrf_token']

    def create(self, platform='whatsapp', article='a', kind='poster'):
        response = self.client.post('/admin/studio/posts/new', data={
            'csrf_token': self.token(), 'article_id': article * 64, 'platform': platform,
            'language': 'en', 'format': kind, 'campaign': 'daily-news',
        })
        self.assertEqual(response.status_code, 303, response.text)
        return response.location

    def json(self, page):
        response = self.client.get('/admin/studio/api/posts/' + page.split('/')[-1])
        self.assertEqual(response.status_code, 200, response.text)
        return response.json

    def action(self, page, action, status=303, **fields):
        data = {'csrf_token': self.token(), 'version': self.json(page)['version'], 'action': action}
        data.update(fields)
        response = self.client.post(page + '/actions', data=data)
        self.assertEqual(response.status_code, status, response.text)
        return response

    def approved(self, platform='whatsapp'):
        page = self.create(platform)
        self.action(page, 'save', **COPY)
        self.action(page, 'render')
        self.action(page, 'approve', verified='1')
        return page

    def schedule(self, page, mode='manual'):
        local = datetime.now(self.studio.timezone) - timedelta(minutes=1)
        self.action(page, 'schedule', mode=mode, due_at=local.strftime('%Y-%m-%dT%H:%M'))

    def test_taxonomy_catalog_editor_assignment_and_public_filters(self):
        catalog = self.client.get('/api/v1/topics').json
        self.assertEqual(len(catalog['categories']), 14)
        business = next(row for row in catalog['categories'] if row['key'] == 'Business')
        self.assertEqual((business['id'], business['slug'], business['sw']),
                         ('CAT-004', 'business-economy', 'Biashara na Uchumi'))
        tags = {row['slug']: row['id'] for row in business['children']}
        admin_url = '/admin/news/' + 'a' * 64
        self.assertIn('Subcategories', self.client.get(admin_url).text)
        assigned = self.client.post(admin_url, data={
            'csrf_token': self.token(), 'version': '1', 'action': 'subcategories',
            'subcategory': [tags['fintech'], tags['investment']],
        })
        self.assertEqual(assigned.status_code, 303)
        path = '/news/tanzania/business-economy/fintech'
        page = self.client.get(path)
        self.assertEqual(page.status_code, 200)
        self.assertIn(COPY['headline'], page.text)
        endpoint = '/api/v1/articles?country=tanzania&topic=Business&subcategory=fintech'
        self.assertEqual(self.client.get(endpoint).json['pagination']['total'], 1)
        self.assertEqual(self.client.get('/api/v1/articles?topic=Sports&subcategory=fintech').status_code, 400)
        archived = self.client.post('/admin/taxonomy/', data={
            'csrf_token': self.token(), 'id': tags['fintech'], 'en': 'Fintech',
            'sw': 'Teknolojia ya Fedha', 'status': 'archived',
        })
        self.addCleanup(self.restore_fintech)
        self.assertEqual(archived.status_code, 303)
        self.assertEqual(self.client.get(path).status_code, 404)
        self.assertEqual(self.client.get('/news/tanzania/business').status_code, 200)
        self.assertIn('archived', self.client.get('/admin/taxonomy/').text)
        with self.room.db() as db:
            self.assertIn(tags['fintech'], self.room.taxonomy.tags(db, 'a' * 64))

    def restore_fintech(self):
        with self.room.db() as db:
            self.room.sql(db, "UPDATE news_subcategories SET status = 'active' WHERE id = 'business-economy/fintech'")
            self.room.sql(db, "DELETE FROM news_article_subcategories WHERE article_id = ?", ('a' * 64,))

    def test_taxonomy_ingestion_auto_tags_existing_category(self):
        with patch.dict(os.environ, {'NEWS_AUTO_CATEGORIZE': 'local'}):
            self.room.ingest({'country': 'tanzania', 'source_name': 'Test publisher'}, [{
                'title': 'Fintech investment expands local payment services',
                'summary': 'The company offers mobile money services.',
                'link': 'https://example.com/fintech-investment',
            }])
        endpoint = '/api/v1/articles?country=tanzania&topic=Business&subcategory=fintech'
        self.assertEqual(self.client.get(endpoint).json['pagination']['total'], 1)

    def test_editorial_to_assisted_publication_and_attribution(self):
        page = self.create(kind='carousel')
        self.assertIn('Editorial copy', self.client.get(page).text)
        self.action(page, 'approve', status=409, verified='1')
        with patch('distribution.content.ollama_result', return_value=COPY) as model:
            self.action(page, 'generate')
        self.assertIn(COPY['summary'], model.call_args.args[1])
        self.assertEqual(self.json(page)['copy'], COPY)
        with BytesIO() as buffer:
            Image.new('RGB', (32, 32)).save(buffer, 'PNG')
            self.action(page, 'image', image=(BytesIO(buffer.getvalue()), 'licensed.png'),
                        credit='Photo: newsroom', rights='1')
        self.action(page, 'render')
        with ZipFile(BytesIO(self.client.get(page + '/asset').data)) as archive:
            self.assertEqual(archive.namelist(), ['01.png', '02.png', '03.png'])
        self.assertEqual(self.client.get(page + '/asset?slide=2').mimetype, 'image/png')
        self.action(page, 'approve', verified='1')
        self.action(page, 'schedule', mode='direct', due_at='2020-01-01T12:00')
        self.assertEqual(self.json(page)['status'], 'approved')
        self.schedule(page)
        with patch('distribution.channels.requests.post') as send:
            self.assertEqual(self.studio.run_due(), 1)
            self.assertEqual(self.studio.run_due(), 0)
            send.assert_not_called()
        self.assertEqual(self.json(page)['status'], 'ready')
        self.action(page, 'confirm', reference='WhatsApp message ref')
        self.action(page, 'metrics', reach='90', engagement='12')
        public = self.app.test_client()
        link = urlsplit(self.json(page)['link'])
        for _ in range(2):
            self.assertEqual(public.get(f'{link.path}?{link.query}').status_code, 200)
        with self.room.db() as db:
            self.assertEqual(self.room.sql(db, 'SELECT COUNT(*) AS count FROM studio_visits').fetchone()['count'], 1)
            events = self.room.sql(db, 'SELECT action FROM studio_events ORDER BY created_at').fetchall()
            self.assertEqual([event['action'] for event in events],
                             ['created', 'generate', 'image', 'render', 'approve', 'schedule', 'ready', 'confirm', 'metrics'])
        report = self.client.get('/admin/studio/view/analytics')
        self.assertIn('<td>90</td>', report.text)
        self.assertIn('<td>12</td>', report.text)

    def test_revision_csrf_and_source_change_stop_schedule(self):
        page = self.approved()
        self.action(page, 'reopen', status=409, version=1)
        self.action(page, 'reopen', status=400, csrf_token='wrong')
        self.schedule(page)
        with self.room.db() as db:
            self.room.sql(db, 'UPDATE newsroom_articles SET version = version + 1')
        self.studio.run_due()
        self.assertEqual(self.json(page)['status'], 'failed')
        self.action(page, 'save', **COPY)
        self.assertFalse(self.json(page)['has_asset'])

    def test_scoped_posts_and_categorizer(self):
        page = self.create(article='b')
        for role in ('editor', 'categorizer'):
            with self.room.db() as db:
                self.room.sql(db, '''INSERT INTO newsroom_users VALUES (?, ?, ?, ?, ?, ?, 1, 1, ?)''',
                              (role, role, self.module.generate_password_hash('staff-pass', method='pbkdf2:sha256'), role,
                               '["tanzania"]', '["Business"]', now()))
        self.login('editor', 'staff-pass')
        self.assertEqual(self.client.get('/admin/studio/').status_code, 200)
        self.assertEqual(self.client.get(page).status_code, 404)
        self.assertEqual(len(self.client.get('/admin/studio/api/trends').json['stories']), 1)
        self.assertEqual(self.client.post('/admin/studio/campaigns', data={'csrf_token': self.token()}).status_code, 403)
        self.login('categorizer', 'staff-pass')
        self.assertEqual(self.client.get('/admin/studio/').status_code, 403)

    def test_authorized_whatsapp_template_and_uncertain_delivery(self):
        page = self.approved()
        env = {'STUDIO_LIVE_PUBLISHING': '1', 'STUDIO_WHATSAPP_AUTHORIZED': '1',
               'STUDIO_WHATSAPP_DESTINATION': '12345', 'STUDIO_WHATSAPP_TOKEN': 'test-token',
               'STUDIO_WHATSAPP_RECIPIENT': '255700000000', 'STUDIO_META_GRAPH_VERSION': 'v24.0',
               'STUDIO_WHATSAPP_EN_TEMPLATE': 'daily_news'}
        with patch.dict(os.environ, env, clear=False):
            self.assertIsNone(channels.configuration('whatsapp'))
            with patch.dict(os.environ, {'STUDIO_WHATSAPP_RECIPIENT_OPTED_IN': '1'}):
                self.schedule(page, 'direct')
                response = Mock(status_code=500)
                with patch('distribution.channels.requests.post', return_value=response) as request:
                    self.studio.run_due()
                    self.studio.run_due()
                request.assert_called_once()
                self.assertTrue(request.call_args.args[0].endswith('/12345/messages'))
                payload = request.call_args.kwargs['json']
                self.assertEqual(payload['template']['name'], 'daily_news')
                self.assertIn('utm_source=whatsapp', payload['template']['components'][0]['parameters'][1]['text'])
                self.assertEqual(self.json(page)['status'], 'uncertain')
                self.action(page, 'confirm', reference='wamid.verified')
                self.assertEqual(self.json(page)['status'], 'published')
        self.assertNotIn('tiktok', channels.DIRECT)

    def test_safe_retry_and_remote_confirmation(self):
        page = self.approved('telegram')
        env = {'STUDIO_LIVE_PUBLISHING': '1', 'STUDIO_TELEGRAM_AUTHORIZED': '1',
               'STUDIO_TELEGRAM_DESTINATION': '@unganishwa', 'STUDIO_TELEGRAM_TOKEN': '1234:test-token'}
        with patch.dict(os.environ, env):
            self.schedule(page, 'direct')
            limited = Mock(status_code=429, headers={'Retry-After': '30'})
            sent = Mock(status_code=200, ok=True, is_redirect=False)
            sent.json.return_value = {'ok': True, 'result': {'message_id': 18}}
            with patch('distribution.channels.requests.post', side_effect=[limited, sent]) as send:
                self.studio.run_due()
                self.assertEqual(self.json(page)['status'], 'scheduled')
                self.assertEqual(self.studio.run_due(), 0)
                with self.room.db() as db:
                    self.room.sql(db, 'UPDATE studio_posts SET next_attempt = ?', (now(),))
                self.studio.run_due()
            self.assertEqual(send.call_count, 2)
            self.assertEqual(self.json(page)['status'], 'published')
            self.assertIn('utm_source=telegram', send.call_args.kwargs['json']['text'])


class StudioComponentTests(unittest.TestCase):
    def test_youtube_upload_checks_account_and_includes_link(self):
        destination = 'UC' + 'A' * 22
        account = channels.Account('test-token', destination, '', destination)
        identity = Mock()
        identity.json.return_value = {'items': [{'id': destination}]}
        result = Mock()
        result.json.return_value = {'id': 'a' * 11, 'status': {'privacyStatus': 'public'}}
        with patch('distribution.channels.requests.get', return_value=identity), \
                patch('distribution.channels.send', return_value=result) as send:
            link = 'https://unganishwa.com/story/test?utm_source=youtube'
            reference = channels.upload_youtube(account, COPY, link, b'test-mp4')
        self.assertEqual(reference, 'a' * 11)
        self.assertIn(link.encode(), send.call_args.kwargs['data'])
        self.assertIn(b'test-mp4', send.call_args.kwargs['data'])

    def test_generation_rejects_unsupported_numbers(self):
        article = dict(title='New market opens', summary='The new market has 120 stalls.', source='Source A')
        with patch('distribution.content.ollama_result', return_value=dict(COPY, hook='There are 140 stalls.')):
            with self.assertRaisesRegex(ValueError, 'absent from the source'):
                content.generate(article, 'whatsapp', 'en')

    def test_ranking_counts_distinct_publishers_and_mixed_dates(self):
        current = datetime(2026, 12, 3, 13, tzinfo=timezone.utc)
        first = dict(id='1', country='tanzania', source='Source A', topic='Business', created_at=current.isoformat(),
                     title='Major Tanzanian regional market opens this week', published='Thu, 03 Dec 2026 12:00:00 GMT',
                     link='https://www.example.com/story?utm_medium=rss')
        second = dict(first, id='2', source='Source B',
                      link='https://another.example/story', published=current.isoformat())
        third = dict(first, id='3', link='https://example.com/story')
        stories = intelligence.rank([first, second, third], 'tanzania', 'Business', current)
        self.assertEqual(len(stories), 1)
        self.assertEqual(stories[0]['duplicates'], 2)
        self.assertEqual(stories[0]['signal'], 'Breaking candidate')

    def test_video_and_story_are_real_media(self):
        post = dict(format='video', language='en', country='tanzania', image=None, source='Publisher')
        payload, mime, _ = media.render(post, COPY)
        self.assertEqual(mime, 'video/mp4')
        self.assertIn(b'ftyp', payload[:32])
        payload, mime, _ = media.render(dict(post, format='story'), COPY)
        self.assertEqual(mime, 'image/png')
        with Image.open(BytesIO(payload)) as story:
            self.assertEqual(story.size, (1080, 1920))
