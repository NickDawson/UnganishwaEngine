from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
import secrets
import hashlib
import json
import os
import re
import sqlite3
import time
import uuid
from pathlib import Path
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup
from flask import Flask, Response, abort, g, jsonify, redirect, render_template, request, session, url_for
from werkzeug.security import check_password_hash, generate_password_hash
from advertising import register_ads
from sports_admin import register_sports
from api import register_api
from editorial import Newsroom, plain_text
from distribution import Studio
from taxonomy import TOPICS, TOPIC_ALIASES, localized_labels, slugify
from websub import WebSub
from ingestion import download, feed_articles
from visitor_geo import visitor_country
from translation import (COUNTRY_LANGUAGES, resolve_language, translate_page,
                         TranslationUnavailable, google_website_url)

EAST_AFRICA_TIME = timezone(timedelta(hours=3), 'EAT')


def east_africa_time(value, date_format='%d %b %Y · %H:%M'):
    if not value:
        return ''
    timestamp = datetime.fromisoformat(value) if isinstance(value, str) else value
    if timestamp.tzinfo is None:
        timestamp = timestamp.replace(tzinfo=timezone.utc)
    return timestamp.astimezone(EAST_AFRICA_TIME).strftime(date_format)


app = Flask(__name__)
app.add_template_filter(east_africa_time, 'east_africa_time')


@app.template_filter('edition_publication')
def edition_publication(value):
    if not value or value.strip().lower() == 'recently':
        return ''
    try:
        formatted = east_africa_time(value.strip())
    except (ValueError, OverflowError):
        try:
            formatted = east_africa_time(parsedate_to_datetime(value.strip()))
        except (TypeError, ValueError, OverflowError):
            return value
    return f'{formatted} EAT'


@app.template_filter('public_summary')
def public_summary(value):
    summary = plain_text(value, 10000)
    # Older feeds sometimes stored stylesheet rules as the entire description.
    if re.match(r'^[.#@][^{}]{1,350}\{\s*[-\w]+\s*:', summary):
        return ''
    return summary


app.secret_key = os.environ.get('FLASK_SECRET_KEY') or secrets.token_hex(32)
app.config['PERMANENT_SESSION_LIFETIME'] = timedelta(minutes=30)
app.config['SESSION_COOKIE_HTTPONLY'] = True
app.config['SESSION_COOKIE_SAMESITE'] = 'Lax'
DATA_DIRECTORY = Path(os.environ.get('UNGANISHWA_DATA_DIR', str(Path(__file__).parent)))
DATABASE = DATA_DIRECTORY / 'unganishwa_analytics.sqlite3'
SOURCE_DATABASE = DATA_DIRECTORY / 'trusted_sources.sqlite3'
CURATED_SOURCES_FILE = Path(__file__).with_name('data') / 'east_africa_news_sources.json'
DATABASE_URL = os.environ.get('DATABASE_URL', '').strip()
ADMIN_USERNAME = os.environ.get('UNGANISHWA_ADMIN_USER', 'admin')
ADMIN_PASSWORD = os.environ.get('UNGANISHWA_ADMIN_KEY', 'admin123')
ADMIN_PASSWORD_HASH = generate_password_hash(ADMIN_PASSWORD, method='pbkdf2:sha256')
GOOGLE_ADS_CLIENT = os.environ.get('GOOGLE_ADS_CLIENT', '').strip() or 'ca-pub-5357998343465142'
GOOGLE_ADS_SLOT = os.environ.get('GOOGLE_ADS_SLOT', '').strip()
GOOGLE_ADS_PREVIEW = os.environ.get('GOOGLE_ADS_PREVIEW') == '1'
GOOGLE_ANALYTICS_MEASUREMENT_ID = os.environ.get('GOOGLE_ANALYTICS_MEASUREMENT_ID', 'G-NGWBW4D42X').strip()
API_CORS_ORIGIN = os.environ.get('API_CORS_ORIGIN', '*')
SPONSOR_NAME = os.environ.get('SPONSOR_NAME', '')
SPONSOR_URL = os.environ.get('SPONSOR_URL', '')
AFFILIATE_LABEL = os.environ.get('AFFILIATE_LABEL', 'Recommended for our readers')
AFFILIATE_URL = os.environ.get('AFFILIATE_URL', '')
PUBLIC_SITE_URL = os.environ.get('PUBLIC_SITE_URL', 'https://www.unganishwa.com').rstrip('/')

COUNTRIES = {
    'tanzania': {'name': 'Tanzania', 'code': 'TZ', 'accent': 'teal'},
    'kenya': {'name': 'Kenya', 'code': 'KE', 'accent': 'coral'},
    'uganda': {'name': 'Uganda', 'code': 'UG', 'accent': 'gold'},
    'rwanda': {'name': 'Rwanda', 'code': 'RW', 'accent': 'blue'},
    'burundi': {'name': 'Burundi', 'code': 'BI', 'accent': 'green'},
    'congo': {'name': 'Congo (DRC)', 'code': 'CD', 'accent': 'blue'},
    'somalia': {'name': 'Somalia', 'code': 'SO', 'accent': 'teal'},
    'south-sudan': {'name': 'South Sudan', 'code': 'SS', 'accent': 'gold'},
}

TOPIC_SLUGS = {topic: slugify(topic) for topic in TOPICS}
SLUG_TOPICS = TOPIC_ALIASES

INFO_PAGES = {
    'about': {'title': 'About Unganishwa', 'intro': 'Unganishwa brings trusted East African reporting into one clear, reader-friendly briefing.', 'sections': [('Our purpose', 'We help readers follow the stories shaping Tanzania, Kenya, Uganda, Rwanda and Burundi without losing the local context.'), ('How it works', 'Our platform collects stories from reviewed publishers, organises them by region and topic, and always links readers to the original report.'), ('Our standard', 'Clarity, source transparency and regional relevance guide how stories appear on Unganishwa.')]},
    'privacy': {
        'title': 'Privacy Policy',
        'updated': '1 January 2026',
        'intro': 'This policy explains how Unganishwa handles information when you browse unganishwa.com, subscribe, send feedback, or use the connected subscription and feedback services. It also explains advertising cookies and your privacy choices.',
        'sections': [
            ('About this service',
             'The company Unganishwa operates this news discovery service and is responsible for the personal information it collects as described in this policy. The service links readers to reporting from independent publishers. For questions about this policy or requests concerning your information, contact info@unganishwa.com.'),
            ('Information you provide',
             'When you enquire about a trip, we store your name, country, email, phone and WhatsApp numbers, chosen trip, group size, preferred dates and any budget you provide so authorised staff can contact you and track your enquiry. When you subscribe, we store your email address, subscription time and whether you subscribed through the website or mobile service. When you submit feedback, we store the name, country and comment you enter, the submission time and its source. The website also requires an email address so authorised staff can follow up on your feedback. Feedback is available to authorised staff for review. Please do not include sensitive personal information in your comments. If you register for notifications through a connected service, we store the notification token, device platform and registration time.'),
            ('Advertising enquiries',
             'When you request a quote, we store your name, business, email, optional phone number and budget, advertising preferences, message and submission time. Administrators use these details to review your enquiry, contact you and prepare an advertisement. Enquiries remain on file until manually removed.'),
            ('Visit statistics and technical information',
             'We record page-view counts, the country edition visited, first and most recent visit times, and a hashed browser identifier to estimate returning visitors. Where configured, we estimate your country from your IP address using a local lookup database or a trusted proxy country header. Our application analytics store the country result rather than the raw IP address. These browser identifiers are pseudonymous, not fully anonymous. The web server and hosting infrastructure may separately process IP addresses, requested URLs and browser information in access or security logs.'),
            ('Cookies used by Unganishwa',
             'The unganishwa_visitor cookie contains a random browser identifier and lasts for up to one year unless you delete it sooner. It supports visit and returning-visitor statistics. We also use a session cookie for functions such as staff sign-in, security and form confirmation messages. Deleting cookies does not automatically delete records already stored on our server. You can block or clear cookies in your browser, although some functions may stop working.'),
            ('How we use information',
             'We use submitted information to manage subscriptions and notification registrations, review feedback and respond to requests. We use technical information to operate and secure the service and understand readership. Where applicable privacy law requires a legal basis, this may be consent for optional advertising or communications, providing a service you request, legitimate interests in operating and protecting the service, or meeting a legal obligation. The applicable basis depends on the activity and your location.'),
            ('Google AdSense and advertising partners',
             'Unganishwa is configured to use Google AdSense. When Google advertising code loads, Google and other advertising vendors may collect information through cookies, web beacons, IP addresses and browser or device identifiers. Google and its partners may use advertising cookies to show ads based on previous visits to this website and other websites, measure ad performance and prevent fraud. The ads and vendors available depend on our AdSense settings, your location and your consent choices. See the Google data-use and advertising controls linked below.'),
            ('Advertising consent and your choices',
             'Google requires a certified consent platform for personalised ads served to visitors in the European Economic Area, the United Kingdom and Switzerland. Where a consent message is displayed, use its controls to accept, decline or manage the purposes and advertising partners presented. You can revisit your choices through the privacy or consent control provided by that platform when available. You can also manage Google personalised advertising in My Ad Center and use the industry opt-out link below for participating vendors. Declining personalisation does not necessarily remove all advertisements. This policy does not itself collect consent or enable a consent platform.'),
            ('Hosting, fonts, translation and external links',
             'Our website is hosted on Contabo infrastructure. Pages request fonts from Google Fonts, which exposes connection information such as your IP address to Google. Choosing a Google Translate version may send the requested page URL and browser connection information to Google; where server-side translation is enabled, page text is sent for translation. Opening a news article, advertisement or other external link takes you to a separate service whose own privacy policy applies. Providers may process information in countries outside your country of residence.'),
            ('Access and disclosure',
             'Authorised staff can access information needed to operate the service and review feedback. Hosting and technical providers process information needed to deliver their services, and advertising providers receive information when their code runs. Information may also be disclosed when required by law or necessary to investigate abuse and protect the service. The provider links below explain Google’s own data practices.'),
            ('How long information is kept',
             'The one-year visitor cookie lifetime is not a deletion schedule for server records. The current application has no automatic expiry for subscription records, feedback, notification registrations or browser-level analytics. These records remain until removed through administration or in response to an applicable request. Hosting logs and provider-held information may follow separate retention schedules. Contact us about deletion of information associated with you.'),
            ('Your privacy requests',
             'Depending on the law that applies to you, you may have rights to access, correct or delete your information, restrict or object to processing, receive a portable copy, or withdraw consent. Email info@unganishwa.com with your request and enough information to locate the relevant record. We may need to verify that the information belongs to you. For subscription removal, identify the subscribed email address. You can disable notifications through your device or browser settings. You may also complain to the data protection authority responsible for your location. Browser-cookie changes alone do not remove subscription or feedback records.'),
            ('Security and policy changes',
             'We use access controls for staff functions, but no online service can guarantee complete security. Avoid sending passwords or other sensitive details through feedback forms. We will update this page when our practices change and revise the date above; where required, material changes will receive additional notice.'),
        ],
        'links': [
            ('Contact Unganishwa about privacy', 'mailto:info@unganishwa.com'),
            ('How Google uses information from sites and apps using its services', 'https://policies.google.com/technologies/partner-sites'),
            ('Google Privacy Policy', 'https://policies.google.com/privacy'),
            ('Google My Ad Center: personalised advertising choices', 'https://myadcenter.google.com/'),
            ('Advertising industry opt-out choices', 'https://optout.aboutads.info/'),
            ('Contabo Privacy Policy', 'https://contabo.com/en/legal/privacy/'),
        ],
    },
    'terms': {'title': 'Terms of Use', 'intro': 'By using Unganishwa, you agree to use the service lawfully and responsibly.', 'sections': [('News links', 'Unganishwa is a discovery platform. Linked publishers own and are responsible for their original reporting.'), ('Availability', 'We work to keep the service accurate and available, but feeds, links and features may change without notice.'), ('Acceptable use', 'Do not misuse the service, attempt unauthorised access, or interfere with other readers.')]},
    'editorial-policy': {'title': 'Editorial Policy', 'intro': 'Our editorial choices make regional news easier to discover while preserving source transparency.', 'sections': [('Source review', 'Sources are selected for relevance, publication consistency and a clear record of original reporting.'), ('Attribution', 'Every story names its publisher and links to the original page. Unganishwa summaries do not replace the full report.'), ('Independence', 'Advertising and sponsorship do not determine which stories are selected or how they are ranked.')]},
    'corrections': {'title': 'Corrections Policy', 'intro': 'Accuracy matters. We review credible correction requests promptly and transparently.', 'sections': [('Report an issue', 'Send the story title, link and a short explanation to info@unganishwa.com.'), ('What we correct', 'We correct errors introduced by our summaries, labels or source information. Corrections to an original article should also be sent to its publisher.')]},
    'contact': {'title': 'Contact Unganishwa', 'intro': 'Questions, source suggestions, partnerships and correction requests are welcome.', 'sections': [('Email us', 'Write to info@unganishwa.com and include enough detail for our team to respond efficiently.'), ('Source submissions', 'Publishers may send their website, RSS feed, country and coverage topics for editorial review.')]},
}



def db_connect(sqlite_path):
    if DATABASE_URL:
        import psycopg2
        from psycopg2.extras import RealDictCursor

        return psycopg2.connect(DATABASE_URL, cursor_factory=RealDictCursor)

    connection = sqlite3.connect(sqlite_path)
    connection.row_factory = sqlite3.Row
    return connection


def execute_sql(connection, query, parameters=()):
    if DATABASE_URL:
        query = query.replace('?', '%s')
        cursor = connection.cursor()
        cursor.execute(query, parameters)
        return cursor
    return connection.execute(query, parameters)


def get_db():
    if 'db' not in g:
        g.db = db_connect(DATABASE)
    return g.db


@app.teardown_appcontext
def close_db(exception=None):
    db = g.pop('db', None)
    if db is not None:
        db.close()


def init_analytics():
    with db_connect(DATABASE) as db:
        execute_sql(db, 'CREATE TABLE IF NOT EXISTS portal_stats (region TEXT PRIMARY KEY, visits INTEGER NOT NULL DEFAULT 0, visitors INTEGER NOT NULL DEFAULT 0)')
        execute_sql(db, '''
            CREATE TABLE IF NOT EXISTS anonymous_visitors (
                visitor_id TEXT PRIMARY KEY,
                first_seen TEXT NOT NULL,
                last_seen TEXT NOT NULL,
                page_views INTEGER NOT NULL DEFAULT 0
            )
        ''')
        execute_sql(db, '''
            CREATE TABLE IF NOT EXISTS traffic_daily (
                day TEXT PRIMARY KEY,
                page_views INTEGER NOT NULL DEFAULT 0,
                unique_visitors INTEGER NOT NULL DEFAULT 0
            )
        ''')
        execute_sql(db, '''
            CREATE TABLE IF NOT EXISTS subscriptions (
                email TEXT PRIMARY KEY,
                subscribed_at TEXT NOT NULL,
                source TEXT NOT NULL DEFAULT 'web'
            )
        ''')
        execute_sql(db, '''
            CREATE TABLE IF NOT EXISTS notification_subscriptions (
                token TEXT PRIMARY KEY,
                platform TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
        ''')
        execute_sql(db, """CREATE TABLE IF NOT EXISTS visitor_country_daily (
            day TEXT NOT NULL, country_code TEXT NOT NULL, page_views INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY (day, country_code))""")
        execute_sql(db, """CREATE TABLE IF NOT EXISTS visitor_country_browsers (
            day TEXT NOT NULL, country_code TEXT NOT NULL, visitor_hash TEXT NOT NULL,
            PRIMARY KEY (day, country_code, visitor_hash))""")
        execute_sql(db, '''CREATE TABLE IF NOT EXISTS tour_enquiries (
            id TEXT PRIMARY KEY, created_at TEXT NOT NULL, name TEXT NOT NULL,
            country TEXT NOT NULL, email TEXT NOT NULL, phone TEXT NOT NULL,
            package TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'New')''')
        tour_columns = set() if DATABASE_URL else {
            row['name'] for row in execute_sql(db, 'PRAGMA table_info(tour_enquiries)').fetchall()
        }
        for column, kind in [('travellers', 'INTEGER'), ('travel_dates', 'TEXT'),
                             ('budget', 'TEXT'), ('whatsapp', 'TEXT')]:
            if column not in tour_columns:
                guard = 'IF NOT EXISTS ' if DATABASE_URL else ''
                execute_sql(db, f'ALTER TABLE tour_enquiries ADD COLUMN {guard}{column} {kind}')
        execute_sql(db, 'CREATE INDEX IF NOT EXISTS tour_status ON tour_enquiries(status, created_at)')
        execute_sql(db, '''CREATE TABLE IF NOT EXISTS reader_feedback (
            id TEXT PRIMARY KEY, name TEXT NOT NULL, comment TEXT NOT NULL,
            country TEXT NOT NULL, created_at TEXT NOT NULL)''')
        if DATABASE_URL:
            execute_sql(db, 'ALTER TABLE reader_feedback ADD COLUMN IF NOT EXISTS email TEXT')
            execute_sql(db, "ALTER TABLE reader_feedback ADD COLUMN IF NOT EXISTS source TEXT NOT NULL DEFAULT 'unknown'")
        else:
            columns = {row['name'] for row in execute_sql(db, 'PRAGMA table_info(reader_feedback)').fetchall()}
            if 'email' not in columns:
                execute_sql(db, 'ALTER TABLE reader_feedback ADD COLUMN email TEXT')
            if 'source' not in columns:
                execute_sql(db, "ALTER TABLE reader_feedback ADD COLUMN source TEXT NOT NULL DEFAULT 'unknown'")
        execute_sql(db, 'CREATE INDEX IF NOT EXISTS reader_feedback_created ON reader_feedback (created_at, id)')
        execute_sql(db, '''CREATE TABLE IF NOT EXISTS reader_feedback_seen (
            admin_id TEXT PRIMARY KEY, last_seen TEXT NOT NULL)''')
        for region in COUNTRIES:
            execute_sql(db, 'INSERT INTO portal_stats (region) VALUES (?) ON CONFLICT (region) DO NOTHING', (region,))
        db.commit()


def init_trusted_sources():
    id_definition = 'INTEGER GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY' if DATABASE_URL else 'INTEGER PRIMARY KEY AUTOINCREMENT'
    with db_connect(SOURCE_DATABASE) as db:
        execute_sql(db, f'''
            CREATE TABLE IF NOT EXISTS trusted_sources (
                id {id_definition},
                country TEXT NOT NULL,
                topic TEXT NOT NULL,
                source_name TEXT NOT NULL,
                feed_url TEXT,
                site_url TEXT,
                source_type TEXT NOT NULL DEFAULT 'rss',
                is_active INTEGER NOT NULL DEFAULT 1,
                created_at TEXT DEFAULT CURRENT_TIMESTAMP
            )
        ''')
        execute_sql(db, '''
            DELETE FROM trusted_sources
            WHERE id NOT IN (
                SELECT MIN(id)
                FROM trusted_sources
                GROUP BY country, topic, source_name, COALESCE(feed_url, ''), COALESCE(site_url, '')
            )
        ''')
        execute_sql(db, '''
            CREATE UNIQUE INDEX IF NOT EXISTS idx_trusted_sources_unique
            ON trusted_sources (country, topic, source_name, feed_url, site_url)
        ''')
        existing = execute_sql(db, 'SELECT COUNT(*) AS count FROM trusted_sources').fetchone()['count']
        if existing == 0:
            seeds = [
                ('tanzania', 'Top Stories', 'The Citizen', 'https://www.thecitizen.co.tz/tanzania/rss', 'https://www.thecitizen.co.tz/', 'rss', 1),
                ('tanzania', 'National', 'Mwananchi', 'https://www.mwananchi.co.tz/rss', 'https://www.mwananchi.co.tz/', 'rss', 1),
                ('kenya', 'Top Stories', 'The Standard', 'https://www.standardmedia.co.ke/rss/headlines.php', 'https://www.standardmedia.co.ke/', 'rss', 1),
                ('kenya', 'Business', 'Business Daily', 'https://www.businessdailyafrica.com/bd/rss', 'https://www.businessdailyafrica.com/', 'rss', 1),
                ('uganda', 'Top Stories', 'Daily Monitor', 'https://www.monitor.co.ug/uganda/rss', 'https://www.monitor.co.ug/', 'rss', 1),
                ('rwanda', 'Top Stories', 'The New Times', 'https://www.newtimes.co.rw/rss.xml', 'https://www.newtimes.co.rw/', 'rss', 1),
                ('burundi', 'Top Stories', 'Iwacu', 'https://www.iwacu-burundi.org/feed/', 'https://www.iwacu-burundi.org/', 'rss', 1),
            ]
            for seed in seeds:
                execute_sql(db,
                'INSERT INTO trusted_sources (country, topic, source_name, feed_url, site_url, source_type, is_active) VALUES (?, ?, ?, ?, ?, ?, ?) ON CONFLICT DO NOTHING',
                seed,
                )
            db.commit()

        if CURATED_SOURCES_FILE.exists():
            curated_sources = json.loads(CURATED_SOURCES_FILE.read_text(encoding='utf-8'))
            for source in curated_sources:
                existing_source = execute_sql(
                    db,
                    'SELECT id, feed_url FROM trusted_sources WHERE country = ? AND source_name = ? ORDER BY id LIMIT 1',
                    (source['country'], source['source_name']),
                ).fetchone()
                if existing_source:
                    # Do not reset administrator edits or paused sources on restart.
                    continue
                else:
                    execute_sql(
                        db,
                        'INSERT INTO trusted_sources (country, topic, source_name, feed_url, site_url, source_type, is_active) VALUES (?, ?, ?, ?, ?, ?, ?) ON CONFLICT DO NOTHING',
                        (source['country'], source['topic'], source['source_name'], source['feed_url'], source['site_url'], source['source_type'], source['is_active']),
                    )
            db.commit()


def deduplicate_articles(articles):
    seen = set()
    result = []
    for article in articles:
        normalized = normalize_article(article)
        link = (normalized.get('link') or '').strip().lower()
        title = (normalized.get('title') or '').strip().lower()
        key = link or title or (normalized.get('summary') or '').strip().lower()
        if not key:
            continue
        if key in seen:
            continue
        seen.add(key)
        result.append(normalized)
    return result


init_analytics()
init_trusted_sources()


def record_visit(region, is_new_visitor, visitor_id):
    db = get_db()
    execute_sql(db, 'UPDATE portal_stats SET visits = visits + 1, visitors = visitors + ? WHERE region = ?',
                (1 if is_new_visitor else 0, region))
    now = datetime.now(timezone.utc).isoformat()
    visitor_hash = hashlib.sha256(visitor_id.encode('utf-8')).hexdigest()
    execute_sql(db, '''
        INSERT INTO anonymous_visitors (visitor_id, first_seen, last_seen, page_views)
        VALUES (?, ?, ?, 1)
        ON CONFLICT (visitor_id) DO UPDATE SET
            last_seen = excluded.last_seen,
            page_views = anonymous_visitors.page_views + 1
    ''', (visitor_hash, now, now))
    day = now[:10]
    execute_sql(db, '''
        INSERT INTO traffic_daily (day, page_views)
        VALUES (?, 1)
        ON CONFLICT (day) DO UPDATE SET page_views = traffic_daily.page_views + 1
    ''', (day,))
    origin = visitor_country(request)
    execute_sql(db, '''INSERT INTO visitor_country_daily (day, country_code, page_views)
        VALUES (?, ?, 1) ON CONFLICT (day, country_code) DO UPDATE SET
        page_views = visitor_country_daily.page_views + 1''', (day, origin))
    execute_sql(db, '''INSERT INTO visitor_country_browsers (day, country_code, visitor_hash)
        VALUES (?, ?, ?) ON CONFLICT DO NOTHING''', (day, origin, visitor_hash))
    db.commit()


@app.after_request
def add_visitor_cookie(response):
    if request.endpoint in ('travel', 'tourism'):
        response.headers['Cache-Control'] = 'private, no-store'
    if request.path.startswith('/api/'):
        response.headers['Access-Control-Allow-Origin'] = API_CORS_ORIGIN
        response.headers['Access-Control-Allow-Headers'] = 'Content-Type, Authorization'
        response.headers['Access-Control-Allow-Methods'] = 'GET, OPTIONS'
    if getattr(g, 'new_visitor_id', None):
        response.set_cookie('unganishwa_visitor', g.new_visitor_id,
                            max_age=60 * 60 * 24 * 365, httponly=True,
                            samesite='Lax')
    return response


@app.before_request
def track_portal_visit():
    if ((request.blueprint == 'ads' and request.endpoint != 'ads.advertise') or request.method != 'GET' or not request.endpoint or request.path.startswith(('/admin', '/websub/', '/static/'))
            or request.endpoint in ('analytics', 'api_health', 'api_countries', 'api_topics')):
        return
    region = (request.view_args or {}).get('country', request.args.get('country', 'tanzania')).lower()
    if region not in COUNTRIES:
        region = 'tanzania'
    visitor_id = request.cookies.get('unganishwa_visitor')
    is_new_visitor = not visitor_id
    if is_new_visitor:
        g.new_visitor_id = str(uuid.uuid4())
        visitor_id = g.new_visitor_id
    record_visit(region, is_new_visitor, visitor_id)


@app.before_request
def enforce_admin_session():
    if request.blueprint == 'studio' and request.method == 'POST':
        request.max_content_length = 5 * 1024 * 1024 + 64 * 1024
    if request.endpoint == 'ads.edit' and request.method == 'POST':
        request.max_content_length = 6 * 1024 * 1024
    return newsroom.authorize()


@app.context_processor
def inject_analytics_link():
    private_page = request.path.startswith('/admin') or request.path.startswith('/analytics')
    return {
        'analytics_url': '/analytics',
        'public_countries': COUNTRIES,
        'google_ads_client': GOOGLE_ADS_CLIENT,
        'google_ads_slot': GOOGLE_ADS_SLOT,
        'google_ads_preview': GOOGLE_ADS_PREVIEW,
        'google_analytics_measurement_id': GOOGLE_ANALYTICS_MEASUREMENT_ID,
        'sponsor_name': SPONSOR_NAME,
        'sponsor_url': SPONSOR_URL,
        'affiliate_label': AFFILIATE_LABEL,
        'affiliate_url': AFFILIATE_URL,
        'public_site_url': PUBLIC_SITE_URL,
        'default_robots_meta': 'noindex,nofollow' if private_page else 'index,follow,max-image-preview:large',
        'site_schema': {
            '@context': 'https://schema.org',
            '@graph': [
                {'@type': 'Organization', '@id': f'{PUBLIC_SITE_URL}/#organization', 'name': 'Unganishwa', 'url': f'{PUBLIC_SITE_URL}/', 'email': 'info@unganishwa.com'},
                {'@type': 'WebSite', '@id': f'{PUBLIC_SITE_URL}/#website', 'name': 'Unganishwa', 'url': f'{PUBLIC_SITE_URL}/', 'publisher': {'@id': f'{PUBLIC_SITE_URL}/#organization'}},
            ],
        },
    }


@app.route('/subscribe', methods=['POST'])
def subscribe():
    email = request.form.get('email', '').strip().lower()
    if not re.fullmatch(r'[^@\s]+@[^@\s]+\.[^@\s]+', email):
        return redirect(url_for('index', subscribed='invalid', _anchor='newsletter'))
    now = datetime.now(timezone.utc).isoformat()
    with db_connect(DATABASE) as db:
        execute_sql(db, '''
            INSERT INTO subscriptions (email, subscribed_at, source)
            VALUES (?, ?, 'web')
            ON CONFLICT (email) DO UPDATE SET subscribed_at = excluded.subscribed_at
        ''', (email, now))
        db.commit()
    return redirect(url_for('index', subscribed='success', _anchor='newsletter'))


@app.route('/admin/login', methods=['GET', 'POST'])
def admin_login():
    if newsroom.current_user():
        return redirect(url_for('admin_dashboard'))

    if request.method == 'POST':
        username = request.form.get('username', '').strip()
        password = request.form.get('password', '')
        if newsroom.authenticate(username, password):
            return redirect(url_for('admin_dashboard'))
        return render_template('admin_login.html', error='Invalid username or password.')
    return render_template('admin_login.html')


@app.route('/admin/logout')
def admin_logout():
    session.clear()
    return redirect(url_for('admin_login'))


@app.route('/admin/sources', methods=['GET', 'POST'])
def admin_sources():
    if not session.get('admin_logged_in'):
        return redirect(url_for('admin_login'))

    if request.method == 'POST':
        country = request.form.get('country', '').lower()
        topic = request.form.get('topic', 'Top Stories')
        source_name = request.form.get('source_name', '').strip()
        feed_url = request.form.get('feed_url', '').strip()
        site_url = request.form.get('site_url', '').strip()
        source_type = request.form.get('source_type', 'rss').lower()

        if country not in COUNTRIES or topic not in TOPICS or not source_name or not (feed_url or site_url):
            page_data = get_admin_source_page()
            return render_template('admin_sources.html', countries=COUNTRIES, topics=TOPICS,
                                   error='Please provide a valid country, topic, source name, and at least one source URL.',
                                   **page_data)

        with db_connect(SOURCE_DATABASE) as db:
            execute_sql(db,
                        'INSERT INTO trusted_sources (country, topic, source_name, feed_url, site_url, source_type, is_active) VALUES (?, ?, ?, ?, ?, ?, 1) ON CONFLICT DO NOTHING',
                        (country, topic, source_name, feed_url or None, site_url or None, source_type))
            db.commit()
        return redirect(url_for('admin_sources', added='1'))

    return render_template('admin_sources.html', countries=COUNTRIES, topics=TOPICS,
                           **get_admin_source_page())


def get_admin_source_page():
    search_query = request.args.get('q', '').strip()
    country_filter = request.args.get('country', '').lower()
    topic_filter = request.args.get('topic', '')
    status_filter = request.args.get('status', 'all').lower()
    try:
        requested_page = max(1, int(request.args.get('page', '1')))
    except ValueError:
        requested_page = 1
    page_size = 10

    filters = []
    params = []
    if search_query:
        filters.append('(LOWER(source_name) LIKE ? OR LOWER(COALESCE(site_url, \'\')) LIKE ?)')
        search_pattern = f'%{search_query.lower()}%'
        params.extend([search_pattern, search_pattern])
    if country_filter in COUNTRIES:
        filters.append('country = ?')
        params.append(country_filter)
    else:
        country_filter = ''
    if topic_filter in TOPICS:
        filters.append('topic = ?')
        params.append(topic_filter)
    else:
        topic_filter = ''
    if status_filter == 'active':
        filters.append('is_active = 1')
    elif status_filter == 'paused':
        filters.append('is_active = 0')
    else:
        status_filter = 'all'

    where_clause = f" WHERE {' AND '.join(filters)}" if filters else ''
    with db_connect(SOURCE_DATABASE) as db:
        total_filtered = execute_sql(db, f'SELECT COUNT(*) AS count FROM trusted_sources{where_clause}', params).fetchone()['count']
        total_pages = max(1, (total_filtered + page_size - 1) // page_size)
        current_page = min(requested_page, total_pages)
        offset = (current_page - 1) * page_size
        sources = execute_sql(
            db,
            f'''SELECT * FROM trusted_sources{where_clause}
                ORDER BY country, source_name
                LIMIT ? OFFSET ?''',
            [*params, page_size, offset],
        ).fetchall()
        summary = execute_sql(db, '''
            SELECT COUNT(*) AS total,
                   COALESCE(SUM(CASE WHEN is_active = 1 THEN 1 ELSE 0 END), 0) AS active,
                   COALESCE(SUM(CASE WHEN feed_url IS NOT NULL AND feed_url != '' THEN 1 ELSE 0 END), 0) AS rss
            FROM trusted_sources
        ''').fetchone()

    return {
        'sources': sources,
        'summary': summary,
        'total_filtered': total_filtered,
        'page': current_page,
        'total_pages': total_pages,
        'page_size': page_size,
        'search_query': search_query,
        'country_filter': country_filter,
        'topic_filter': topic_filter,
        'status_filter': status_filter,
    }


@app.route('/admin/sources/edit/<int:source_id>', methods=['GET', 'POST'])
def admin_edit_source(source_id):
    if not session.get('admin_logged_in'):
        return redirect(url_for('admin_login'))

    db = db_connect(SOURCE_DATABASE)
    source = execute_sql(db, 'SELECT * FROM trusted_sources WHERE id = ?', (source_id,)).fetchone()
    db.close()

    if request.method == 'POST':
        country = request.form.get('country', '').lower()
        topic = request.form.get('topic', 'Top Stories')
        source_name = request.form.get('source_name', '').strip()
        feed_url = request.form.get('feed_url', '').strip()
        site_url = request.form.get('site_url', '').strip()
        source_type = request.form.get('source_type', 'rss').lower()
        is_active = 1 if request.form.get('is_active') == 'on' else 0

        if not source or country not in COUNTRIES or topic not in TOPICS or not source_name or not (feed_url or site_url):
            return render_template('admin_edit_source.html', source=source, countries=COUNTRIES, topics=TOPICS,
                                   error='Please provide valid data for the source revision.')

        with db_connect(SOURCE_DATABASE) as db:
            execute_sql(db,
                'UPDATE trusted_sources SET country = ?, topic = ?, source_name = ?, feed_url = ?, site_url = ?, source_type = ?, is_active = ? WHERE id = ?',
                (country, topic, source_name, feed_url or None, site_url or None, source_type, is_active, source_id),
            )
            db.commit()
        return redirect(url_for('admin_sources'))

    return render_template('admin_edit_source.html', source=source, countries=COUNTRIES, topics=TOPICS)


@app.route('/admin/sources/toggle/<int:source_id>', methods=['POST'])
def admin_toggle_source(source_id):
    if not session.get('admin_logged_in'):
        return redirect(url_for('admin_login'))
    with db_connect(SOURCE_DATABASE) as db:
        row = execute_sql(db, 'SELECT is_active FROM trusted_sources WHERE id = ?', (source_id,)).fetchone()
        if row:
            execute_sql(db, 'UPDATE trusted_sources SET is_active = ? WHERE id = ?', (0 if row['is_active'] else 1, source_id))
            db.commit()
    return redirect(url_for('admin_sources'))


@app.route('/admin/sources/delete/<int:source_id>', methods=['POST'])
def admin_delete_source(source_id):
    if not session.get('admin_logged_in'):
        return redirect(url_for('admin_login'))
    with db_connect(SOURCE_DATABASE) as db:
        execute_sql(db, 'DELETE FROM trusted_sources WHERE id = ?', (source_id,))
        db.commit()
    return redirect(url_for('admin_sources'))


def requested_page():
    try:
        return max(1, int(request.args.get('page', 1)))
    except (ValueError, TypeError):
        return 1


def page_links(page, pages, **filters):
    def link(number):
        return url_for(request.endpoint, **(request.view_args or {}),
                       **{key: value for key, value in filters.items()
                          if key not in (request.view_args or {})}, page=number)
    numbers = sorted({1, pages, *range(max(1, page - 2), min(pages, page + 2) + 1)})
    items = []
    for number in numbers:
        if items and number - items[-1]['number'] > 1:
            items.append({'number': number - 1, 'label': '…', 'url': None})
        items.append({'number': number, 'label': str(number), 'url': link(number)})
    return {'items': items, 'previous': link(page - 1) if page > 1 else None,
            'next': link(page + 1) if page < pages else None}


def submit_reader_feedback():
    values, errors = {}, {}
    for field, maximum in [('name', 100), ('country', 100), ('comment', 2000)]:
        values[field] = request.form.get(field, '').strip()
        if not values[field] or len(values[field]) > maximum:
            errors[field] = f'Please enter {field} (up to {maximum} characters).'
    email = values['email'] = request.form.get('email', '').strip()
    if len(email) > 254 or not re.fullmatch(r'[^@\s]+@[^@\s]+\.[^@\s]+', email):
        errors['email'] = 'Please enter a valid email address.'
    if not errors:
        db = get_db()
        execute_sql(db, 'INSERT INTO reader_feedback (id, name, comment, country, created_at, source, email) VALUES (?, ?, ?, ?, ?, ?, ?)',
                    (str(uuid.uuid4()), values['name'], values['comment'], values['country'],
                     datetime.now(timezone.utc).isoformat(), 'web', email))
        db.commit()
    return values, errors


@app.route('/', methods=['GET', 'POST'])
def index():
    country = g.public_country
    topic = request.args.get('topic', 'Top Stories')
    if topic not in TOPICS:
        topic = 'Top Stories'
    return render_edition(country, topic, g.public_language)


@app.route('/news/<country>/<topic_slug>', methods=['GET', 'POST'])
@app.route('/news/<country>/<topic_slug>/<subcategory_slug>', methods=['GET', 'POST'])
def edition(country, topic_slug, subcategory_slug=None):
    country = country.lower()
    topic = SLUG_TOPICS.get(topic_slug.lower())
    if country not in COUNTRIES or not topic:
        abort(404)
    return render_edition(country, topic, g.public_language, subcategory_slug)


@app.before_request
def public_language_preference():
    if request.endpoint not in {'index', 'edition', 'search', 'information_page', 'public_feedback', 'contact', 'shared_story', 'ads.advertise'}:
        return
    country = (request.view_args or {}).get('country') or (
        request.args.get('country') if request.endpoint == 'index' else None
    ) or session.get('public_country', 'tanzania')
    country = country.lower()
    if country not in COUNTRIES:
        country = 'tanzania'
    language = resolve_language(
        country, request.args.get('language', session.get('public_language', 'Original'))
    ) or 'Original'
    g.public_country, g.public_language = country, language
    if request.args.get('language') is not None:
        session['public_language'] = language
    if country != session.get('public_country'):
        session['public_country'] = country


def public_language_links(country, endpoint, params):
    original = PUBLIC_SITE_URL + url_for(endpoint, **{**params, 'language': 'Original'})
    has_service = bool(os.environ.get('GOOGLE_TRANSLATE_API_KEY', '').strip())
    return {
        choice: (google_website_url(original, choice)
                 if not has_service and choice != 'Original'
                 else url_for(endpoint, **{**params, 'language': choice}))
        for choice in ['Original', *COUNTRY_LANGUAGES[country]]
    }, original


def localize_public_page(html, language, original_url):
    try:
        return translate_page(html, language)
    except TranslationUnavailable as exc:
        app.logger.warning('Public translation unavailable: %s', exc)
        notice = render_template('_translation_notice.html', language=language,
                                 google_url=google_website_url(original_url, language))
        return re.sub(r'<main\b[^>]*>', lambda match: match[0] + notice, html, count=1)


def render_public_page(template, **context):
    params = {**request.args.to_dict(), **(request.view_args or {})}
    links, original = public_language_links(g.public_country, request.endpoint, params)
    html = render_template(template, language=g.public_language, language_urls=links, **context)
    return localize_public_page(html, g.public_language, original)


def render_edition(country, topic, language='Original', subcategory_slug=None):
    language = resolve_language(country, language) or 'Original'
    query = request.args.get('q', '').strip()[:200]
    with newsroom.db() as db:
        children = newsroom.taxonomy.children(db, topic) if topic != 'Top Stories' else []
    selected = next((row for row in children if row['slug'] == subcategory_slug), None)
    if subcategory_slug and not selected:
        abort(404)
    label_language = 'sw' if language == 'Kiswahili' else 'en'
    labels = localized_labels(language)
    heading = selected[label_language] if selected else labels[topic]
    page_size = 9
    articles, total, page, pages, latest = newsroom.public_article_page(
        country, topic, requested_page(), query, per_page=page_size,
        subcategory=selected['id'] if selected else None)
    updated = east_africa_time(latest) if latest else None
    values = {field: '' for field in ('name', 'country', 'email', 'comment')}
    errors = {}
    if request.method == 'POST':
        values, errors = submit_reader_feedback()
        if request.accept_mimetypes.best == 'application/json':
            return jsonify(ok=not errors, errors=errors), 400 if errors else 200
        if not errors:
            session['home_feedback_received'] = True
            return redirect(url_for(request.endpoint, **{**request.args.to_dict(),
                            **(request.view_args or {})}) + '#reader-feedback', code=303)
    received = session.pop('home_feedback_received', False) if request.method == 'GET' else False
    pagination = page_links(page, pages, country=country, topic=topic, language=language, q=query)
    language_urls, original_url = public_language_links(
        country, 'edition', {'country': country, 'topic_slug': TOPIC_SLUGS[topic], 'subcategory_slug': subcategory_slug, 'page': page, 'q': query})
    country_name = COUNTRIES[country]['name']
    canonical_path = '/' if country == 'tanzania' and topic == 'Top Stories' else f'/news/{country}/{TOPIC_SLUGS[topic]}'
    if selected:
        canonical_path += '/' + selected['slug']
    if page > 1:
        canonical_path += f'?page={page}'
    seo_title = ('Unganishwa | East Africa News and Daily Briefings' if canonical_path == '/'
                 else f'{heading} · {country_name} | Unganishwa')
    seo_description = (f'Latest {topic.lower()} news from {country_name}, curated from trusted East African publishers. '
                       'Read a clear daily briefing and visit the original sources.')
    item_list = {'@context': 'https://schema.org', '@type': 'ItemList',
                 'name': f'{country_name} {topic} news',
                 'itemListElement': [
                     {'@type': 'ListItem', 'position': position, 'name': article['title'], 'url': article['link']}
                     for position, article in enumerate(articles, start=(page - 1) * page_size + 1)
                     if article.get('link') and article['link'] != '#']}
    html = render_template('index.html', articles=articles, headline_ads=headline_ads, country=country,
                           total=total, page=page, pages=pages, pagination=pagination, query=query,
                           language_urls=language_urls,
                           values=values, errors=errors, received=received,
                           country_info=COUNTRIES[country], countries=COUNTRIES,
                           topics=TOPICS, topic=topic, language=language, topic_labels=labels,
                           topic_heading=heading, subcategories=children, subcategory_slug=subcategory_slug,
                           label_language=label_language,
                           interests=['Top Stories', 'Business', 'Technology'],
                           updated=updated, topic_slugs=TOPIC_SLUGS,
                           seo_title=seo_title, seo_description=seo_description,
                           canonical_url=f'{PUBLIC_SITE_URL}{canonical_path}', structured_data=item_list)
    return localize_public_page(html, language, original_url), 400 if errors else 200


#Search function
@app.get('/story/<article_id>')
def shared_story(article_id):
    if not re.fullmatch(r'[0-9a-f]{64}', article_id):
        abort(404)
    article, related = newsroom.public_shared_story(article_id)
    if not article:
        abort(404)
    try:
        studio.record_visit(article_id, request.args,
                            getattr(g, 'new_visitor_id', None) or request.cookies.get('unganishwa_visitor'))
    except Exception:
        app.logger.warning('Studio attribution could not be recorded', exc_info=True)
    g.public_country = article['country']
    g.public_language = resolve_language(g.public_country, request.args.get('language', session.get('public_language'))) or 'Original'
    canonical = PUBLIC_SITE_URL + url_for('shared_story', article_id=article_id)
    return render_public_page('shared_story.html', article=article, related=related,
                              country_info=COUNTRIES[article['country']],
                              topic_slug=TOPIC_SLUGS.get(article['topic'], 'top-stories'),
                              canonical_url=canonical, seo_title=f"{article['title']} | Unganishwa",
                              seo_description=article['social_summary'][:160])


@app.route('/search')
def search():
    query = request.args.get('q', '').strip()
    articles, total, page, pages, _ = newsroom.public_article_page(None, 'Top Stories', requested_page(), query[:200])
    pagination = page_links(page, pages, q=query[:200])
    return render_public_page('search_results.html', articles=articles, query=query, total=total, page=page, pages=pages, pagination=pagination,
                           countries=COUNTRIES, topics=TOPICS,
                           seo_title=f'Search results for {query} | Unganishwa' if query else 'Search | Unganishwa',
                           seo_description='Search trusted East African news sources on Unganishwa.',
                           canonical_url=f'{PUBLIC_SITE_URL}/search', robots_meta='noindex,follow')


@app.route('/ads.txt')
def ads_txt():
    publisher_id = GOOGLE_ADS_CLIENT.removeprefix('ca-')
    return Response(f'google.com, {publisher_id}, DIRECT, f08c47fec0942fa0\n', mimetype='text/plain')


@app.route('/robots.txt')
def robots_txt():
    body = (f'User-agent: *\nAllow: /\nDisallow: /admin/\nDisallow: /analytics\n'
            f'Sitemap: {PUBLIC_SITE_URL}/sitemap.xml\n')
    return Response(body, mimetype='text/plain')


@app.route('/sitemap.xml')
def sitemap_xml():
    paths = ['/', '/advertise', '/travel']
    paths.extend(f'/news/{country}/{TOPIC_SLUGS[topic]}' for country in COUNTRIES for topic in TOPICS
                 if not (country == 'tanzania' and topic == 'Top Stories'))
    paths.extend(f'/{slug}' for slug in INFO_PAGES)
    urls = ''.join(f'<url><loc>{PUBLIC_SITE_URL}{path}</loc></url>' for path in paths)
    return Response(f'<?xml version="1.0" encoding="UTF-8"?><urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">{urls}</urlset>', mimetype='application/xml')


TOURS = json.loads(Path(__file__).with_name('travel.json').read_text(encoding='utf-8'))
TOUR_STATES = ('New', 'Contacted', 'Booked', 'Closed')


@app.route('/travel', methods=['GET', 'POST'])
def travel():
    request.max_content_length = 16384
    fields = {'name': 100, 'country': 100, 'email': 254, 'phone': 30, 'package': 40,
              'travellers': 9, 'travel_dates': 100, 'budget': 60, 'whatsapp': 30}
    values = {key: request.form.get(key, '').strip() for key in fields}
    error = None
    token = session.setdefault('tour_token', secrets.token_hex(24))
    if request.method == 'POST':
        if not secrets.compare_digest(token.encode(), request.form.get('token', '').encode()):
            error = 'Your form expired. Check your details and send again.'
        elif any((not values[k] and k != "budget") or len(values[k]) > limit or '\x00' in values[k] for k, limit in fields.items()) or values['package'] not in TOURS:
            error = 'Choose a trip and fill in all required fields.'
        elif not re.fullmatch(r'[^@\s]+@[^@\s]+\.[^@\s]+', values['email']):
            error = 'Enter a valid email address.'
        elif not re.fullmatch(r'[1-9][0-9]*', values['travellers']):
            error = 'Enter a whole number of travellers, starting at 1.'
        elif any(not re.fullmatch(r'\+?[0-9() .-]+', number) or not 7 <= len(re.findall('[0-9]', number)) <= 15
                 for number in (values['phone'], values['whatsapp'])):
            error = 'Check both phone and WhatsApp numbers. Include the country code and use 7 to 15 digits.'
        else:
            db = get_db()
            execute_sql(db, """INSERT INTO tour_enquiries
                (id, created_at, name, country, email, phone, package, travellers, travel_dates, budget, whatsapp)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT (id) DO NOTHING""",
                (hashlib.sha256(token.encode()).hexdigest(), datetime.now(timezone.utc).isoformat(),
                 values['name'], values['country'], values['email'], values['phone'], values['package'],
                 int(values['travellers']), values['travel_dates'], values['budget'], values['whatsapp']))
            db.commit()
            session.pop('tour_token')
            session['tour_received'] = True
            return redirect(url_for('travel', _anchor='enquire'), code=303)
    return render_template('travel.html', tours=TOURS, values=values, error=error, token=token,
                           received=session.pop('tour_received', False) and not error,
                           seo_title='Tanzania safaris, Kilimanjaro & Zanzibar | Unganishwa Travel'), 400 if error else 200


@app.template_global()
def new_tours():
    return execute_sql(get_db(), "SELECT COUNT(*) AS n FROM tour_enquiries WHERE status='New'").fetchone()['n']


@app.route('/admin/tourism', methods=['GET', 'POST'])
def tourism():
    db = get_db()
    if request.method == 'POST':
        state = request.form.get('status')
        if state not in TOUR_STATES:
            abort(400)
        execute_sql(db, 'UPDATE tour_enquiries SET status=? WHERE id=?', (state, request.form.get('id')))
        db.commit()
        return redirect(request.full_path, code=303)
    state = request.args.get('status', '')
    page = min(1000000, max(1, request.args.get('page', 1, type=int)))
    where = ' WHERE status=?' if state in TOUR_STATES else ''
    rows = execute_sql(db, 'SELECT * FROM tour_enquiries' + where +
                       ' ORDER BY created_at DESC LIMIT 21 OFFSET ?', ([state] if where else []) + [20*(page-1)]).fetchall()
    return render_template('tourism.html', rows=rows[:20], more=len(rows)>20, page=page,
                           states=TOUR_STATES, state=state, tours=TOURS)


@app.route('/about')
@app.route('/privacy')
@app.route('/terms')
@app.route('/editorial-policy')
@app.route('/corrections')
def information_page():
    slug = request.path.strip('/')
    page = INFO_PAGES[slug]
    return render_public_page('info_page.html', page=page, seo_title=f"{page['title']} | Unganishwa",
                           seo_description=page['intro'], canonical_url=f'{PUBLIC_SITE_URL}/{slug}')


@app.route('/feedback', methods=['GET', 'POST'])
@app.route('/contact', methods=['GET', 'POST'], endpoint='contact')
def public_feedback():
    is_contact = request.endpoint == 'contact'
    values = {field: '' for field in ('name', 'country', 'email', 'comment')}
    errors = {}
    if request.method == 'POST':
        values, errors = submit_reader_feedback()
        if not errors:
            session['feedback_received'] = True
            return redirect(url_for(request.endpoint), code=303)
    received = session.pop('feedback_received', False) if request.method == 'GET' else False
    return render_public_page('feedback.html', values=values, errors=errors, received=received,
                           contact_page=INFO_PAGES['contact'] if is_contact else None,
                           seo_title='Contact Unganishwa' if is_contact else 'Share your feedback | Unganishwa'), 400 if errors else 200


@app.template_global()
def has_new_reader_feedback():
    user = newsroom.current_user()
    if not user or user['role'] != 'admin':
        return False
    row = execute_sql(get_db(), '''
        SELECT 1 AS unread FROM reader_feedback
        WHERE created_at > COALESCE(
            (SELECT last_seen FROM reader_feedback_seen WHERE admin_id = ?), '')
        LIMIT 1
    ''', (user['id'],)).fetchone()
    return row is not None


@app.route('/admin/feedback')
def admin_feedback():
    term = request.args.get('q', '').strip()[:200]
    try:
        page = max(1, int(request.args.get('page', 1)))
    except ValueError:
        page = 1
    where = ''
    params = []
    if term:
        where = ' WHERE LOWER(name) LIKE ? OR LOWER(country) LIKE ? OR LOWER(comment) LIKE ? OR LOWER(email) LIKE ?'
        params = ['%' + term.lower() + '%'] * 4
    db = get_db()
    total = execute_sql(db, 'SELECT COUNT(*) AS count FROM reader_feedback' + where, params).fetchone()['count']
    pages = max(1, (total + 19) // 20)
    page = min(page, pages)
    feedback = execute_sql(db, 'SELECT name, country, email, comment, created_at, source FROM reader_feedback' + where +
                           ' ORDER BY created_at DESC, id DESC LIMIT 20 OFFSET ?',
                           [*params, (page - 1) * 20]).fetchall()
    if not term and page == 1 and feedback:
        execute_sql(db, '''INSERT INTO reader_feedback_seen (admin_id, last_seen)
            VALUES (?, ?) ON CONFLICT (admin_id) DO UPDATE SET last_seen = excluded.last_seen
            WHERE reader_feedback_seen.last_seen < excluded.last_seen''',
                    (newsroom.current_user()['id'], feedback[0]['created_at']))
        db.commit()
    return render_template('admin_feedback.html', feedback=feedback, total=total,
                           page=page, pages=pages, q=term)


def audience_summary(db, today):
    rows = execute_sql(db, 'SELECT region, visits, visitors FROM portal_stats ORDER BY visits DESC, region').fetchall()
    traffic = execute_sql(db, '''
        SELECT COALESCE(SUM(page_views), 0) AS page_views
        FROM traffic_daily
    ''').fetchone()
    daily_traffic = execute_sql(
        db,
        'SELECT COUNT(DISTINCT visitor_hash) AS unique_visitors FROM visitor_country_browsers WHERE day = ?',
        (today.isoformat(),),
    ).fetchone()
    total_visits = traffic['page_views']
    total_visitors = execute_sql(db, 'SELECT COUNT(*) AS count FROM anonymous_visitors').fetchone()['count']
    return dict(stats=rows, total_visits=total_visits, total_visitors=total_visitors,
                daily_unique_visitors=daily_traffic['unique_visitors'],
                leader=rows[0] if rows and rows[0]['visits'] else None)


@app.route('/admin/dashboard')
def admin_dashboard():
    user = newsroom.current_user()
    now = datetime.now(timezone.utc)
    start = now.astimezone(newsroom.timezone).replace(hour=0, minute=0, second=0, microsecond=0)
    scope, params = newsroom.article_scope(user)
    with newsroom.db() as db:
        queue = newsroom.sql(db, f'''
            SELECT COUNT(CASE WHEN status = 'uncategorized' THEN 1 END) AS needs_review,
                COUNT(CASE WHEN status = 'published' AND published_at >= ? AND published_at < ?
                      THEN 1 END) AS published_today
            FROM newsroom_articles WHERE status IN ('uncategorized', 'published'){scope}
        ''', [start.astimezone(timezone.utc).isoformat(),
              (start + timedelta(days=1)).astimezone(timezone.utc).isoformat(), *params]).fetchone()
    if user['role'] != 'admin':
        return render_template('admin_dashboard.html', queue=queue)

    db = get_db()
    today = now.date()
    dates = [today - timedelta(days=offset) for offset in range(6, -1, -1)]
    totals = {row['day']: row['page_views'] for row in execute_sql(db, '''
        SELECT day, page_views FROM traffic_daily WHERE day BETWEEN ? AND ?
    ''', (dates[0].isoformat(), today.isoformat())).fetchall()}
    trend = [(day, totals.get(day.isoformat(), 0)) for day in dates]
    country_names = {country['code']: country['name'] for country in COUNTRIES.values()}
    country_views = {}
    for row in execute_sql(db, '''
        SELECT day, country_code, page_views FROM visitor_country_daily
        WHERE day BETWEEN ? AND ? AND page_views > 0
        ORDER BY day, page_views DESC, country_code
    ''', (dates[0].isoformat(), today.isoformat())).fetchall():
        name = country_names.get(row['country_code'], row['country_code'])
        country_views.setdefault(row['day'], []).append((name, row['page_views']))
    tick_step = max(1, (max(views for _, views in trend) + 3) // 4)
    chart_ticks = list(range(4 * tick_step, -1, -tick_step))
    summary = audience_summary(db, today)
    visits_by_edition = {row['region']: row['visits'] for row in summary['stats']}
    editions = sorted(((country['name'], visits_by_edition.get(key, 0))
                       for key, country in COUNTRIES.items()), key=lambda edition: (-edition[1], edition[0]))
    feedback = execute_sql(db, '''
        SELECT comment, created_at FROM reader_feedback ORDER BY created_at DESC, id DESC LIMIT 3
    ''').fetchall()
    unread = execute_sql(db, '''
        SELECT COUNT(*) AS count FROM reader_feedback
        WHERE created_at > COALESCE(
            (SELECT last_seen FROM reader_feedback_seen WHERE admin_id = ?), '')
    ''', (user['id'],)).fetchone()['count']
    return render_template('admin_dashboard.html', queue=queue, countries=COUNTRIES,
                           trend=trend, chart_ticks=chart_ticks, editions=editions,
                           country_views=country_views,
                           feedback=feedback, unread=unread, **summary)


@app.route('/analytics')
def analytics():
    summary = audience_summary(get_db(), datetime.now(timezone.utc).date())
    origin_rows = execute_sql(get_db(), '''SELECT d.country_code, SUM(d.page_views) AS visits,
        (SELECT COUNT(DISTINCT b.visitor_hash) FROM visitor_country_browsers b
         WHERE b.country_code = d.country_code) AS visitors
        FROM visitor_country_daily d GROUP BY d.country_code ORDER BY visits DESC''').fetchall()
    origin_names = {info['code']: info['name'] for info in COUNTRIES.values()}
    origin_names['Unknown'] = 'Diaspora'
    return render_template('analytics.html', origin_rows=origin_rows, origin_names=origin_names,
                           geo_configured=bool(os.environ.get('GEOIP_DATABASE_PATH') or
                               (os.environ.get('GEO_COUNTRY_HEADER') and os.environ.get('GEO_TRUSTED_PROXY_CIDRS'))),
                           countries=COUNTRIES, **summary)


def normalize_article(article):
    cleaned = article.copy()
    cleaned['title'] = (cleaned.get('title') or 'Untitled story').strip()
    cleaned['summary'] = (cleaned.get('summary') or 'Read the full report from the original source.').strip()
    cleaned['source'] = (cleaned.get('source') or 'Source').strip()
    cleaned['link'] = cleaned.get('link') or '#'
    cleaned['published'] = cleaned.get('published') or 'Recently'
    return cleaned


def fetch_html(url):
    payload, _, _ = download(url)
    return payload.decode('utf-8', errors='replace')


def extract_html_articles(site_url, source_name, country, feed_topic):
    html = fetch_html(site_url)
    if not html:
        return []
    candidates = []
    seen = set()
    soup = BeautifulSoup(html, 'html.parser')
    for node in soup.select('script, style, noscript, template, nav, footer, form'):
        node.decompose()

    for link in soup.select('article a, h2 a, h3 a, .story a, .headline a, .item a, .news-item a, a:has(> article)'):
        href = link.get('href') or ''
        heading = link.select_one('h2, h3')
        text = (link.get('aria-label') or ' '.join((heading or link).stripped_strings)).strip()
        if not href or len(text) < 20 or len(text) > 180:
            continue
        full_url = urljoin(site_url, href)
        if full_url in seen:
            continue
        seen.add(full_url)
        # Stay inside this story card; ancestor-wide text mixes unrelated stories
        # and can include page CSS before truncation.
        card = link.select_one('article') or link.find_parent('article') or link.find_parent(['li', 'div', 'section'])
        summary = ''
        if card:
            excerpt = card.select_one('.elementor-post__excerpt, .entry-summary, .excerpt, .summary, .description')
            nodes = [excerpt] if excerpt else card.select('p')
            summary = ' '.join(' '.join(node.stripped_strings) for node in nodes)
        summary = ' '.join(summary.split())
        if not summary or summary == text:
            summary = 'Read the full report from the original source.'
        candidates.append({
            'title': text,
            'summary': summary[:220],
            'source': source_name,
            'country': country,
            'topic': feed_topic,
            'link': full_url,
            'published': 'Recently',
        })
    return deduplicate_articles(candidates[:8])


def load_articles(country, topic):
    return newsroom.public_articles(country, topic)


def collect_news_source(source):
    articles = []
    if source['feed_url']:
        try:
            payload, _, _ = download(source['feed_url'])
            articles = feed_articles(payload, source)
        except (requests.RequestException, OSError, ValueError):
            if not source['site_url']:
                raise
    if not articles and source['site_url']:
        articles = extract_html_articles(source['site_url'], source['source_name'], source['country'], 'Uncategorized')
    return newsroom.ingest(source, articles)


newsroom = Newsroom(app, db_connect, execute_sql, SOURCE_DATABASE, COUNTRIES, TOPICS,
                    ADMIN_USERNAME, ADMIN_PASSWORD_HASH, postgres=bool(DATABASE_URL))
newsroom.collect_source = collect_news_source
register_sports(app, newsroom, EAST_AFRICA_TIME)
websub = WebSub(app, newsroom, PUBLIC_SITE_URL)
studio = Studio(app, newsroom, PUBLIC_SITE_URL)


headline_ads = register_ads(app, get_db, execute_sql, COUNTRIES, EAST_AFRICA_TIME,
                               render_public_page)
register_api(app, COUNTRIES, TOPICS, load_articles, deduplicate_articles,
             API_CORS_ORIGIN, get_db, execute_sql, DATABASE,
             taxonomy=newsroom.taxonomy.taxonomy, article_page=newsroom.public_article_page)


if __name__ == '__main__':
    init_analytics()
    app.run(debug=True)
