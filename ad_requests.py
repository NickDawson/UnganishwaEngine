"""Quote enquiries and admin review for the headline placement."""
from datetime import datetime
import re
import secrets

from flask import abort, redirect, render_template, request, session, url_for

DURATIONS = (7, 14, 30, 60, 90)
FORMATS = ('Desktop and mobile banner', 'Regional advertising', 'Sponsored content enquiry')


def register_requests(ads, get_db, sql, countries, zone, public_page, audience_summary):
    sql("""CREATE TABLE IF NOT EXISTS ad_requests (
        id TEXT PRIMARY KEY, created TEXT NOT NULL, contact TEXT NOT NULL,
        company TEXT NOT NULL, email TEXT NOT NULL, phone TEXT NOT NULL,
        country TEXT NOT NULL, duration INTEGER NOT NULL, format TEXT NOT NULL,
        budget BIGINT, message TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'New',
        campaign_id TEXT UNIQUE REFERENCES ad_campaigns(id))""")
    sql('CREATE INDEX IF NOT EXISTS ad_requests_status ON ad_requests(status)')

    @ads.app_context_processor
    def request_badge():
        def count():
            return sql("SELECT COUNT(*) AS n FROM ad_requests WHERE status='New'").fetchone()['n']
        return {'new_ad_requests': count}

    @ads.route('/advertise', methods=['GET', 'POST'])
    def advertise():
        request.max_content_length = 32768
        error = None
        received = session.pop('quote_received', False)
        token = session.setdefault('quote_token', secrets.token_hex(24))
        fields = {'contact': 100, 'company': 120, 'email': 254, 'phone': 30,
                  'message': 2000, 'country': 60, 'format': 60, 'duration': 3, 'budget': 14}
        data = {key: request.form.get(key, '').strip() for key in fields}
        if request.method == 'POST':
            if not secrets.compare_digest(token.encode(), request.form.get('token', '').encode()):
                error = 'This form expired. Please review your details and submit again.'
            elif any(len(data[k]) > limit or chr(0) in data[k] for k, limit in fields.items()):
                error = 'Please check the length of your entries.'
            elif not data['contact'] or not data['company'] or not data['message']:
                error = 'Enter your name, company and message.'
            elif not re.fullmatch(r'[^@\s]+@[^@\s]+\.[^@\s]+', data['email']):
                error = 'Enter a valid email address.'
            elif data['phone'] and not re.fullmatch(r'[+0-9() .-]{7,30}', data['phone']):
                error = 'Check your phone number, including the country code.'
            elif (data['country'] not in countries and data['country'] != 'all'
                  or data['duration'] not in map(str, DURATIONS) or data['format'] not in FORMATS):
                error = 'Choose an edition, duration and advertising option.'
            elif data['budget'] and not re.fullmatch('[0-9]+', data['budget']):
                error = 'Enter your budget in whole TZS or leave it blank.'
            else:
                sql("""INSERT INTO ad_requests
                    (id,created,contact,company,email,phone,country,duration,format,budget,message)
                    VALUES (?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(id) DO NOTHING""",
                    (token, datetime.now(zone).isoformat(), data['contact'], data['company'],
                     data['email'], data['phone'], data['country'], int(data['duration']),
                     data['format'], int(data['budget']) if data['budget'] else None, data['message']))
                get_db().commit()
                session.pop('quote_token')
                session['quote_received'] = True
                return redirect(url_for('ads.advertise', _anchor='quote'), code=303)
        stats = audience_summary(get_db(), datetime.now(zone).date())
        html = public_page('advertise.html', seo_title='Advertise with us | Unganishwa',
                           stats=stats, countries=countries, durations=DURATIONS, formats=FORMATS,
                           data=data, token=token, error=error, received=received and not error)
        return html, 400 if error else 200, {'Cache-Control': 'private, no-store'}

    @ads.get('/admin/ad-requests')
    def requests_list():
        rows = sql("""SELECT * FROM ad_requests ORDER BY
                   CASE WHEN status='New' THEN 0 ELSE 1 END, created DESC""").fetchall()
        return render_template('ad_requests.html', enquiries=rows, countries=countries)

    @ads.post('/admin/ad-requests/<ref>/status')
    def review(ref):
        status = request.form.get('status')
        if status not in ('Contacted', 'Approved', 'Rejected'):
            abort(400)
        if not sql('UPDATE ad_requests SET status=? WHERE id=? AND campaign_id IS NULL',
                   (status, ref)).rowcount:
            abort(409)
        get_db().commit()
        return redirect(url_for('ads.requests_list', _anchor='request-' + ref))
