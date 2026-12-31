"""Server-only credentials shared by Sports Intelligence and its workers."""
from datetime import datetime, timezone
import os
from pathlib import Path
import tempfile

from cryptography.fernet import Fernet, InvalidToken
from flask import abort, flash, redirect, render_template, request, url_for
import requests
from sports_providers import ENV, NAMES, verify


def cipher(room, create=False):
    path = Path(os.getenv('SPORTS_MASTER_KEY_FILE') or
                Path(room.database).parent / '.sports-master.key')
    if create and not path.exists():
        # Publish a complete private file atomically, even across Gunicorn workers.
        with tempfile.NamedTemporaryFile(dir=path.parent, prefix='.sports-key-') as tmp:
            tmp.write(Fernet.generate_key())
            tmp.flush()
            os.fsync(tmp.fileno())
            try:
                os.link(tmp.name, path)
            except FileExistsError:
                pass
    if path.is_symlink() or not path.is_file() or path.stat().st_mode & 0o077:
        raise OSError('Private key file unavailable')
    return Fernet(path.read_bytes().strip())


def check_access(key):
    try:
        response = requests.get('https://v3.football.api-sports.io/status',
                                headers={'x-apisports-key': key}, timeout=(4, 10), allow_redirects=False)
        if response.status_code in (401,403):
            return 'API-Football rejected the key. Check Account → My Access.'
        if response.status_code != 200:
            return 'Could not verify access. Try again later.'
        data = response.json()
        if data.get('errors') or data['response']['subscription']['active'] is not True:
            return 'Check the API key and confirm the subscription is active.'
    except (requests.RequestException, ValueError, KeyError, TypeError, AttributeError):
        return 'Could not verify access. Check connectivity and try again.'
    return None


def register_settings(bp, room):
    sql = room.sql
    with room.db() as db:
        if room.postgres:
            sql(db, 'SELECT pg_advisory_xact_lock(916703)')
        sql(db, """CREATE TABLE IF NOT EXISTS sports_credentials (
            provider TEXT PRIMARY KEY, ciphertext TEXT NOT NULL,
            verified_at TEXT NOT NULL, saved_by TEXT NOT NULL)""")

    def saved(provider='football'):
        with room.db() as db:
            return sql(db, "SELECT * FROM sports_credentials WHERE provider=?", (provider,)).fetchone()

    def key_for(row, provider='football'):
        if not row:
            return os.getenv(ENV[provider], '').strip()
        try:
            return cipher(room).decrypt(row['ciphertext'].encode()).decode('ascii')
        except (InvalidToken, ValueError, OSError):
            # Never silently switch accounts if a saved credential becomes unreadable.
            return ''

    def get_key(provider='football'):
        return key_for(saved(provider), provider)

    @bp.route('/settings', methods=['GET', 'POST'])
    def settings():
        provider = request.form.get('provider','football')
        if provider not in ENV:
            abort(400)
        row = saved(provider)
        key = key_for(row, provider)
        environment = bool(os.getenv(ENV[provider], '').strip())
        if request.method == 'POST':
            action = request.form.get('action')
            if action == 'remove':
                if not row or request.form.get('confirm') != 'yes':
                    abort(400)
                with room.db() as db:
                    sql(db, "DELETE FROM sports_credentials WHERE provider=?", (provider,))
                flash('Saved key removed. ' + ('Server environment key is now in use.' if environment
                                              else 'This provider is disconnected.'), 'sports-ok')
            elif action in ('save', 'test'):
                candidate = request.form.get('api_key', '').strip() if action == 'save' else key
                if not candidate or len(candidate)>256 or not candidate.isascii() or not candidate.isprintable() or ' ' in candidate:
                    error = 'Enter a valid API key without spaces.'
                else:
                    error = check_access(candidate) if provider == "football" else verify(provider, candidate)
                if not error:
                    now = datetime.now(timezone.utc).isoformat()
                    if action == 'save':
                        try:
                            encrypted = cipher(room, create=True).encrypt(candidate.encode()).decode()
                        except (OSError, ValueError):
                            error = 'Cannot save securely. Check the server key file and its permissions.'
                        else:
                            with room.db() as db:
                                sql(db, """INSERT INTO sports_credentials VALUES (?,?,?,?)
                                    ON CONFLICT(provider) DO UPDATE SET ciphertext=excluded.ciphertext,
                                    verified_at=excluded.verified_at,saved_by=excluded.saved_by""",
                                    (provider, encrypted, now, room.current_user()['username']))
                    elif row:
                        with room.db() as db:
                            sql(db, """UPDATE sports_credentials SET verified_at=?
                                WHERE provider=? AND ciphertext=?""", (now, provider, row['ciphertext']))
                if error:
                    flash(error + ' No settings were changed.', 'sports-error')
                else:
                    flash('Connection verified.' + (' New key saved.' if action=='save' else ''), 'sports-ok')
            else:
                abort(400)
            return redirect(url_for('sports.settings'), code=303)
        feeds = []
        for code in ('fd','odds'):
            entry = saved(code)
            feeds.append(dict(code=code, name=NAMES[code], stored=bool(entry),
                              connected=bool(key_for(entry, code))))
        return render_template('sports_settings.html', feeds=feeds, configured=bool(key), stored=bool(row),
                               verified=row['verified_at'] if row else None,
                               saved_by=row['saved_by'] if row else None, environment=environment)

    @bp.after_request
    def private_settings(response):
        if request.endpoint == 'sports.settings':
            response.headers['Cache-Control'] = 'private, no-store'
        return response

    return get_key
