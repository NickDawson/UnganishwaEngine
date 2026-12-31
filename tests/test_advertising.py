from importlib.util import module_from_spec, spec_from_file_location
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from PIL import Image


class CampaignTests(TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        spec = spec_from_file_location('app', Path(__file__).resolve().parents[1] / 'app.py')
        self.portal = module_from_spec(spec)
        with patch.dict('os.environ', UNGANISHWA_DATA_DIR=directory.name, DATABASE_URL='',
                        UNGANISHWA_ADMIN_KEY='test-password', UNGANISHWA_ADMIN_USER='manager'):
            spec.loader.exec_module(self.portal)
        self.portal.app.testing = True
        self.client = self.portal.app.test_client()
        self.assertEqual(self.client.get('/admin/ads').status_code, 302)
        self.client.get('/admin/login')
        with self.client.session_transaction() as session:
            token = session['csrf_token']
        self.client.post('/admin/login', data=dict(username='manager', password='test-password', csrf_token=token))
        self.assertEqual(self.client.get('/admin/ads/new').status_code, 200)
        with self.client.session_transaction() as session:
            self.form = dict(csrf_token=session['csrf_token'], name='Test banner', advertiser='Sample',
                             country='tanzania', starts='2020-01-01', ends='2099-01-01',
                             destination='https://example.org/', amount='45000', paid='on')

    def test_click_origins(self):
        image = BytesIO()
        Image.new('RGB', (100, 25)).save(image, 'PNG')
        image.seek(0)
        self.client.post('/admin/ads/new', data=dict(self.form, desktop=(image, 'a.png')))
        with self.portal.app.app_context():
            key = self.portal.headline_ads('tanzania')[0][0]['id']
            db = self.portal.get_db()
            db.execute('UPDATE ad_campaigns SET clicks=3')
            db.commit()
        url = '/campaign/' + key + '/go'
        with patch.dict('os.environ', GEO_TRUSTED_PROXY_CIDRS='127.0.0.1/32',
                        GEO_COUNTRY_HEADER='CF-IPCountry', GEOIP_DATABASE_PATH=''):
            self.client.head(url)
            for code in ('KE', 'TZ', 'KE', 'XX'):
                self.assertEqual(self.client.get(url, headers={'CF-IPCountry': code}).status_code, 302)
            for peer, forwarded in [('41.59.1.1', '8.8.8.8'), ('127.0.0.1', '196.13.121.10'),
                                    ('2001:4860:4860::8888', '41.59.1.1')]:
                response = self.client.get(url, environ_base={'REMOTE_ADDR': peer},
                                           headers={'X-Forwarded-For': forwarded})
                self.assertEqual(response.status_code, 302)
        page = self.client.get('/admin/ads').get_data(as_text=True)
        for label, total in [('Kenya</span>', 3), ('Tanzania</span>', 2), ('United States</span>', 1),
                             ('Unknown</span>', 1), ('Before tracking', 3)]:
            self.assertIn(f'{label} · <strong>{total}</strong>', page)

    def test_all_editions_clicks(self):
        image = BytesIO()
        Image.new('RGB', (100, 25)).save(image, 'PNG')
        image.seek(0)
        self.client.post('/admin/ads/new', data=dict(self.form, country='all', desktop=(image, 'a.png')))
        with self.portal.app.app_context():
            key = self.portal.headline_ads('kenya')[0][0]['id']
        url = f'/campaign/{key}/go?edition='
        with patch('advertising.visitor_country', side_effect=['Unknown', 'Unknown', 'TZ']):
            for edition in ('kenya', 'invalid', 'kenya'):
                self.assertEqual(self.client.get(url + edition).status_code, 302)
        with self.client.session_transaction() as session:
            session['public_country'] = 'uganda'
        with patch('advertising.visitor_country', return_value='Unknown'):
            self.assertEqual(self.client.get(url.split('?')[0]).status_code, 302)
        page = self.client.get('/admin/ads').get_data(as_text=True)
        for label in ('Uganda (edition)', 'Kenya (edition)', 'Unknown', 'Tanzania'):
            self.assertIn(f'{label}</span> · <strong>1</strong>', page)

    def test_campaign(self):
        image = BytesIO()
        Image.new('RGB', (100, 25)).save(image, 'PNG')
        result = self.client.post('/admin/ads/new', data=dict(self.form, desktop=(BytesIO(image.getvalue()), 'a.png'),
                                  mobile=(BytesIO(image.getvalue()), 'm.png')), follow_redirects=True)
        self.assertIn(b'45,000', result.data)
        with self.portal.app.app_context():
            key = self.portal.headline_ads('tanzania')[0][0]['id']
            self.assertFalse(self.portal.headline_ads('kenya')[0])
        base = '/campaign/' + key
        edit = '/admin/ads/' + key
        self.assertEqual(self.client.get(edit + '/edit').status_code, 200)
        stories = [dict(title='Story', source='Sample', published='', summary='', link='https://example.org/')] * 8
        with patch.object(self.portal.newsroom, 'public_article_page', return_value=(stories,8,1,1,None)):
            page = self.client.get('/').data
            self.assertEqual(page.count(b'data-campaign-view'), 1)
            self.assertIn((base + '/go?edition=tanzania').encode(), page)
            self.assertLess(page.index(b'data-campaign-view'), page.index(b'id="latest"'))
        for size in ('desktop','mobile'):
            self.assertEqual(self.client.get(base + '/' + size + '.webp').mimetype, 'image/webp')
        self.assertEqual(self.client.post(base + '/view').status_code, 204)
        self.assertEqual(self.client.get(base + '/go').location, self.form['destination'])
        self.assertIn(b'100.00%', self.client.get('/admin/ads').data)
        self.assertEqual(self.client.post(edit + '/toggle').status_code, 400)
        self.client.post(edit + '/toggle', data=self.form)
        self.assertEqual(self.client.get(base + '/go').status_code, 404)
        self.client.post(edit + '/toggle', data=self.form)
        self.assertEqual(self.client.get(base + '/go').status_code, 302)
        for status, start, end in [(b'Expired','2020-01-01','2020-02-01'),(b'Scheduled','2098-01-01','2099-01-01')]:
            response = self.client.post(edit + '/edit', data=dict(self.form, starts=start, ends=end), follow_redirects=True)
            self.assertIn(status, response.data)
            with self.portal.app.app_context():
                self.assertFalse(self.portal.headline_ads('tanzania')[0])

    def test_invalid_input(self):
        for changes in (dict(destination='javascript:alert(1)'), dict(ends='2019-01-01'),
                        dict(desktop=(BytesIO(b'invalid'), 'bad.png'))):
            response = self.client.post('/admin/ads/new', data=dict(self.form, **changes))
            self.assertIn(b'role="alert"', response.data)

    def test_quote_to_ad(self):
        from bs4 import BeautifulSoup
        visitor = self.portal.app.test_client()
        self.assertEqual(visitor.get('/admin/ad-requests').status_code, 302)
        stories = [dict(title='Story', source='Sample', published='', summary='', link='https://example.org/')] * 3
        with patch.object(self.portal.newsroom, 'public_article_page', return_value=(stories,3,1,1,None)):
            home = BeautifulSoup(visitor.get('/').data, 'html.parser')
            for section in ('header', 'footer', '.edition-ad'):
                self.assertTrue(home.select_one(section + ' a[href="/advertise"]'))
        page = visitor.get('/advertise')
        self.assertEqual(page.status_code, 200)
        self.assertIn(b'Why advertise with us?', page.data)
        for label in (b'Our audience', b'Page views', b'Unique visitors', b'Country editions', b'All-time site traffic'):
            self.assertNotIn(label, page.data)
        token = BeautifulSoup(page.data, 'html.parser').select_one('#quote input[name=token]')['value']
        data = dict(contact='Asha', company='Example Ltd', email='asha@example.org',
                    country='kenya', duration='30', format='Desktop and mobile banner',
                    budget='432198', message='Opening this month', token=token)
        self.assertEqual(visitor.post('/advertise', data=dict(data, email='oops')).status_code, 400)
        self.assertEqual(visitor.post('/advertise', data=dict(data, token='')).status_code, 400)
        result = visitor.post('/advertise', data=data, follow_redirects=True)
        self.assertIn(b'We received your request', result.data)
        self.assertNotIn(b'432198', result.data)
        self.assertIn(b'Example Ltd', self.client.get('/admin/ad-requests').data)
        path = '/admin/ads/new?ref=' + token
        self.assertEqual(self.client.get(path).status_code, 409)
        review = '/admin/ad-requests/' + token + '/status'
        for status in ('Contacted', 'Rejected', 'Approved'):
            response = self.client.post(review, data=dict(status=status, csrf_token=self.form['csrf_token']),
                                        follow_redirects=True)
            self.assertIn(status.encode(), response.data)
        self.assertIn(b'Create Advertisement', response.data)
        form = BeautifulSoup(self.client.get(path).data, 'html.parser')
        self.assertEqual(form.select_one('[name=advertiser]')['value'], 'Example Ltd')
        self.assertEqual(form.select_one('[name=country] option[selected]')['value'], 'kenya')
        self.assertTrue(form.select_one('[name=paused][checked]'))
        self.assertNotEqual(form.select_one('[name=amount]')['value'], '432198')
        image = BytesIO()
        Image.new('RGB', (100, 25)).save(image, 'PNG')
        saved = self.client.post(path, data=dict(self.form, paused='on', desktop=(BytesIO(image.getvalue()), 'a.png')),
                                 follow_redirects=True)
        self.assertIn(b'Paused', saved.data)
        self.assertIn(b'Converted', self.client.get('/admin/ad-requests').data)
        self.assertTrue(self.client.get(path).location.endswith('/edit'))
        self.assertNotIn(b'432198', visitor.get('/advertise').data)

    def test_slider(self):
        from bs4 import BeautifulSoup
        path = '/admin/ads/rotation'
        token = self.form['csrf_token']
        self.assertEqual(self.client.post(path, data={'seconds': 5}).status_code, 400)
        self.assertEqual(self.client.post(path, data=dict(seconds=0, csrf_token=token)).status_code, 400)
        for n in range(4):
            image = BytesIO()
            Image.new('RGB', (320, 100), (n * 60, 80, 120)).save(image, 'PNG')
            self.client.post('/admin/ads/new', data=dict(self.form, name=f'Banner {n}',
                             desktop=(BytesIO(image.getvalue()), 'ad.png')))
        with self.portal.app.app_context():
            slides, options = self.portal.headline_ads('tanzania')
            self.assertEqual(len({s['id'] for s in slides}), 4)
            self.assertEqual(options['seconds'], 5)
            self.assertTrue(all(options[k] for k in ('dots','autoplay','hover','random_first')))
            self.assertFalse(self.portal.headline_ads('kenya')[0])
        response = self.client.post(path, data=dict(seconds=15, csrf_token=token, dots='on'), follow_redirects=True)
        self.assertIn(b'Slider settings saved', response.data)
        with self.portal.app.app_context():
            slides, options = self.portal.headline_ads('tanzania')
            self.assertEqual(options['seconds'], 15)
            self.assertEqual(options['dots'], 1)
            self.assertFalse(any(options[k] for k in ('autoplay','hover','random_first')))
            self.assertEqual(slides, self.portal.headline_ads('tanzania')[0])
        stories = [dict(title='Story', source='Sample', published='', summary='', link='https://example.org/')] * 4
        with patch.object(self.portal.newsroom, 'public_article_page', return_value=(stories,4,1,1,None)):
            soup = BeautifulSoup(self.client.get('/').data, 'html.parser')
            self.assertEqual(len(soup.select('.ad-slide')), 4)
            self.assertEqual(len(soup.select('.ad-slide:not([hidden])')), 1)
            self.assertEqual(len(soup.select('[data-slider]')), 1)
