"""Direct campaigns for the headline placement."""
from datetime import date, datetime, timedelta
from io import BytesIO
import secrets
from urllib.parse import urlsplit

from visitor_geo import visitor_country
from ad_requests import register_requests
from flask import Blueprint, Response, abort, redirect, render_template, request, session, url_for
from PIL import Image, ImageOps


def banner(upload):
    if not upload:
        return None
    try:
        with Image.open(upload.stream, formats=['PNG', 'JPEG', 'WEBP']) as image:
            if image.width * image.height > 12000000 or image.width > 6000 or image.height > 6000:
                raise ValueError
            image = ImageOps.exif_transpose(image)
            image.thumbnail((1940, 600))
            output = BytesIO()
            image.save(output, 'WEBP', quality=88)
            return output.getvalue()
    except (OSError, ValueError, Image.DecompressionBombError, SyntaxError):
        raise ValueError('Use a valid JPG, PNG or WebP up to 12 megapixels and 6000 px per side.') from None


def register_ads(app, get_db, execute, countries, zone, public_page):
    ads = Blueprint('ads', __name__)

    def sql(query, args=()):
        return execute(get_db(), query, args)

    with app.app_context():
        sql("""CREATE TABLE IF NOT EXISTS ad_campaigns (
            id TEXT PRIMARY KEY, name TEXT NOT NULL, advertiser TEXT NOT NULL,
            destination TEXT NOT NULL, country TEXT NOT NULL, starts TEXT NOT NULL,
            ends TEXT NOT NULL, amount BIGINT NOT NULL, paid INTEGER NOT NULL,
            paused INTEGER NOT NULL, desktop BYTEA NOT NULL, mobile BYTEA,
            impressions BIGINT NOT NULL DEFAULT 0, clicks BIGINT NOT NULL DEFAULT 0)""")
        sql("""CREATE TABLE IF NOT EXISTS ad_click_countries (
            campaign_id TEXT REFERENCES ad_campaigns(id) ON DELETE CASCADE,
            country_code TEXT NOT NULL, clicks BIGINT NOT NULL,
            PRIMARY KEY (campaign_id, country_code))""")
        sql("""CREATE TABLE IF NOT EXISTS ad_rotation (
            id INTEGER PRIMARY KEY, seconds INTEGER NOT NULL, autoplay INTEGER NOT NULL,
            dots INTEGER NOT NULL, hover INTEGER NOT NULL, random_first INTEGER NOT NULL)""")
        sql("""INSERT INTO ad_rotation (id, seconds, autoplay, dots, hover, random_first)
               VALUES (1,5,1,1,1,1) ON CONFLICT(id) DO NOTHING""")
        register_requests(ads, get_db, sql, countries, zone, public_page)
        get_db().commit()

    def today():
        return datetime.now(zone).date().isoformat()

    active = 'paused=0 AND starts<=? AND ends>=?'

    def settings():
        return dict(sql('SELECT * FROM ad_rotation WHERE id=1').fetchone())

    @ads.post('/admin/ads/rotation')
    def rotation():
        seconds = request.form.get('seconds', type=int)
        if seconds is None or not 3 <= seconds <= 300:
            abort(400, 'Choose a rotation interval from 3 to 300 seconds.')
        flags = tuple(int(field in request.form) for field in ('autoplay', 'dots', 'hover', 'random_first'))
        sql("""UPDATE ad_rotation SET seconds=?, autoplay=?, dots=?, hover=?, random_first=?
               WHERE id=1""", (seconds, *flags))
        get_db().commit()
        return redirect(url_for('ads.dashboard', saved='rotation'))

    def headline_ads(country):
        options = settings()
        day = today()
        rows = sql(f"""SELECT id,name,ends,mobile IS NOT NULL AS has_mobile FROM ad_campaigns
            WHERE {active} AND country IN ('all', ?) ORDER BY starts, id""",
                   (day, day, country)).fetchall()
        slides = []
        for row in rows:
            midnight = datetime.fromisoformat(row['ends']).replace(tzinfo=zone)
            slides.append(dict(row, expires=int(midnight.timestamp() + 86400) * 1000))
        if options['random_first'] and slides:
            start = secrets.randbelow(len(slides))
            slides = slides[start:] + slides[:start]
        return slides, options

    @ads.get('/admin/ads')
    def dashboard():
        rows = sql("""SELECT a.id,name,advertiser,country,starts,ends,amount,paid,paused,
                   impressions,a.clicks,c.country_code,c.clicks AS country_clicks
                   FROM ad_campaigns a LEFT JOIN ad_click_countries c ON c.campaign_id=a.id
                   ORDER BY starts DESC, name, a.id, c.clicks DESC, c.country_code""").fetchall()
        day = today()
        try:
            import pycountry
        except ImportError:
            names = {}
        else:
            names = {country.alpha_2: country.name for country in pycountry.countries}
        names.update({item['code']: item['name'] for item in countries.values()})
        names.update({f"edition:{item['code']}": f"{item['name']} (edition)"
                      for item in countries.values()})
        campaigns = []
        for row in rows:
            if not campaigns or campaigns[-1]['id'] != row['id']:
                status = ('Expired' if row['ends'] < day else 'Paused' if row['paused']
                          else 'Scheduled' if row['starts'] > day else 'Active')
                campaigns.append(dict(row, status=status, origins=[], historical=row['clicks']))
            code = row['country_code']
            if code:
                campaigns[-1]['origins'].append((code, names.get(code, code), row['country_clicks']))
                campaigns[-1]['historical'] -= row['country_clicks']
        return render_template('ads.html', campaigns=campaigns, countries=countries, rotation=settings())

    @ads.route('/admin/ads/new', methods=['GET', 'POST'])
    @ads.route('/admin/ads/<key>/edit', methods=['GET', 'POST'])
    def edit(key=None):
        old = None
        enquiry = None
        defaults = {'starts': today(), 'amount': 0}
        ref = request.args.get('ref') if not key else None
        if ref:
            enquiry = sql('SELECT * FROM ad_requests WHERE id=?', (ref,)).fetchone()
            if not enquiry:
                abort(404)
            if enquiry['campaign_id']:
                return redirect(url_for('ads.edit', key=enquiry['campaign_id']))
            if enquiry['status'] != 'Approved':
                abort(409)
            defaults.update(name=enquiry['company'], advertiser=enquiry['company'],
                            country=enquiry['country'], paused=True, amount='',
                            ends=(date.fromisoformat(today()) + timedelta(days=enquiry['duration']-1)).isoformat())
        if key:
            old = sql("""SELECT name,advertiser,destination,country,starts,ends,amount,paid,
                       paused,mobile IS NOT NULL AS has_mobile FROM ad_campaigns WHERE id=?""",
                      (key,)).fetchone()
            if not old:
                abort(404)
        error = None
        if request.method == 'POST':
            form = request.form
            try:
                name, advertiser, link = (form.get(k, '').strip() for k in ('name','advertiser','destination'))
                if not name or not advertiser or max(len(name), len(advertiser)) > 120:
                    raise ValueError('Enter a campaign and advertiser up to 120 characters each.')
                try:
                    parsed = urlsplit(link)
                    if (parsed.scheme not in ('https','http') or not parsed.hostname or parsed.username
                            or len(link) > 2048 or chr(92) in link or any(c.isspace() for c in link)):
                        raise ValueError
                    parsed.port
                except ValueError:
                    raise ValueError('Enter a valid HTTP or HTTPS destination.')
                country = form.get('country')
                if country != 'all' and country not in countries:
                    raise ValueError('Choose a valid edition.')
                starts, ends = (date.fromisoformat(form[k]).isoformat() for k in ('starts','ends'))
                if ends < starts:
                    raise ValueError('End date must be on or after the start date.')
                amount = form.get('amount', '')
                if not amount.isascii() or not amount.isdigit() or len(amount) > 14:
                    raise ValueError('Enter a non-negative whole amount in TZS, up to 14 digits.')
                desktop, mobile = (banner(request.files.get(k)) for k in ('desktop','mobile'))
                values = (name, advertiser, link, country, starts, ends, int(amount),
                          int('paid' in form), int('paused' in form), desktop, mobile)
                if key:
                    sql("""UPDATE ad_campaigns SET name=?, advertiser=?, destination=?, country=?,
                        starts=?, ends=?, amount=?, paid=?, paused=?, desktop=COALESCE(?,desktop),
                        mobile=COALESCE(?,mobile) WHERE id=?""", values + (key,))
                else:
                    if not desktop:
                        raise ValueError('Upload a desktop banner.')
                    campaign_id = secrets.token_hex(16)
                    sql("""INSERT INTO ad_campaigns (name,advertiser,destination,country,starts,
                        ends,amount,paid,paused,desktop,mobile,id) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
                        values + (campaign_id,))
                    if ref and not sql("""UPDATE ad_requests SET campaign_id=?, status='Converted'
                            WHERE id=? AND status='Approved' AND campaign_id IS NULL""",
                            (campaign_id, ref)).rowcount:
                        get_db().rollback()
                        abort(409)
                get_db().commit()
                return redirect(url_for('ads.dashboard'))
            except ValueError as exc:
                error = str(exc)
        return render_template('ad_edit.html', key=key, old=old, error=error, countries=countries,
                               enquiry=enquiry, data=request.form if error else old or defaults)

    @ads.post('/admin/ads/<key>/toggle')
    def toggle(key):
        sql('UPDATE ad_campaigns SET paused=1-paused WHERE id=?', (key,))
        get_db().commit()
        return redirect(url_for('ads.dashboard'))

    @ads.get('/campaign/<key>/<size>.webp')
    def image(key, size):
        if size not in ('desktop', 'mobile'):
            abort(404)
        row = sql(f'SELECT {size} AS asset FROM ad_campaigns WHERE id=?', (key,)).fetchone()
        if not row or not row['asset']:
            abort(404)
        return Response(bytes(row['asset']), mimetype='image/webp', headers={'Cache-Control':'no-cache'})

    @ads.post('/campaign/<key>/view')
    def view(key):
        day = today()
        sql(f'UPDATE ad_campaigns SET impressions=impressions+1 WHERE id=? AND {active}', (key, day, day))
        get_db().commit()
        return '', 204

    @ads.get('/campaign/<key>/go')
    def click(key):
        day = today()
        row = sql(f'SELECT destination, country FROM ad_campaigns WHERE id=? AND {active}', (key, day, day)).fetchone()
        if not row:
            abort(404)
        if request.method == 'GET':
            origin = visitor_country(request, bundled=True)
            edition = request.args.get('edition', session.get('public_country'))
            if origin == 'Unknown' and edition in countries and row['country'] in ('all', edition):
                origin = 'edition:' + countries[edition]['code']
            sql('UPDATE ad_campaigns SET clicks=clicks+1 WHERE id=?', (key,))
            sql("""INSERT INTO ad_click_countries (campaign_id, country_code, clicks)
                   VALUES (?, ?, 1) ON CONFLICT (campaign_id, country_code)
                   DO UPDATE SET clicks=ad_click_countries.clicks+1""", (key, origin))
            get_db().commit()
        response = redirect(row['destination'])
        response.cache_control.no_store = True
        return response

    app.register_blueprint(ads)
    return headline_ads
