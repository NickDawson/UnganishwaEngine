import hashlib
import hmac
import os
import tempfile
import time
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch, Mock

from bs4 import BeautifulSoup
from visitor_geo import visitor_country


class NewsroomTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.env = patch.dict(os.environ, {'UNGANISHWA_DATA_DIR': cls.temp.name, 'DATABASE_URL': '',
                                         'FLASK_SECRET_KEY': 'test-only', 'NEWS_AUTO_CATEGORIZE': 'local', 'UNGANISHWA_ADMIN_KEY': 'test-owner-password'})
        cls.env.start()
        import app
        cls.module = app
        cls.app = app.app
        cls.app.config['TESTING'] = True
        cls.room = app.newsroom

    @classmethod
    def tearDownClass(cls):
        cls.env.stop()
        cls.temp.cleanup()

    def setUp(self):
        self.client = self.app.test_client()
        with self.room.db() as db:
            for table in ('daily_reports', 'history_attempts', 'prediction_slips', 'football_odds', 'sports_credentials', 'football_follow', 'football_statistics', 'football_fixtures', 'football_ids', 'football_sync', 'football_usage',
                          'sports_name_choices', 'sports_memberships', 'sports_entities', 'sports_analysis',
                          'newsroom_audit', 'newsroom_articles', 'newsroom_users', 'websub_subscriptions', 'trusted_sources'):
                self.room.sql(db, f'DELETE FROM {table}')
            self.room.sql(db, "UPDATE daily_config SET enabled=1,run_at='07:00',market='1x2',pick_limit=6,history_limit=0")
            self.room.sql(db, '''INSERT INTO trusted_sources (id, country, topic, source_name, feed_url, is_active)
                VALUES (1, 'tanzania', 'Business', 'Test Publisher', 'https://example.com/feed', 1)''')
        self.source = {'id': 1, 'country': 'tanzania', 'source_name': 'Test Publisher',
                       'feed_url': 'https://example.com/feed', 'is_active': 1}
        self.article = {'title': 'A new local business story', 'summary': '<p>Local reporting</p>',
                        'link': 'https://example.com/news/1'}

    def token(self, client=None):
        client = client or self.client
        with client.session_transaction() as session:
            return session['csrf_token']

    def login(self, username='admin', password='test-owner-password', client=None):
        client = client or self.client
        page = client.get('/admin/login')
        self.assertEqual(page.status_code, 200)
        self.assertIn('csrf_token', page.text)
        response = client.post('/admin/login', data={'username': username, 'password': password,
                                                    'csrf_token': self.token(client)})
        self.assertEqual(response.status_code, 302)
        client.get('/admin/news')

    def seed(self):
        self.room.ingest(self.source, [self.article])
        with self.room.db() as db:
            return dict(self.room.sql(db, 'SELECT * FROM newsroom_articles').fetchone())

    @patch.dict(os.environ, API_FOOTBALL_KEY='', FOOTBALL_DATA_KEY='', ODDS_API_KEY='schedule-test')
    @patch('sports_providers.requests.get')
    def test_all_leagues_schedule(self, get):
        self.login()
        day = (datetime.now(timezone.utc)+timedelta(days=1)).date().isoformat()
        form = dict(day=day,csrf_token=self.token())
        path = '/admin/sports/scores?mode=schedule'
        leagues = ['soccer_usa_mls','soccer_spain_la_liga']
        get.return_value.status_code = 200
        get.return_value.json.return_value = [dict(key=k,title=k,active=True) for k in leagues+['tennis_atp']]
        self.assertEqual(self.client.post(path,data=form).json['leagues'],leagues)
        for league in leagues + leagues[:1]:
            event = dict(id='123',sport_key=league,home_team=league+' home',away_team=league+' away',
                         commence_time=day+'T20:59:00Z')
            get.return_value.json.return_value = [event,dict(event,id='456',commence_time=day+'T21:00:00Z')]
            self.assertEqual(self.client.post(path,data=dict(form,sport=league)).json['count'],1)
            self.assertTrue(get.call_args.args[0].endswith('/'+league+'/events'))
        self.assertEqual(self.client.post(path,data=dict(form,sport='soccer_invalid')).status_code,503)
        page = self.client.get('/admin/sports/scores?day='+day)
        self.assertIn('all-leagues.js',page.text)
        self.assertIn('23:59 EAT',page.text)
        self.assertEqual(len(BeautifulSoup(page.text,'html.parser').select('article.score-match')),2)
        self.assertFalse(any('/odds' in call.args[0] for call in get.call_args_list))

    @patch.dict(os.environ, API_FOOTBALL_KEY='', FOOTBALL_DATA_KEY='', ODDS_API_KEY='league-test')
    @patch('sports_providers.requests.get')
    def test_international_score_import(self, get):
        self.login()
        day = (datetime.now(timezone.utc)+timedelta(days=2)).date().isoformat()
        catalog = [dict(key='soccer_turkey_super_league',title='Turkey Super League',active=True),
                   dict(key='soccer_usa_mls',title='MLS',active=True),
                   dict(key='basketball_nba',title='NBA',active=True)]
        def response(url, **kwargs):
            if url.endswith('/sports/'):
                return Mock(status_code=200,json=lambda:catalog)
            sport = url.split('/')[-2]
            home,away = ('Istanbul','Ankara') if sport==catalog[0]['key'] else ('Seattle','Miami')
            odds = dict(key='h2h',outcomes=[dict(name=n,price=v) for n,v in
                          [(home,2.1),('Draw',3.2),(away,3.4)]])
            event = dict(id='abc',sport_key=sport,home_team=home,away_team=away,
                         commence_time=day+'T17:00:00Z',
                         bookmakers=[dict(key='demo',title='Demo',markets=[odds])])
            return Mock(status_code=200,json=lambda:[event,dict(event,id='late',commence_time=day+'T22:00:00Z')])
        get.side_effect = response
        path = '/admin/sports/scores'
        form = dict(day=day,csrf_token=self.token())
        listing = self.client.post(path+'?mode=leagues',data=form)
        self.assertIn('Turkey Super League',listing.text)
        self.assertNotIn('basketball_nba',listing.text)
        for sport in (catalog[0],catalog[1],catalog[0]):
            page = self.client.post(path+'?mode=international',data=dict(form,sport=sport['key']),follow_redirects=True)
            self.assertIn('Market estimate',page.text)
        self.assertIn('Seattle',page.text)
        self.assertIn('Istanbul',page.text)
        self.assertEqual(len(BeautifulSoup(page.text,'html.parser').select('article.score-match')),2)
        self.assertIn('Upcoming (2)',self.client.get('/admin/sports/fixtures?day='+day).text)
        self.assertEqual(self.client.post(path+'?mode=international',data={'day':day}).status_code,400)

    @patch.dict(os.environ, API_FOOTBALL_KEY='', FOOTBALL_DATA_KEY='', ODDS_API_KEY='')
    @patch('sports_providers.requests.get')
    def test_additional_feeds(self, get):
        self.login()
        settings = '/admin/sports/settings'
        form = dict(csrf_token=self.token())
        get.return_value.status_code = 200
        with tempfile.TemporaryDirectory() as directory:
            os.environ['SPORTS_MASTER_KEY_FILE'] = os.path.join(directory,'private.key')
            for name, response in [('fd', {'matches':[]}), ('odds', [])]:
                get.return_value.json.return_value = response
                secret = 'test-only-'+name
                page = self.client.post(settings,data=dict(form,provider=name,action='save',api_key=secret),
                                        follow_redirects=True)
                self.assertIn('New key saved', page.text)
                self.assertNotIn(secret, page.text)
                with self.room.db() as db:
                    stored = self.room.sql(db,'SELECT ciphertext FROM sports_credentials WHERE provider=?',(name,)).fetchone()
                    self.assertNotIn(secret, stored['ciphertext'])
            day = (datetime.now(timezone.utc)+timedelta(days=2)).date()
            kickoff = day.isoformat()+'T16:00:00Z'
            game = dict(id=53, utcDate=kickoff, status='TIMED',area=dict(name='England'),
                        competition=dict(id=2021,code='PL',name='Premier League'),
                        homeTeam=dict(id=15,name='Arsenal FC'),awayTeam=dict(id=16,name='Chelsea FC'),
                        score=dict(fullTime=dict(home=None,away=None)))
            other = dict(game,id=54,competition=dict(id=2014,code='PD',name='La Liga'),area=dict(name='Spain'))
            get.return_value.json.return_value = {'matches':[game,other,dict(game,id=55,utcDate=day.isoformat()+'T22:00:00Z')]}
            url = '/admin/sports/fixtures?day='+day.isoformat()
            page = self.client.post(url,data=form,follow_redirects=True)
            self.assertIn('Upcoming (2)',page.text)
            self.assertIn('La Liga',page.text)
            self.assertIn('Upcoming (1)',self.client.get(url+'&competition=epl').text)
            self.assertEqual(get.call_args.kwargs['headers'],{'X-Auth-Token':'test-only-fd'})
            market = dict(key='h2h',outcomes=[dict(name=n,price=v) for n,v in
                          [('Arsenal',2.1),('Draw',3.2),('Chelsea',3.4)]])
            event = dict(home_team='Arsenal',away_team='Chelsea',commence_time=kickoff,
                         bookmakers=[dict(key='demo',title='Demo',markets=[market])])
            get.return_value.json.return_value = [event]
            path = '/admin/sports/scores?day='+day.isoformat()
            with patch.dict(os.environ, API_FOOTBALL_KEY='suspended'):
                get.side_effect = [Mock(status_code=status,json=Mock(return_value=data)) for status,data in [
                    (400, {'message':'Invalid date range'}), (200, {'matches':[game]}),
                    (200, {'matches':[]}), (200, {'errors':{'access':'Account suspended'}})]]
                synced = self.client.post('/admin/sports/scores?day=2020-01-01',
                                          data=dict(form, day=day.isoformat()), follow_redirects=True)
                self.assertIn('Account suspended', synced.text)
                self.assertIn('Arsenal FC', synced.text)
                get.side_effect = None
            score = self.client.post(path,data=dict(form,fixture='fd:PL:53'),follow_redirects=True)
            self.assertIn('Market estimate',score.text)
            self.assertIn('soccer_epl/odds',get.call_args.args[0])
            self.assertEqual(get.call_args.kwargs['params']['apiKey'],'test-only-odds')
            with patch.dict(os.environ, API_FOOTBALL_KEY='suspended'):
                get.return_value.json.side_effect = [{'matches':[game]}, {'errors':{'access':'suspended'}}]
                page = self.client.post(url,data=form,follow_redirects=True)
                self.assertIn('Partial sync',page.text)
                self.assertIn('Arsenal FC',page.text)
                get.return_value.json.side_effect = None
            get.return_value.status_code = 403
            rejected = self.client.post(settings,data=dict(form,provider='fd',action='save',api_key='bad-key'),
                                        follow_redirects=True)
            self.assertIn('No settings were changed',rejected.text)
            self.client.post(settings,data=dict(form,provider='odds',action='remove',confirm='yes'))
            self.client.post(url,data=form)
            self.assertEqual(get.call_args.kwargs['headers']['X-Auth-Token'],'test-only-fd')
            self.assertIn('Upcoming (1)',self.client.get(url).text)

    @patch.dict(os.environ, API_FOOTBALL_KEY='fallback-test', FOOTBALL_LEAGUE_IDS='')
    @patch('sports_settings.requests.get')
    def test_private_sports_settings(self, get):
        path = '/admin/sports/settings'
        self.assertEqual(self.client.get(path).status_code,302)
        self.login()
        with tempfile.TemporaryDirectory() as directory:
            os.environ['SPORTS_MASTER_KEY_FILE'] = os.path.join(directory,'private.key')
            form = dict(csrf_token=self.token(),action='save',api_key='mock-credential-1234')
            with patch.object(self.room,'current_user',return_value={'role':'editor'}):
                self.assertEqual(self.client.get(path).status_code,403)
                self.assertEqual(self.client.post(path,data=form).status_code,403)
            self.assertEqual(self.client.post(path,data={'action':'save'}).status_code,400)
            get.assert_not_called()
            get.return_value.status_code=200
            get.return_value.json.return_value=dict(errors=[],response={'subscription':{'active':True}})
            page=self.client.post(path,data=form,follow_redirects=True)
            self.assertIn('New key saved',page.text)
            scores = self.client.get('/admin/sports/scores')
            self.assertIn('action="/admin/sports/settings"', scores.text)
            self.assertIn('type="password" name="api_key"', scores.text)
            self.assertNotIn(form['api_key'], scores.text)
            self.assertNotIn(form['api_key'],page.text)
            self.assertIn('no-store',page.headers['Cache-Control'])
            self.assertEqual(os.stat(os.environ['SPORTS_MASTER_KEY_FILE']).st_mode & 0o777,0o600)
            with self.room.db() as db:
                row=self.room.sql(db,'SELECT * FROM sports_credentials').fetchone()
                self.assertNotIn(form['api_key'],str(dict(row)))
            get.return_value.status_code=403
            rejected=self.client.post(path,data=dict(form,api_key='incorrect-key'),follow_redirects=True)
            self.assertIn('No settings were changed',rejected.text)
            self.assertNotIn('incorrect-key',rejected.text)
            get.return_value.status_code=200
            self.client.post(path,data=dict(form,action='test'))
            self.assertEqual(get.call_args.kwargs['headers']['x-apisports-key'],form['api_key'])
            get.return_value.json.return_value=dict(response=[],results=0,errors=[])
            result=self.app.test_cli_runner().invoke(args=['sports-fixtures'])
            self.assertEqual(result.exit_code,0,result.exception)
            self.assertEqual(get.call_args.kwargs['headers']['x-apisports-key'],form['api_key'])
            self.assertEqual(self.client.post(path,data=dict(form,action='remove')).status_code,400)
            os.unlink(os.environ['SPORTS_MASTER_KEY_FILE'])
            self.assertIn('cannot be read',self.client.get(path).text)
            self.client.post(path,data=dict(form,action='remove',confirm='yes'))
            self.assertIn('Server environment',self.client.get(path).text)

    @patch.dict(os.environ, API_FOOTBALL_KEY='mock-odds-key', FOOTBALL_LEAGUE_IDS='', FOOTBALL_DAILY_LIMIT='8')
    @patch('sports_fixtures.requests.get')
    def test_private_market_odds(self,get):
        day=(datetime.now(self.module.EAST_AFRICA_TIME).date()+timedelta(days=1)).isoformat()
        path='/admin/sports/odds?day='+day+'&fixture=91'
        self.assertEqual(self.client.get(path).status_code,302)
        self.login()
        form=dict(csrf_token=self.token(),fixture='91')
        with patch.object(self.room,'current_user',return_value={'role':'editor'}):
            self.assertEqual(self.client.post(path,data=form).status_code,403)
        self.assertIn('Sync fixtures first',self.client.get(path).text)
        item = dict(fixture=dict(id=91,date=day+'T18:00:00+03:00',
                    status=dict(short='NS',long='Not started',elapsed=None)),
                    league=dict(id=11,name='Ligi kuu Bara',country='Tanzania'),
                    teams=dict(home=dict(id=1,name='Test Home'),away=dict(id=2,name='Test Away')),
                    goals=dict(home=None,away=None))
        get.return_value.status_code=200
        get.return_value.json.return_value=dict(response=[item],results=1,errors=[])
        self.client.post('/admin/sports/fixtures?day='+day,data=form)
        self.assertEqual(self.client.post(path).status_code,400)
        self.assertIn('Sync odds',self.client.get(path).text)
        self.assertEqual(get.call_count,1)
        def market(name,value,odd):
            return dict(name=name,values=[dict(value=value,odd=odd)])
        bets=[market('Match Winner','Home','1.91'),market('Double Chance','Draw/Away','2.31'),
              market('Goals Over/Under','Over 2.5','1.72'),market('Both Teams Score','Yes','1.52'),
              market('Match Winner - First Half','Home','9.87')]
        def odds_page(page):
            record=dict(fixture=dict(id=91), update=day+'T12:00:00+00:00',
                        bookmakers=[dict(id=page,name='Book '+str(page),bets=bets)])
            return dict(response=[record],results=1,errors=[],paging={'current':page,'total':2})
        get.return_value.json.side_effect=[odds_page(1),odds_page(2)]
        page=self.client.post(path,data=form,follow_redirects=True)
        self.assertEqual(get.call_args.args[0],'https://v3.football.api-sports.io/odds')
        self.assertEqual(get.call_args.kwargs['params'],{'fixture':'91','page':2})
        for value in ('1.91','2.31','1.72','1.52','Book 1','Book 2','2.5 goals','15:00'):
            self.assertIn(value,page.text)
        self.assertNotIn('9.87',page.text)
        self.assertNotIn('mock-odds-key',page.text)
        get.return_value.json.side_effect=[odds_page(1),{'errors':{'plan':'denied'}}]
        failed=self.client.post(path,data=form)
        self.assertIn('Provider declined',failed.text)
        self.assertIn('Book 2',failed.text)
        with self.room.db() as db:
            self.room.sql(db,"UPDATE football_fixtures SET code='FT'")
        self.assertEqual(self.client.post(path,data=form).status_code,400)
        self.assertIn('Book 1',self.client.get(path).text)
        self.assertEqual(get.call_count,5)

    @patch.dict(os.environ, API_FOOTBALL_KEY='', FOOTBALL_LEAGUE_IDS='', FOOTBALL_DAILY_LIMIT='4')
    @patch('sports_fixtures.requests.get')
    def test_admin_fixtures(self, get):
        url = '/admin/sports/fixtures?day=2026-12-30'
        self.assertEqual(self.client.get(url).status_code, 302)
        self.login()
        with patch.object(self.room, 'current_user', return_value={'role':'editor'}):
            self.assertEqual(self.client.get(url).status_code, 403)
        self.assertIn('not connected',self.client.get(url).text)
        self.assertEqual(self.client.post(url).status_code,400)
        form = dict(csrf_token=self.token())
        self.client.post(url,data=form)
        get.assert_not_called()
        with self.client.session_transaction() as session:
            last = session['admin_last_seen']
        self.client.get(url,headers={'X-Fixture-Poll':'1'})
        with self.client.session_transaction() as session:
            self.assertEqual(session['admin_last_seen'],last)
        os.environ['API_FOOTBALL_KEY']='private-test-key'
        item = dict(fixture=dict(id=91,date='2026-12-29T21:30:00+00:00',
                    status=dict(short='NS',long='Not started',elapsed=None)),
                    league=dict(id=11,name='Ligi kuu Bara',country='Tanzania'),
                    teams=dict(home=dict(id=1,name='Test Home'),away=dict(id=2,name='Test Away')),
                    goals=dict(home=None,away=None))
        ignored = dict(item,league=dict(id=12,name='Other',country='England'))
        get.return_value.status_code=200
        get.return_value.json.return_value=dict(response=[item,ignored],results=2,errors=[])
        page = self.client.post(url,data=form,follow_redirects=True)
        self.assertIn('Upcoming (1)', page.text)
        self.assertIn('England · Premier League (EPL)', page.text)
        self.assertNotIn('Test Home', self.client.get(url+'&competition=epl').text)
        self.assertIn('00:30',page.text)
        self.assertNotIn('private-test-key',page.text)
        self.assertIn('Test Home', self.client.get('/admin/sports/teams').text)
        self.assertIn('Ligi kuu Bara',self.client.get('/admin/sports/competitions').text)
        self.assertEqual(get.call_count,1)
        item['fixture']['status']=dict(short='2H',long='Second Half',elapsed=67)
        item['goals']=dict(home=2,away=1)
        result=self.app.test_cli_runner().invoke(args=['sports-fixtures','--day','2026-12-30'])
        self.assertEqual(result.exit_code,0,result.exception)
        self.assertIn('2 – 1',self.client.get(url+'&status=Live').text)
        self.assertNotIn('Test Home',self.client.get(url+'&status=Upcoming').text)
        item['fixture']['status']=dict(short='FT',long='Full time',elapsed=90)
        self.client.post(url,data=form)
        get.return_value.json.return_value={'errors':{'plan':'denied'}}
        self.assertIn('Provider declined',self.client.post(url,data=form).text)
        self.assertIn('daily request limit',self.client.post(url,data=form).text)
        self.assertEqual(get.call_count,4)
        self.assertIn('Finished (1)', self.client.get(url).text)
        with self.room.db() as db:
            self.assertEqual(self.room.sql(db,'SELECT COUNT(*) AS n FROM sports_entities').fetchone()['n'],3)
            self.assertEqual(self.room.sql(db,'SELECT COUNT(*) AS n FROM football_fixtures').fetchone()['n'],1)
        self.assertNotIn('/admin/sports/fixtures', self.client.get('/').text)

    @patch.dict(os.environ, API_FOOTBALL_KEY='test-only', FOOTBALL_LEAGUE_IDS='11')
    @patch('sports_fixtures.requests.get')
    def test_epl_sync_with_local_league_filter(self, get):
        self.login()
        url = '/admin/sports/fixtures?day=2026-12-30&competition=epl'
        item = dict(fixture=dict(id=92,date='2026-12-30T15:00:00+00:00',
                    status=dict(short='NS',long='Not started',elapsed=None)),
                    league=dict(id=39,name='Premier League',country='England'),
                    teams=dict(home=dict(id=3,name='English Home'),away=dict(id=4,name='English Away')),
                    goals=dict(home=None,away=None))
        get.return_value.status_code = 200
        get.return_value.json.return_value = dict(response=[item],results=1,errors=[])
        page = self.client.post(url,data=dict(csrf_token=self.token()),follow_redirects=True)
        self.assertIn('English Home', page.text)
        self.assertIn('value="epl" selected', page.text)
        self.assertEqual(page.text.count('England · Premier League (EPL)'), 1)
        self.assertEqual(get.call_count, 1)
        item['fixture']['date'] = '2027-01-02T15:00:00+00:00'
        item['fixture']['id'] = 93
        get.return_value.json.side_effect = [dict(response=[],results=0,errors=[]),
                                              dict(response=[item],results=1,errors=[])]
        page = self.client.post('/admin/sports/fixtures?day=2026-12-31&status=Live',
            data=dict(day='2027-01-02',competition='epl',csrf_token=self.token()),follow_redirects=True)
        self.assertIn('English Home', page.text)
        self.assertEqual(get.call_args.kwargs['params'], dict(date='2027-01-02',
            timezone='Africa/Dar_es_Salaam',league='39',season=2026))
        get.return_value.json.side_effect = [dict(response=[],results=0,errors=[])] * 2
        empty = self.client.post(url,data=dict(csrf_token=self.token()),follow_redirects=True)
        self.assertIn('0 EPL matches for 2026-12-30', empty.text)

    @patch.dict(os.environ, API_FOOTBALL_KEY='test-only', FOOTBALL_DAILY_LIMIT='15', FOOTBALL_LEAGUE_IDS='')
    @patch('sports_fixtures.requests.get')
    def test_match_statistics(self, get):
        board = '/admin/sports/fixtures'
        stats = board + '/91/statistics'
        self.assertEqual(self.client.get(stats).status_code,302)
        self.login()
        with patch.object(self.room,'current_user',return_value={'role':'editor'}):
            self.assertEqual(self.client.get(stats).status_code,403)
        self.assertEqual(self.client.get(stats).status_code,404)
        form = dict(csrf_token=self.token())
        today = datetime.now(self.module.EAST_AFRICA_TIME).date().isoformat()
        item = dict(fixture=dict(id=91,date=today+'T12:00:00+03:00',
                    status=dict(short='NS',long='Not started',elapsed=None)),
                    league=dict(id=11,name='Ligi kuu Bara',country='Tanzania'),
                    teams=dict(home=dict(id=1,name='Test Home'),away=dict(id=2,name='Test Away')),
                    goals=dict(home=None,away=None))
        fixture_data = dict(response=[item],results=1,errors=[])
        stats_data = dict(response=[
            dict(team=dict(id=2),statistics=[dict(type='Ball Possession',value='40%'),
                                           dict(type='Red Cards',value=None)]),
            dict(team=dict(id=1),statistics=[dict(type='Red Cards',value=0),
                                           dict(type='expected_goals',value='1.23'),
                                           dict(type='Ball Possession',value='60%')])],results=2,errors=[])
        get.return_value.status_code=200
        get.return_value.json.return_value=fixture_data
        self.assertIn(stats,self.client.post(board,data=form,follow_redirects=True).text)
        self.assertEqual(self.client.post(stats,data={'action':'sync'}).status_code,400)
        self.assertEqual(self.client.post(stats,data=dict(form,action='sync')).status_code,400)
        self.assertIn('Stop following',self.client.post(stats,data=dict(form,action='follow'),follow_redirects=True).text)
        self.assertEqual(get.call_count,1)
        item['fixture']['status']=dict(short='2H',long='Second half',elapsed=72)
        self.client.post(board,data=form)
        get.return_value.json.return_value=stats_data
        page=self.client.post(stats,data=dict(form,action='sync'),follow_redirects=True)
        self.assertTrue(get.call_args.args[0].endswith('/fixtures/statistics'))
        self.assertEqual(get.call_args.kwargs['params'],{'fixture':'91'})
        table=BeautifulSoup(page.text,'html.parser').select('tbody tr')
        pairs={row.th.get_text(strip=True):[v.text for v in row.select('td')] for row in table}
        self.assertEqual(pairs['Possession'],['60%','40%'])
        self.assertEqual(pairs['Red cards'],['0','—'])
        self.assertEqual(pairs['Expected goals (xG)'],['1.23','—'])
        get.return_value.json.return_value=dict(response=[],results=0,errors=[])
        page=self.client.post(stats,data=dict(form,action='sync'))
        self.assertIn('unavailable',page.text)
        self.assertIn('1.23',page.text)
        item['fixture']['status']=dict(short='FT',long='Full time',elapsed=90)
        get.return_value.json.side_effect=[fixture_data,stats_data,dict(response=[],results=0),dict(response=[],results=0)]
        with patch('sports_fixtures.time.sleep',side_effect=KeyboardInterrupt):
            result=self.app.test_cli_runner().invoke(args=['sports-fixtures','--watch'])
        self.assertIn('1 fixtures',result.output)
        page=self.client.get(stats)
        self.assertIn('(FT)',page.text)
        self.assertNotIn('Stop following',page.text)
        self.assertNotIn('test-only',page.text)

    @patch.dict(os.environ, API_FOOTBALL_KEY='test-only', FOOTBALL_DAILY_LIMIT='18', FOOTBALL_LEAGUE_IDS='')
    @patch('sports_fixtures.requests.get')
    def test_daily_automation(self, get):
        import json
        path = '/admin/sports/daily'
        self.assertEqual(self.client.get('/admin/sports/scores').status_code,302)
        self.assertEqual(self.client.get(path).status_code,302)
        self.login()
        form = dict(csrf_token=self.token(),action='save',market='score',run_at='07:00',
                    pick_limit='2',history_limit='5',enabled='on')
        with patch.object(self.room,'current_user',return_value={'role':'editor'}):
            self.assertEqual(self.client.get(path).status_code,403)
            self.assertEqual(self.client.post(path,data=form).status_code,403)
            self.assertEqual(self.client.get('/admin/sports/scores').status_code,403)
        self.assertEqual(self.client.post(path,data={}).status_code,400)
        self.assertEqual(self.client.post(path,data=dict(form,market='invalid')).status_code,400)
        self.assertIn('Daily images',self.client.post(path,data=form,follow_redirects=True).text)
        zone = self.module.EAST_AFRICA_TIME
        now = datetime.now(zone).replace(hour=6,minute=40,second=0,microsecond=0)
        day = now.date().isoformat()

        class Clock(datetime):
            @classmethod
            def now(cls,tz=None):
                return now.astimezone(tz)

        def reply(url,params,**kw):
            target=params['date']
            current=target==day
            games=[]
            for i in range(3 if current else 2):
                hour=[18,19,5][i]
                stage='NS' if current else 'FT'
                games.append(dict(fixture=dict(id=int(target.replace('-',''))*10+i,
                    date=f'{target}T{hour:02}:00:00+03:00',status=dict(short=stage,long=stage)),
                    league=dict(id=15,country='Tanzania',name='Ligi kuu Bara'),
                    teams=dict(home=dict(id=1,name='Home A'),away=dict(id=2,name='Away B')),
                    goals=dict(home=None if current else 2,away=None if current else 1)))
            response=Mock(status_code=200)
            response.json.return_value=dict(response=games,results=len(games),errors=[])
            return response

        get.side_effect=reply
        runner=self.app.test_cli_runner()
        with patch('sports_daily.datetime',Clock):
            scores = '/admin/sports/scores'
            self.assertIn('Load predictions',self.client.get(scores).text)
            self.assertEqual(get.call_count,0)
            self.assertEqual(self.client.post(scores).status_code,400)
            result=runner.invoke(args=['sports-fixtures','--day',day])
            self.assertEqual(result.exit_code,0,result.exception)
            loaded = self.client.get(scores).text
            self.assertIn('Home A', loaded)
            self.assertIn('Load predictions', loaded)
            self.assertIn('/admin/sports/fixtures?day='+day, loaded)
            self.assertIn('Estimate', self.client.get(scores).text)
            key = int(day.replace('-','')) * 10
            odds = dict(fixture=dict(id=key),bookmakers=[dict(id=1,name='Book',bets=[
                dict(name='Match Winner',values=[dict(value=k,odd=v) for k,v in
                     zip(('Home','Draw','Away'),('1.9','3.4','4.1'))])])])
            with patch('sports_fixtures.requests.get') as prices, patch('sports_fixtures.datetime',Clock), patch('football_odds.datetime',Clock):
                prices.return_value.status_code=200
                prices.return_value.json.return_value=dict(response=[odds],results=1)
                response=self.client.post(scores,data=dict(csrf_token=self.token(),fixture=key,action='estimate-batch'))
                self.assertEqual(response.status_code,204)
                now += timedelta(seconds=1)
                page=self.client.get(scores)
                self.assertIn('Market estimate',page.text)
                self.assertIn('Most likely result',page.text)
                self.assertIn('Double chance',page.text)
                self.assertTrue(self.client.get(scores+'?format=png').data.startswith(b'\x89PNG\r\n\x1a\n'))
            get.reset_mock()
            page = self.client.post(scores,data=dict(csrf_token=self.token()),follow_redirects=True)
            self.assertIn('2–0',page.text)
            self.assertEqual(get.call_count,6)
            result=runner.invoke(args=['sports-daily'])
            self.assertEqual(result.exit_code,0,result.exception)
            self.assertIn('Waiting for schedule',result.output)
            self.assertEqual(get.call_count,6)
            now=now.replace(hour=7,minute=1)
            result=runner.invoke(args=['sports-daily'])
            self.assertEqual(result.exit_code,0,result.exception)
            self.assertIn('2 picks',result.output)
            page = self.client.get('/admin/sports/scores').text
            self.assertIn('Score Prediction',page)
            self.assertIn('2–0',page)
            self.assertNotIn('Market Odds',page)
            self.assertIn('Download image',page)
            self.assertIn('Already saved',runner.invoke(args=['sports-daily']).output)
            self.assertEqual(get.call_count,6)
            self.assertEqual(self.client.post(path,data=dict(form,action='generate')).status_code,303)
            self.assertIn('Download original image',self.client.get(path).text)
        with self.room.db() as db:
            records=self.room.sql(db,'SELECT * FROM prediction_slips').fetchall()
            self.assertEqual(len(records),1)
            picks=json.loads(records[0]['picks'])
            self.assertEqual(len(picks),2)
            self.assertTrue(all(p['code']=='score' and p['kickoff']>records[0]['created'] for p in picks))
            key=records[0]['id']
            self.room.sql(db,"UPDATE football_fixtures SET code='FT',home_goals=1,away_goals=1 WHERE day=?",(day,))
        original=f'{path}/{key}/original.png'
        png=self.client.get(original)
        self.assertTrue(png.data.startswith(b'\x89PNG\r\n\x1a\n'))
        self.assertIn('no-store',png.headers['Cache-Control'])
        self.assertEqual(self.app.test_client().get(original).status_code,302)
        with patch.object(self.room,'current_user',return_value={'role':'editor'}):
            self.assertEqual(self.client.get(original).status_code,403)
        results=self.client.get('/admin/sports/predictions/slips/'+key+'?format=png')
        self.assertNotEqual(results.data,png.data)
        self.assertEqual(self.client.get(original).data,png.data)

    @patch.dict(os.environ, API_FOOTBALL_KEY='test-only',FOOTBALL_DAILY_LIMIT='1')
    @patch('sports_fixtures.requests.get')
    def test_daily_no_data(self,get):
        self.login()
        path='/admin/sports/daily'
        self.client.post(path,data=dict(csrf_token=self.token(),action='save',market='score',
                         run_at='00:00',pick_limit=1,history_limit=3,enabled='on'))
        get.return_value.status_code=200
        get.return_value.json.return_value={'response':[],'results':0,'errors':[]}
        result=self.app.test_cli_runner().invoke(args=['sports-daily'])
        self.assertEqual(result.exit_code,0,result.exception)
        self.assertEqual(get.call_count,1)
        page=self.client.get(path)
        self.assertIn('No upcoming fixtures',page.text)
        self.assertIn('daily request limit',page.text)
        self.assertNotIn('Download original image',page.text)

    def test_prediction_slips(self):
        import json
        path='/admin/sports/predictions'
        self.assertEqual(self.client.get(path).status_code,302)
        self.login()
        with patch.object(self.room,'current_user',return_value={'role':'editor'}):
            self.assertEqual(self.client.get(path).status_code,403)
        now=datetime.now(timezone.utc)
        stamp=(now-timedelta(hours=1)).isoformat()
        kickoff=(now+timedelta(days=1)).isoformat()
        day=(now.astimezone(self.module.EAST_AFRICA_TIME)+timedelta(days=1)).date().isoformat()
        path+='?day='+day
        with self.room.db() as db:
            for key in ['a','b','c']:
                self.room.sql(db,"""INSERT INTO sports_entities (id,kind,name,region,sport,name_key,
                              region_key,sport_key,aliases,archived) VALUES (?,?,?,'Test','Football',?,
                              'test','football','[]',0)""",(key,'teams' if key!='c' else 'competitions',key,key))
            self.room.sql(db,'INSERT INTO football_sync VALUES (?,?)',(day,stamp))
            self.room.sql(db,"""INSERT INTO football_fixtures VALUES ('next',?,?,'c','a','b','NS',
                               'Not started',NULL,NULL,NULL,?)""",(day,kickoff,stamp))
        self.assertIn('Insufficient history',self.client.get(path).text)
        with self.room.db() as db:
            for i in range(12):
                dt=now-timedelta(days=i+1)
                d=dt.astimezone(self.module.EAST_AFRICA_TIME).date().isoformat()
                self.room.sql(db,'INSERT INTO football_sync VALUES (?,?)',(d,stamp))
                self.room.sql(db,"""INSERT INTO football_fixtures VALUES (?,?,?,'c','a','b','FT',
                                   'Full time',90,2,1,?)""",(str(i),d,dt.isoformat(),stamp))
            odds=[dict(name='Book',markets={'1x2':{'':{'Home':'1.90','Draw':'3.5','Away':'4.0'}}})]
            self.room.sql(db,"INSERT INTO football_odds VALUES ('next','a','b',?,?,?)",
                          (kickoff,stamp,json.dumps(odds)))
        page=self.client.get(path)
        self.assertIn('1.90',page.text)
        token=BeautifulSoup(page.text,'html.parser').select_one('input[name=pick-next]')['value']
        form={'pick-next':token,'csrf_token':self.token()}
        self.assertEqual(self.client.post(path,data={'pick-next':token}).status_code,400)
        self.assertEqual(self.client.post(path,data={**form,'pick-next':'forged'}).status_code,409)
        self.assertEqual(self.client.post(path,data={**form,'pick-other':token}).status_code,400)
        saved=self.client.post(path,data=form)
        self.assertEqual(saved.status_code,303)
        self.assertIn('Pending',self.client.get(saved.location).text)
        self.assertIn('Download image',self.client.get(path).text)
        with self.room.db() as db:
            self.room.sql(db,"DELETE FROM football_odds")
            self.room.sql(db,"UPDATE football_fixtures SET code='FT',home_goals=2,away_goals=1 WHERE id='next'")
        self.assertEqual(self.client.post(path,data=form).status_code,409)
        summary=self.client.get(saved.location)
        self.assertIn('Hit',summary.text)
        self.assertIn('1.90',summary.text)
        png=saved.location+'?format=png'
        self.assertTrue(self.client.get(png).data.startswith(b'\x89PNG\r\n\x1a\n'))
        self.assertEqual(self.app.test_client().get(png).status_code,302)
        with patch.object(self.room,'current_user',return_value={'role':'editor'}):
            self.assertEqual(self.client.get(png).status_code,403)

    def test_sports_directory(self):
        root = '/admin/sports'
        team = root + '/directory/teams/new'
        league = root + '/directory/competitions/new'
        for path in (team, league, root+'/teams', root+'/competitions'):
            self.assertEqual(self.client.get(path).status_code, 302)
        self.login()
        with patch.object(self.room, 'current_user', return_value={'role':'editor'}):
            self.assertEqual(self.client.get(team).status_code, 403)
            self.assertEqual(self.client.post(league, data={'csrf_token': self.token()}).status_code, 403)
        self.assertEqual(self.client.post(team).status_code, 400)
        self.assertIn('Team name', self.client.get(team).text)
        self.assertIn('Competition name', self.client.get(league).text)
        form = dict(csrf_token=self.token(), name='Test League', region='Tanzania', sport='Football')
        for name in ('Test League', 'Test Cup'):
            self.assertEqual(self.client.post(league, data=dict(form, name=name)).status_code, 302)
        with self.room.db() as db:
            ids = [r['id'] for r in self.room.sql(db, "SELECT id FROM sports_entities WHERE kind='competitions'")]
        team_data = dict(form, name='Young Africans SC', aliases='Yanga\nYANGA\nYanga SC', links=ids)
        self.assertIn('same sport', self.client.post(team, data=dict(team_data, sport='Rugby')).text)
        result = self.client.post(team, data=team_data, follow_redirects=True)
        self.assertIn('Yanga, Yanga SC', result.text)
        self.assertIn('Test Cup', result.text)
        self.assertIn('Young Africans SC', self.client.get(root+'/competitions').text)
        self.assertIn('Young Africans SC', self.client.get(root+'/teams?q=YANGA').text)
        self.assertIn('already exists', self.client.post(team, data=dict(team_data,name='young  africans sc')).text)
        self.assertEqual(self.client.post(team,data=dict(team_data,name='Second FC',region='Kenya')).status_code,302)
        story = self.seed()
        with self.room.db() as db:
            self.room.sql(db, "UPDATE newsroom_articles SET topic='Sports',title='Yanga play in Test Cup.',status='published'")
            key = self.room.sql(db, "SELECT id FROM sports_entities WHERE name='Young Africans SC'").fetchone()['id']
        path = root+'/analysis/'+story['id']
        facts = dict(teams=['Yanga'],competitions=['Test Cup'],players=[],coaches=[],event='Match preview',sentence=1)
        review = dict(csrf_token=self.token(),version=story['version'],action='Analyze')
        with patch('sports_analysis.ollama_result',return_value=facts):
            draft = self.client.post(path,data=review,follow_redirects=True)
        revision = BeautifulSoup(draft.text,'html.parser').select_one('[name=revision]')['value']
        link = root+'/directory/resolve/'+story['id']
        choice = dict(csrf_token=self.token(),revision=revision,kind='teams',mention='Yanga',entity_id=key)
        self.assertEqual(self.client.post(link,data=choice).status_code,409)
        report = self.client.post(path,data=dict(review,action='Approved',revision=revision),follow_redirects=True)
        self.assertIn('Ambiguous', report.text)
        self.assertIn('Suggested', report.text)
        self.assertEqual(self.client.post(link,data=dict(choice,entity_id=ids[0])).status_code,400)
        self.assertIn('Confirmed',self.client.post(link,data=choice,follow_redirects=True).text)
        edit = root+'/directory/teams/'+key+'/edit'
        self.assertIn('Young Africans SC',self.client.get(edit).text)
        self.assertIn('Yanga play in Test Cup.', self.client.get(edit).text)
        self.client.post(edit,data=dict(team_data,version=1,archived='on'))
        self.assertEqual(self.client.post(edit,data=dict(team_data,version=1)).status_code,409)
        self.assertIn('Archived',self.client.get(root+'/analysis').text)
        self.assertIn('Young Africans SC',self.client.get(root+'/teams?archived=1').text)
        self.assertNotIn('Young Africans SC',self.client.get(root+'/teams').text)
        self.assertNotIn('/admin/sports',self.client.get('/').text)

    def test_private_sports_analysis(self):
        from requests import ConnectionError
        path = '/admin/sports/analysis'
        self.assertEqual(self.client.get(path).status_code, 302)
        self.login()
        with patch.object(self.room, 'current_user', return_value={'role':'editor'}):
            self.assertEqual(self.client.get(path).status_code, 403)
        story = self.seed()
        url = path + '/' + story['id']
        form = dict(version=story['version'], action='Analyze', csrf_token=self.token())
        self.assertEqual(self.client.post(url, data=form).status_code, 409)
        title = 'Simba SC face Azam FC tomorrow.'
        with self.room.db() as db:
            self.room.sql(db, "UPDATE newsroom_articles SET topic='Sports',title=?,status='published'", (title,))
        self.assertEqual(self.client.post(url, data={}).status_code, 400)
        with patch('sports_analysis.ollama_result', side_effect=ConnectionError):
            self.assertIn('Check the local service', self.client.post(url, data=form, follow_redirects=True).text)
        facts = dict(event='Match preview', teams=['Simba SC','Azam FC'], players=[],
                     competitions=[], coaches=[], sentence=1)
        with patch('sports_analysis.ollama_result', return_value=dict(facts, players=['Invented'])):
            self.assertIn('No facts were saved', self.client.post(url, data=form, follow_redirects=True).text)
        with patch('sports_analysis.ollama_result', return_value=facts.copy()):
            page = self.client.post(url, data=form, follow_redirects=True)
        soup = BeautifulSoup(page.text, 'html.parser')
        self.assertEqual(soup.blockquote.get_text(), title)
        form.update(action='Approved', revision=soup.select_one('[name=revision]')['value'])
        self.assertEqual(self.client.post(url, data=form).status_code, 302)
        self.assertEqual(self.client.post(url, data=form).status_code, 409)
        with patch('sports_analysis.ollama_result', return_value=facts.copy()) as model:
            runner = self.app.test_cli_runner()
            result = runner.invoke(args=['sports-analyze'])
            self.assertEqual(result.exit_code, 0, result.exception)
            model.assert_not_called()
            with self.room.db() as db:
                self.room.sql(db, 'UPDATE newsroom_articles SET version=version+1')
            self.assertNotIn('Match preview', self.client.get(path).text)
            result = runner.invoke(args=['sports-analyze', '--limit', '1'])
            self.assertEqual(result.exit_code, 0, result.exception)
            model.assert_called_once()
            self.assertIn('Needs review', result.output)
        self.assertNotIn('Match preview', self.client.get('/').text)

    def test_sports_admin(self):
        overview, inbox = '/admin/sports', '/admin/sports/news'
        for path in (overview, inbox):
            self.assertEqual(self.client.get(path).status_code, 302)
        self.login()
        with patch.object(self.room, 'current_user', return_value={'role': 'editor'}):
            for path in (overview, inbox):
                self.assertEqual(self.client.get(path).status_code, 403)
        self.assertIn('No sports stories', self.client.get(overview).text)
        now = datetime.now(self.module.EAST_AFRICA_TIME)
        midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
        with self.room.db() as db:
            for i in range(23):
                created = (midnight - timedelta(seconds=int(i > 0))).astimezone(timezone.utc).isoformat()
                self.room.sql(db, """INSERT INTO newsroom_articles
                    (id,title,summary,country,source,link,created_at,updated_at,published,topic)
                    VALUES (?,?,?,?,?,?,?,?,?,?)""", (str(i), f'Story {i}', 'Derby', 'tanzania',
                    'Sports Desk', f'https://example.org/{i}', created, created, created, 'Sports' if i < 22 else 'Business'))
            self.room.taxonomy.replace(db, '0', ['sports/football','sports/rugby'])
            self.room.taxonomy.replace(db, '1', ['sports/basketball'])
        page = BeautifulSoup(self.client.get(overview).text, 'html.parser')
        self.assertEqual([x.get_text(strip=True) for x in page.select('dd')], ['22','1','1','1'])
        self.assertEqual(len(page.select('.sports-bars a')), 7)
        params = dict(country='tanzania', source='Sports Desk', day=now.date().isoformat(),
                      sport='football', q='derby')
        result = self.client.get(inbox, query_string=params)
        self.assertIn('1 story', result.text)
        self.assertIn('Football, Rugby', result.text)
        self.assertIn('20 stories', self.client.get(inbox + '?sport=_untagged').text)
        self.assertIn('Basketball', self.client.get(inbox + '?sport=_other').text)
        self.assertIn('Page 2 of 2', self.client.get(inbox + '?page=2').text)
        self.assertIn('No matching', self.client.get(inbox + '?country=kenya').text)
        self.assertEqual(self.client.get(inbox + '?day=bad').status_code, 400)
        self.assertNotIn('/admin/sports', self.client.get('/').text)

    def test_mwanaspoti_wrapped_card_reaches_sports(self):
        html = """<a href='/ms/soka/kinda-amteka-manqoba-5611046'
            aria-label='Kinda amteka akili Manqoba'>
            <article><h3><span>PRIME</span>Kinda amteka akili Manqoba</h3>
            <p>Habari kutoka uwanjani.</p><aside>10 hours ago</aside></article></a>"""
        with patch.object(self.module, 'fetch_html', return_value=html):
            articles = self.module.extract_html_articles('https://www.mwanaspoti.co.tz/',
                                                        'Mwanaspoti', 'tanzania', 'Uncategorized')
        self.assertEqual(len(articles), 1)
        self.assertEqual(articles[0]['title'], 'Kinda amteka akili Manqoba')
        self.assertEqual(articles[0]['summary'], 'Habari kutoka uwanjani.')
        self.room.ingest(self.source, articles)
        page = self.client.get('/news/tanzania/sports')
        self.assertIn('Kinda amteka akili Manqoba', page.text)
        self.assertIn(articles[0]['link'], page.text)

    def test_html_summary_excludes_css_and_neighboring_stories(self):
        html = """<section><style>.elementor-15437 {display:flex}</style>
        <article><h2><a href='/one'>First important local news story</a></h2>
        <div class='elementor-post__excerpt'><style>.bad{color:red}</style>
        <p>Correct first summary.</p><script>alert('bad')</script></div></article>
        <article><h2><a href='/two'>Second important local news story</a></h2>
        <p>Different second summary.</p></article></section>"""
        with patch.object(self.module, 'fetch_html', return_value=html):
            articles = self.module.extract_html_articles('https://example.com', 'Test', 'tanzania', 'Uncategorized')
        self.assertEqual(articles[0]['summary'], 'Correct first summary.')
        self.assertEqual(articles[1]['summary'], 'Different second summary.')
        self.room.ingest(self.source, articles)
        response = self.client.get('/api/v1/articles?country=tanzania').json
        self.assertEqual({a['summary'] for a in response['data']},
                         {'Correct first summary.', 'Different second summary.'})

    def test_html_without_excerpt_uses_neutral_fallback(self):
        html = """<div><style>.bad{display:flex}</style><h2>
        <a href='/one'>An important local news headline</a></h2></div>"""
        with patch.object(self.module, 'fetch_html', return_value=html):
            articles = self.module.extract_html_articles('https://example.com', 'Test', 'tanzania', 'Uncategorized')
        self.assertEqual(articles[0]['summary'], 'Read the full report from the original source.')

    def test_ingest_removes_non_content_elements(self):
        self.article['summary'] = '<style>.bad{display:flex}</style><p>Real summary</p><script>bad()</script><template>hidden</template>'
        self.assertEqual(self.seed()['summary'], 'Real summary')

    def test_public_uncategorized_then_category_and_replay(self):
        story = self.seed()
        self.assertEqual(self.room.public_articles('tanzania', 'Uncategorized')[0]['topic'], 'Uncategorized')
        self.assertFalse(self.room.public_articles('tanzania', 'Business'))
        self.login()
        response = self.client.post('/admin/news/' + story['id'], data={
            'csrf_token': self.token(), 'version': 1, 'action': 'categorize', 'topic': 'Business'})
        self.assertEqual(response.status_code, 302)
        self.assertFalse(self.room.public_articles('tanzania', 'Uncategorized'))
        self.assertEqual(self.room.public_articles('tanzania', 'Business')[0]['title'], self.article['title'])
        self.assertEqual(self.room.ingest(self.source, [self.article]), 0)
        self.assertEqual(self.room.public_articles('tanzania', 'Business')[0]['version'], 2)
        response = self.client.post('/admin/news/' + story['id'], data={
            'csrf_token': self.token(), 'version': 1, 'action': 'categorize', 'topic': 'Sports'})
        self.assertEqual(response.status_code, 409)
        self.assertIn('admin', self.client.get('/admin/news/' + story['id']).text)
        self.assertEqual(self.client.get('/api/v1/articles?country=tanzania&topic=Business').json['data'][0]['topic'], 'Business')

    def test_archive_categories_and_search_beyond_200_stories(self):
        story = self.seed()
        with self.room.db() as db:
            self.room.sql(db, """UPDATE newsroom_articles SET status = 'published',
                topic = 'Business', created_at = ? WHERE id = ?""",
                ('2020-01-01T00:00:00+00:00', story['id']))
        self.room.ingest(self.source, [
            {'title': 'Recent report ' + str(i), 'link': 'https://example.com/recent/' + str(i)}
            for i in range(205)])
        self.assertEqual(len(self.room.public_articles('tanzania', 'Top Stories')), 206)
        self.assertEqual(self.room.public_articles('tanzania', 'Business')[0]['id'], story['id'])
        self.assertIn(self.article['title'], self.client.get('/news/tanzania/business').text)
        self.assertIn(self.article['title'], self.client.get('/search?q=business').text)
        result = self.client.get('/api/v1/search?q=business').json
        self.assertEqual(result['pagination']['total'], 1)
        self.assertEqual(result['data'][0]['title'], self.article['title'])
        self.assertEqual(self.client.get('/api/v1/articles?page=11').json['pagination']['total'], 206)

    def test_empty_public_requests_do_not_collect_news(self):
        with patch.object(self.module, 'collect_news_source') as collect:
            for path in ('/', '/news/tanzania/business', '/search?q=business',
                         '/api/v1/articles', '/api/v1/search?q=business'):
                self.assertEqual(self.client.get(path).status_code, 200, path)
            collect.assert_not_called()
        self.assertIn('Awaiting news', self.client.get('/').text)

    def test_edition_timestamp_comes_from_stored_news(self):
        story = self.seed()
        with self.room.db() as db:
            self.room.sql(db, 'UPDATE newsroom_articles SET updated_at = ? WHERE id = ?',
                          ('2020-01-02T03:04:00+00:00', story['id']))
        for _ in range(2):
            self.assertIn('Updated 02 Jan 2020 · 06:04', self.client.get('/').text)

    def test_admin_feedback_receives_searches_and_paginates_app_submissions(self):
        self.assertEqual(self.client.get('/admin/feedback').status_code, 302)
        with self.app.app_context():
            db = self.module.get_db()
            self.module.execute_sql(db, 'DELETE FROM reader_feedback')
            db.commit()
        self.login()
        self.assertIn('No feedback yet', self.client.get('/admin/feedback').text)
        for index in range(21):
            response = self.client.post('/api/v1/feedback', json={
                'name': f'Reader {index}', 'country': 'Tanzania',
                'comment': '<script>alert(1)</script>' if index == 20 else 'Useful news'})
            self.assertEqual(response.status_code, 201)
        first = self.client.get('/admin/feedback')
        self.assertEqual(first.status_code, 200)
        self.assertIn('21 submissions', first.text)
        self.assertIn('Source: App', first.text)
        self.assertIn('Page 1 of 2', first.text)
        self.assertIn('&lt;script&gt;alert(1)&lt;/script&gt;', first.text)
        self.assertNotIn('<script>alert(1)</script>', first.text)
        self.assertIn('Reader 0', self.client.get('/admin/feedback?page=2').text)
        for query in ['Reader 20', 'alert(1)', 'Tanzania']:
            result = self.client.get('/admin/feedback', query_string={'q': query})
            self.assertIn('Reader 20', result.text)
        self.assertIn('No matching feedback', self.client.get('/admin/feedback?q=missing').text)
        self.assertEqual(self.client.get('/admin/feedback?page=invalid').status_code, 200)
        self.assertIn('Page 2 of 2', self.client.get('/admin/feedback?page=99999').text)

    def test_public_feedback_validates_and_reaches_admin(self):
        page = self.client.get('/feedback')
        self.assertEqual(page.status_code, 200)
        self.assertIn('Share your feedback', page.text)
        self.assertIn('href="/feedback"', self.client.get('/').text)
        invalid = self.client.post('/feedback', data={'name': 'Asha', 'country': '', 'comment': 'Hello'})
        self.assertEqual(invalid.status_code, 400)
        self.assertIn('value="Asha"', invalid.text)
        self.assertIn('aria-invalid="true"', invalid.text)
        response = self.client.post('/feedback', data={'name': 'Web Reader', 'country': 'Kenya', 'email': 'web@example.com', 'comment': 'More local news please'})
        self.assertEqual(response.status_code, 303)
        self.assertIn('Thank you for your feedback!', self.client.get(response.location).text)
        self.assertNotIn('Thank you for your feedback!', self.client.get('/feedback').text)
        self.login()
        admin = self.client.get('/admin/feedback?q=Web+Reader')
        self.assertIn('More local news please', admin.text)
        self.assertIn('Source: Web', admin.text)
        self.assertIn('Kenya', admin.text)

    def test_feedback_source_migration_preserves_old_rows(self):
        import sqlite3
        with tempfile.TemporaryDirectory() as directory:
            path = os.path.join(directory, 'legacy.sqlite3')
            with sqlite3.connect(path) as db:
                db.execute('CREATE TABLE reader_feedback (id TEXT PRIMARY KEY, name TEXT, comment TEXT, country TEXT, created_at TEXT)')
                db.execute("INSERT INTO reader_feedback VALUES ('old', 'Reader', 'Hello', 'Kenya', '2026-09-01')")
            with patch.object(self.module, 'DATABASE', path):
                self.module.init_analytics()
                self.module.init_analytics()
            with sqlite3.connect(path) as db:
                self.assertEqual(db.execute('SELECT comment, source FROM reader_feedback').fetchone(), ('Hello', 'unknown'))

    def test_staff_scope_and_revocation(self):
        story = self.seed()
        self.login()
        response = self.client.post('/admin/users', data={
            'csrf_token': self.token(), 'username': 'reporter', 'password': 'long-enough-password',
            'role': 'categorizer', 'countries': ['tanzania'], 'categories': ['Business']})
        self.assertEqual(response.status_code, 302)
        worker = self.app.test_client()
        self.login('reporter', 'long-enough-password', worker)
        dashboard = worker.get('/admin/dashboard')
        self.assertEqual(dashboard.status_code, 200)
        self.assertIn('Newsroom queue', dashboard.text)
        self.assertNotIn('Traffic over time', dashboard.text)
        self.assertNotIn('Recent reader feedback', dashboard.text)
        self.assertEqual(worker.get('/admin/users').status_code, 403)
        self.assertEqual(worker.get('/admin/sources').status_code, 403)
        self.assertEqual(worker.get('/analytics').status_code, 403)
        self.assertEqual(worker.get('/admin/feedback').status_code, 403)
        for action, topic in [('reject', 'Business'), ('categorize', 'Sports')]:
            response = worker.post('/admin/news/' + story['id'], data={
                'csrf_token': self.token(worker), 'version': 1, 'action': action, 'topic': topic})
            self.assertEqual(response.status_code, 403)
        response = worker.post('/admin/news/' + story['id'], data={
            'csrf_token': self.token(worker), 'version': 1, 'action': 'categorize', 'topic': 'Business'})
        self.assertEqual(response.status_code, 302)
        with self.room.db() as db:
            user = self.room.sql(db, 'SELECT * FROM newsroom_users').fetchone()
        response = self.client.post('/admin/users/' + user['id'], data={
            'csrf_token': self.token(), 'role': 'categorizer', 'countries': ['tanzania'], 'categories': ['Business']})
        self.assertEqual(response.status_code, 302)
        self.assertEqual(worker.get('/admin/news').status_code, 302)

    def test_today_filter_and_older_news(self):
        story = self.seed()
        self.login()
        self.assertIn(self.article['title'], self.client.get('/admin/news').text)
        yesterday = (datetime.now(timezone.utc) - timedelta(days=2)).isoformat()
        with self.room.db() as db:
            self.room.sql(db, 'UPDATE newsroom_articles SET created_at = ? WHERE id = ?', (yesterday, story['id']))
        self.assertNotIn(self.article['title'], self.client.get('/admin/news').text)
        self.assertIn(self.article['title'], self.client.get('/admin/news?day=').text)
        self.assertEqual(self.client.get('/admin/news?day=not-a-date').status_code, 400)

    def test_all_admin_pages_and_csrf(self):
        self.login()
        for path in ['/admin/news', '/admin/news/add', '/admin/users', '/admin/sources', '/admin/sources/edit/1', '/admin/websub', '/analytics']:
            response = self.client.get(path)
            self.assertEqual(response.status_code, 200, path)
            soup = BeautifulSoup(response.text, 'html.parser')
            for form in soup.select('form[method=post]'):
                if form.get('action') == '/subscribe':
                    continue
                self.assertIsNotNone(form.select_one('input[name=csrf_token]'), path)
        self.assertEqual(self.client.post('/admin/sources/toggle/1').status_code, 400)
        self.assertEqual(self.client.post('/admin/news/add', data={
            'csrf_token': self.token(), 'country': 'tanzania', 'title': 'Manual news', 'source': 'Publisher',
            'link': 'javascript:alert(1)'}).status_code, 400)

    def test_malformed_admin_session_returns_to_login(self):
        self.login()
        with self.client.session_transaction() as session:
            session['admin_last_seen'] = 'invalid'
        response = self.client.get('/admin/news')
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.location, '/admin/login')

        self.login()
        with self.client.session_transaction() as session:
            session['csrf_token'] = 123
        self.assertEqual(self.client.post('/admin/sources').status_code, 400)

    def test_signed_websub_delivery_and_paused_source(self):
        with self.room.db() as db:
            self.room.sql(db, '''INSERT INTO websub_subscriptions
                (id, source_id, source_feed, topic_url, hub_url, secret, status, pending_mode, requested_at)
                VALUES ('callback-test', 1, 'https://example.com/feed', 'https://example.com/feed',
                'https://hub.example.com', 'test-secret', 'pending', 'subscribe', ?)''', (int(time.time()),))
        endpoint = '/websub/callback/callback-test'
        params = {'hub.mode': 'subscribe', 'hub.topic': 'https://example.com/feed',
                  'hub.challenge': '<script>test</script>', 'hub.lease_seconds': '3600'}
        bad = {**params, 'hub.topic': 'https://attacker.example/feed'}
        self.assertEqual(self.client.get(endpoint, query_string=bad).status_code, 404)
        response = self.client.get(endpoint, query_string=params)
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.content_type.startswith('text/plain'))
        payload = b'<rss version="2.0"><channel><title>News</title><item><title>Incoming</title><link>https://example.com/1</link><description>Story</description></item></channel></rss>'
        self.assertEqual(self.client.post(endpoint, data=payload).status_code, 403)
        signature = hmac.new(b'test-secret', payload, hashlib.sha256).hexdigest()
        for _ in range(2):
            self.assertEqual(self.client.post(endpoint, data=payload, headers={'X-Hub-Signature': 'sha256=' + signature}).status_code, 204)
        self.assertEqual(len(self.room.public_articles('tanzania', 'Uncategorized')), 1)
        with self.room.db() as db:
            self.room.sql(db, 'UPDATE trusted_sources SET is_active = 0 WHERE id = 1')
        self.assertEqual(self.client.post(endpoint, data=payload, headers={'X-Hub-Signature': 'sha256=' + signature}).status_code, 410)

    def test_websub_discovery_and_request(self):
        websub = self.module.websub
        with patch('websub.download', return_value=(b'', {'hub': {'url': 'https://hub.example.com'}, 'self': {'url': self.source['feed_url']}}, self.source['feed_url'])), patch('websub.public_url', side_effect=lambda url: url), patch('websub.requests.post', return_value=Mock(status_code=202)) as post:
            websub.send(self.source)
        args = post.call_args.kwargs['data']
        self.assertEqual(args['hub.mode'], 'subscribe')
        self.assertIn('/websub/callback/', args['hub.callback'])
        self.assertTrue(args['hub.secret'])
        subscription = websub.subscription(1)
        self.assertEqual(subscription['pending_mode'], 'subscribe')
        self.assertEqual(subscription['status'], 'pending')

    def test_rejected_news_disappears_and_can_be_reopened(self):
        story = self.seed()
        self.login()
        path = '/admin/news/' + story['id']
        response = self.client.post(path, data={'csrf_token': self.token(), 'version': 1, 'action': 'reject'})
        self.assertEqual(response.status_code, 302)
        self.assertFalse(self.room.public_articles('tanzania', 'Top Stories'))
        self.assertFalse(self.client.get('/api/v1/search?q=business').json['data'])
        response = self.client.post(path, data={'csrf_token': self.token(), 'version': 2, 'action': 'reset'})
        self.assertEqual(response.status_code, 302)
        self.assertEqual(len(self.room.public_articles('tanzania', 'Uncategorized')), 1)

    def test_east_africa_midnight_boundary(self):
        story = self.seed()
        self.login()
        with self.room.db() as db:
            self.room.sql(db, 'UPDATE newsroom_articles SET created_at = ? WHERE id = ?',
                          ('2026-09-16T21:01:00+00:00', story['id']))
        self.assertIn(self.article['title'], self.client.get('/admin/news?day=2026-09-17').text)
        self.assertNotIn(self.article['title'], self.client.get('/admin/news?day=2026-09-16').text)

    def test_paused_source_cannot_ingest(self):
        with self.room.db() as db:
            self.room.sql(db, 'UPDATE trusted_sources SET is_active = 0 WHERE id = 1')
        self.assertEqual(self.room.ingest(self.source, [self.article]), 0)
        self.assertFalse(self.room.public_articles('tanzania', 'Top Stories'))

    def test_visitor_country_ignores_untrusted_headers(self):
        from flask import request
        with patch.dict(os.environ, {'GEO_COUNTRY_HEADER': 'CF-IPCountry', 'GEO_TRUSTED_PROXY_CIDRS': '10.0.0.0/8', 'GEOIP_DATABASE_PATH': ''}):
            with self.app.test_request_context('/', headers={'CF-IPCountry': 'KE'}, environ_base={'REMOTE_ADDR': '8.8.8.8'}):
                self.assertEqual(visitor_country(request), 'Unknown')
            with self.app.test_request_context('/', headers={'CF-IPCountry': 'KE'}, environ_base={'REMOTE_ADDR': '10.0.0.1'}):
                self.assertEqual(visitor_country(request), 'KE')
            with self.app.test_request_context('/', headers={'CF-IPCountry': 'XX'}, environ_base={'REMOTE_ADDR': '10.0.0.1'}):
                self.assertEqual(visitor_country(request), 'Unknown')

    def test_visitor_origin_is_separate_from_news_country(self):
        with patch('app.visitor_country', return_value='KE'):
            self.client.get('/news/tanzania/top-stories')
        db = self.module.db_connect(self.module.DATABASE)
        try:
            row = self.module.execute_sql(db, "SELECT page_views FROM visitor_country_daily WHERE country_code = 'KE'").fetchone()
            self.assertGreaterEqual(row['page_views'], 1)
        finally:
            db.close()

    def test_analytics_counts_returning_browsers_once_per_day(self):
        self.login()
        first = self.app.test_client()
        second = self.app.test_client()
        clock = datetime(2026, 1, 8, 10, tzinfo=timezone.utc)
        with patch('app.datetime') as app_datetime:
            app_datetime.now.return_value = clock - timedelta(days=1)
            first.get('/')
            app_datetime.now.return_value = clock
            with patch('app.visitor_country', return_value='TZ'):
                first.get('/')
                second.get('/')
            with patch('app.visitor_country', return_value='KE'):
                first.get('/')
            response = self.client.get('/analytics')
            dashboard = self.client.get('/admin/dashboard')
        cards = BeautifulSoup(response.text, 'html.parser').select('.stats-grid .stat-card')
        self.assertEqual(cards[2].strong.get_text(strip=True), '2')
        self.assertEqual(dashboard.status_code, 200)
        page = BeautifulSoup(dashboard.text, 'html.parser')
        self.assertEqual(page.select('.dashboard-metrics dd')[2].get_text(strip=True), '2')
        self.assertEqual(len(page.select('.dashboard-chart li')), 7)
        self.assertEqual(len(page.select('.dashboard-chart-column')), 7)
        self.assertEqual(page.select('.dashboard-chart-value')[-1].get_text(strip=True), '3')
        self.assertEqual(page.select_one('.dashboard-chart-column[aria-pressed="true"]')['aria-controls'],
                         'traffic-detail-7')
        self.assertEqual(len(page.select('.dashboard-traffic-details section[hidden]')), 6)
        detail = page.select_one('#traffic-detail-7').get_text(' ', strip=True)
        self.assertIn('Tanzania · 2 views', detail)
        self.assertIn('Kenya · 1 view', detail)
        editions = {row.span.get_text(strip=True): row.strong.get_text(strip=True)
                    for row in page.select('.dashboard-editions li')}
        self.assertEqual(set(editions), {country['name'] for country in self.module.COUNTRIES.values()})
        self.assertEqual(editions['Rwanda'], '0 views')

    def test_auto_category_audit_manual_override_and_replay(self):
        with patch.dict(os.environ, {'NEWS_AUTO_CATEGORIZE': 'local'}):
            self.article.update(title='Kocha ajiandaa kwa ligi', summary='Timu yafunga mabao matatu')
            story = self.seed()
        self.assertEqual(story['topic'], 'Sports')
        self.assertEqual(story['categorized_by'], 'Automatic')
        self.assertEqual(story['status'], 'published')
        with self.room.db() as db:
            audit = self.room.sql(db, "SELECT * FROM newsroom_audit WHERE action = 'auto_categorize'").fetchone()
        self.assertEqual(audit['new_topic'], 'Sports')
        self.login()
        self.assertIn('Automatically categorized', self.client.get('/admin/news').text)
        response = self.client.post('/admin/news/' + story['id'], data={
            'csrf_token': self.token(), 'version': story['version'], 'action': 'categorize', 'topic': 'Health'})
        self.assertEqual(response.status_code, 302)
        with patch('editorial.classify') as classifier:
            self.assertEqual(self.room.ingest(self.source, [self.article]), 0)
            classifier.assert_not_called()
        self.assertEqual(self.room.public_articles('tanzania', 'Health')[0]['topic'], 'Health')

    def test_ollama_assigns_primary_topic_and_records_attribution(self):
        with patch.dict(os.environ, {'NEWS_AUTO_CATEGORIZE': 'ollama'}), \
                patch('categorization.requests.post') as post:
            os.environ.pop('NEWS_CATEGORY_MODEL', None)
            post.return_value.json.return_value = {
                'done': True, 'done_reason': 'stop',
                'message': {'content': '{"category":"Business","confidence":0.95,"reason":"Loans for farmers"}'},
            }
            self.article['title'] = 'Serikali yatangaza mikopo kwa wakulima'
            story = self.seed()
            self.assertEqual(story['topic'], 'Business')
            self.assertEqual(story['categorized_by'], 'Ollama (AI)')
            self.assertEqual(post.call_args.args[0], 'http://127.0.0.1:11434/api/chat')
            self.assertFalse(post.call_args.kwargs['json']['stream'])
            self.assertEqual(post.call_args.kwargs['json']['model'], 'qwen2.5:1.5b')

            post.return_value.json.return_value['message']['content'] = (
                '{"category":"Business","confidence":0.40,"reason":"Unclear"}'
            )
            self.article['link'] = 'https://example.com/news/unclear'
            self.article['title'] = 'Taarifa mpya yatolewa'
            self.room.ingest(self.source, [self.article])
            self.assertEqual(self.room.public_articles('tanzania', 'Uncategorized')[0]['status'], 'uncategorized')
        self.login()
        self.assertIn('Categorized by Ollama (AI)', self.client.get('/admin/news').text)
        self.assertNotIn('Ollama (AI) configured', self.client.get('/admin/news').text)
        with patch.dict(os.environ, {'NEWS_AUTO_CATEGORIZE': 'ollama'}):
            self.assertIn('Ollama (AI) configured', self.client.get('/admin/news').text)

    def test_editor_can_prepare_social_drafts_linking_to_unganishwa(self):
        with patch.dict(os.environ, {'NEWS_AUTO_CATEGORIZE': 'off'}):
            article = self.seed()
        article_id = article['id']
        public_url = f'/story/{article_id}'
        admin_url = f'/admin/news/{article_id}'
        self.assertEqual(self.client.get(public_url).status_code, 404)
        self.login()
        token = self.token()
        social_posts = '/admin/social-posts'
        self.assertIn('No categorized stories', self.client.get(social_posts).text)
        self.assertEqual(self.client.post(admin_url, data={
            'csrf_token': token, 'version': article['version'], 'action': 'categorize', 'topic': 'Business',
        }).status_code, 302)
        self.assertEqual(self.client.get(public_url).status_code, 404)
        queue = self.client.get(social_posts)
        self.assertEqual(queue.status_code, 200)
        self.assertIn(admin_url + '#social-post', queue.text)
        self.assertIn('Prepare social post', queue.text)
        with patch('editorial.ollama_result', return_value={'summary': 'Muhtasari mfupi wa habari.'}) as ollama:
            result = self.client.post(admin_url + '/social-draft', data={'csrf_token': token})
        self.assertEqual(result.status_code, 200)
        self.assertEqual(result.json['summary'], 'Muhtasari mfupi wa habari.')
        ollama.assert_called_once()
        self.assertEqual(self.client.get(public_url).status_code, 404)
        summary = 'An original Unganishwa summary with context for readers.'
        self.assertEqual(self.client.post(admin_url, data={
            'csrf_token': token, 'version': article['version'] + 1,
            'action': 'publish_social_summary', 'social_summary': summary,
        }).status_code, 302)

        self.assertIn('Open drafts', self.client.get(social_posts).text)
        details = BeautifulSoup(self.client.get(admin_url).text, 'html.parser')
        drafts = [field.get_text() for field in details.select('#social-post textarea[readonly]')]
        for platform, draft in zip(('whatsapp', 'facebook'), drafts):
            self.assertIn(self.module.PUBLIC_SITE_URL + public_url, draft)
            self.assertIn(f'utm_source={platform}', draft)
        self.assertEqual(len(drafts), 2)
        self.assertIsNotNone(details.select_one('#social-post button[data-social-copy]'))

        public = self.app.test_client()
        response = public.get(public_url + '?utm_source=whatsapp')
        self.assertEqual(response.status_code, 200)
        self.assertIn(summary, response.text)
        self.assertIn(article['link'], response.text)
        self.assertEqual(self.client.post(admin_url, data={
            'csrf_token': token, 'version': article['version'] + 2, 'action': 'reject',
        }).status_code, 302)
        self.assertEqual(public.get(public_url).status_code, 404)

    def test_editor_wins_during_classification(self):
        def edit(*args, **kwargs):
            with self.room.db() as db:
                self.room.sql(db, "UPDATE newsroom_articles SET version = 2, status = 'rejected'")
            return 'Sports', 'Automatic result'
        with patch('editorial.classify', side_effect=edit):
            story = self.seed()
        self.assertEqual(story['status'], 'rejected')
        self.assertIsNone(story['topic'])

    def test_home_pagination_search_and_no_duplicate_stories(self):
        with patch.dict(os.environ, {'NEWS_AUTO_CATEGORIZE': 'off'}):
            self.room.ingest(self.source, [
                {'title': f'Archive headline {i}', 'summary': 'Reporting',
                 'link': f'https://example.com/archive/{i}'} for i in range(45)])
        def story_links(response):
            soup = BeautifulSoup(response.text, 'html.parser')
            return [a['href'] for a in soup.select('.edition-card h3 a, .edition-story-row h3 a')]
        with patch.object(self.room, 'public_articles', side_effect=AssertionError('Full archive loaded')):
            first = self.client.get('/')
            second = self.client.get('/?page=2')
            last = self.client.get('/?page=999')
            self.assertEqual(len(story_links(first)), 9)
            homepage = BeautifulSoup(first.text, 'html.parser')
            self.assertEqual(len(homepage.select('.edition-story-row')), 6)
            self.assertEqual(len(homepage.select('.edition-main-story')), 1)
            self.assertEqual(len(homepage.select('.edition-side-stories .edition-card')), 2)
            self.assertEqual(len(homepage.select('.edition-countries a')), len(self.module.COUNTRIES))
            self.assertIsNone(homepage.select_one('.edition-hero, .publisher-art, .edition-countries img'))
            self.assertEqual(len(set(story_links(first))), 9)
            self.assertEqual(len(story_links(second)), 9)
            self.assertEqual(len(story_links(last)), 9)
            self.assertFalse(set(story_links(first)) & set(story_links(second)))
            self.assertIsNone(BeautifulSoup(second.text, 'html.parser').select_one('.edition-cards'))
            self.assertIn('Page 5 of 5', last.text)
            self.assertEqual(len(story_links(self.client.get('/?page=bad'))), 9)
            self.assertIn('1 story', self.client.get('/?q=Archive+headline+44').text)
            self.assertIn('No stories match your search.', self.client.get('/?q=%25').text)
            search = self.client.get('/search?q=Archive&page=2')
            self.assertEqual(len(BeautifulSoup(search.text, 'html.parser').select('a.public-search-story')), 20)
            self.assertIn('Page 2 of 3', search.text)
        with self.room.db() as db:
            self.room.sql(db, "UPDATE newsroom_articles SET status = 'published', topic = 'Business'")
        edition = self.client.get('/news/tanzania/business?language=Original&q=Archive&page=2')
        soup = BeautifulSoup(edition.text, 'html.parser')
        following = soup.select_one('.news-pagination a:last-child')['href']
        self.assertIn('page=3', following)
        self.assertIn('q=Archive', following)
        self.assertIn('language=Original', following)
        self.assertEqual(self.client.get(following).status_code, 200)

    def test_feedback_notification_clears_after_opening_inbox(self):
        self.login()
        def has_dot(response):
            return BeautifulSoup(response.text, 'html.parser').select_one('.feedback-unread-dot') is not None

        self.client.get('/admin/feedback')
        self.assertFalse(has_dot(self.client.get('/admin/news')))
        payload = {'name': 'Badge Reader', 'country': 'Kenya', 'comment': 'Useful', 'email': 'invalid'}
        invalid = self.client.post('/feedback', data=payload)
        self.assertEqual(invalid.status_code, 400)
        self.assertIn('Please enter a valid email address.', invalid.text)
        payload['email'] = 'badge@example.com'
        self.assertEqual(self.client.post('/feedback', data=payload).status_code, 303)
        self.assertTrue(has_dot(self.client.get('/admin/news')))
        result = self.client.get('/admin/feedback?q=badge%40example.com')
        self.assertIn('badge@example.com', result.text)
        self.assertTrue(has_dot(result))
        self.assertFalse(has_dot(self.client.get('/admin/feedback')))
        self.assertFalse(has_dot(self.client.get('/admin/news')))

    def test_inline_feedback_json_and_no_javascript(self):
        page = BeautifulSoup(self.client.get('/?language=Original').text, 'html.parser')
        form = page.select_one('#home-feedback-form')
        self.assertIsNotNone(form)
        self.assertEqual([label.get_text(strip=True) for label in form.select('label')],
                         ['Name', 'Country', 'Email address', 'Comment'])
        self.assertEqual(form.select_one('button').get_text(' ', strip=True), 'Send feedback ↗')
        invalid = self.client.post('/', data={'name': 'Asha', 'comment': 'Hello'},
                                   headers={'Accept': 'application/json'})
        self.assertEqual(invalid.status_code, 400)
        self.assertIn('country', invalid.json['errors'])
        self.assertIn('email', invalid.json['errors'])
        valid = self.client.post('/?page=2', data={'name': 'Inline Reader', 'country': 'Kenya', 'email': 'inline@example.com', 'comment': 'Inline message'},
                                 headers={'Accept': 'application/json'})
        self.assertTrue(valid.json['ok'])
        response = self.client.post('/news/tanzania/business?language=Original',
            data={'name': 'Fallback Reader', 'country': 'Kenya', 'email': 'fallback@example.com', 'comment': 'Fallback message'}, follow_redirects=True)
        self.assertIn('Thank you for your feedback!', response.text)
        self.assertIn('id="home-feedback-form"', response.text)
        invalid = self.client.post('/', data={'name': 'Retained name'})
        self.assertEqual(invalid.status_code, 400)
        self.assertIn('value="Retained name"', invalid.text)
        self.login()
        inbox = self.client.get('/admin/feedback?q=Inline+Reader')
        self.assertIn('Inline message', inbox.text)
        self.assertIn('Source: Web', inbox.text)

    def test_archive_reclassification_preview_apply_and_editor_protection(self):
        with patch.dict(os.environ, {'NEWS_AUTO_CATEGORIZE': 'off'}):
            self.article['title'] = 'Mikopo ya asilimia kumi kuinua wananchi Bukoba'
            story = self.seed()
            self.room.ingest(self.source, [{**self.article, 'link': 'https://example.com/protected'}])
        with self.room.db() as db:
            self.room.sql(db, "UPDATE newsroom_articles SET version = 2 WHERE link = ?", ('https://example.com/protected',))
        runner = self.app.test_cli_runner()
        preview = runner.invoke(args=['categorize-news', '--country', 'tanzania'])
        self.assertEqual(preview.exit_code, 0, preview.output)
        self.assertIn('Would assign: 1', preview.output)
        self.assertEqual(len(self.room.public_articles('tanzania', 'Uncategorized')), 2)
        applied = runner.invoke(args=['categorize-news', '--country', 'tanzania', '--apply'])
        self.assertEqual(applied.exit_code, 0, applied.output)
        self.assertIn('Assigned: 1', applied.output)
        self.assertEqual(len(self.room.public_articles('tanzania', 'Business')), 1)
        self.assertEqual(len(self.room.public_articles('tanzania', 'Uncategorized')), 1)
        self.assertIn('Assigned: 0', runner.invoke(args=['categorize-news', '--apply']).output)

    def test_language_selector_google_fallback_preserves_edition(self):
        from urllib.parse import urlsplit, parse_qs
        with patch.dict(os.environ, {'GOOGLE_TRANSLATE_API_KEY': ''}):
            response = self.client.get('/news/tanzania/business?q=loans')
            soup = BeautifulSoup(response.text, 'html.parser')
            option = soup.select_one('#edition-language option[value="English"]')
            url = urlsplit(option['data-url'])
            self.assertEqual(url.hostname, 'translate.google.com')
            params = parse_qs(url.query)
            self.assertEqual(params['tl'], ['en'])
            source = urlsplit(params['u'][0])
            self.assertEqual(source.path, '/news/tanzania/business')
            self.assertEqual(parse_qs(source.query)['language'], ['Original'])
            self.assertEqual(parse_qs(source.query)['q'], ['loans'])
            fallback = self.client.get('/?language=English')
            self.assertEqual(fallback.status_code, 200)
            self.assertIn('Translate with Google', fallback.text)
            self.assertIn('id="home-feedback-form"', fallback.text)
        with patch.dict(os.environ, {'GOOGLE_TRANSLATE_API_KEY': 'test'}):
            response = self.client.get('/')
            soup = BeautifulSoup(response.text, 'html.parser')
            option = soup.select_one('#edition-language option[value="English"]')
            self.assertTrue(option['data-url'].startswith('/news/tanzania/'))


if __name__ == '__main__':
    unittest.main()
