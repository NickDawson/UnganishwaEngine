"""Credentials stay in deployment secrets. Remote timeouts require reconciliation."""
from dataclasses import dataclass, field
import hashlib
import json
import os
import re
from uuid import uuid4

import requests

from .content import post_text


DIRECT = ('facebook', 'telegram', 'x', 'whatsapp', 'youtube')


class DeliveryError(Exception):
    def __init__(self, message, state='failed', delay=0):
        super().__init__(message)
        self.state, self.delay = state, delay


@dataclass(frozen=True)
class Account:
    token: str = field(repr=False)
    destination: str
    version: str
    binding: str
    recipient: str = field(default='', repr=False)
    template: str = ''
    locale: str = ''


def configuration(platform, language='en'):
    prefix = f'STUDIO_{platform.upper()}'
    token = os.getenv(prefix + '_TOKEN', '').strip()
    destination = os.getenv(prefix + '_DESTINATION', '').strip()
    version = os.getenv('STUDIO_META_GRAPH_VERSION', '').strip()
    if (platform not in DIRECT or not token or os.getenv(prefix + '_AUTHORIZED') != '1'
            or os.getenv('STUDIO_LIVE_PUBLISHING') != '1'):
        return None
    if platform == 'telegram':
        if not (re.fullmatch(r'-?[0-9]+|@[A-Za-z0-9_]{5,}', destination)
                and re.fullmatch(r'[0-9]+:[A-Za-z0-9_-]+', token)):
            return None
        return Account(token, destination, version, destination)
    if platform == 'youtube':
        if not re.fullmatch(r'UC[A-Za-z0-9_-]{22}', destination):
            return None
        return Account(token, destination, version, destination)
    if not re.fullmatch(r'[0-9]+', destination):
        return None
    if platform in ('facebook', 'whatsapp') and not re.fullmatch(r'v[0-9]+\.[0-9]+', version):
        return None
    if platform == 'whatsapp':
        recipient = os.getenv(prefix + '_RECIPIENT', '').strip()
        template = os.getenv(prefix + '_' + language.upper() + '_TEMPLATE', '').strip()
        locale = os.getenv(prefix + '_' + language.upper() + '_LOCALE', language).strip()
        if (os.getenv(prefix + '_RECIPIENT_OPTED_IN') != '1' or
                not re.fullmatch(r'[1-9][0-9]{7,14}', recipient) or
                not re.fullmatch(r'[a-z0-9_]{1,100}', template) or
                not re.fullmatch(r'[a-z]{2,3}(?:_[A-Z]{2})?', locale)):
            return None
        binding = hashlib.sha256(f'{destination}:{recipient}:{template}:{locale}'.encode()).hexdigest()
        return Account(token, destination, version, binding, recipient, template, locale)
    return Account(token, destination, version, destination)


def deliver(post, copy, link, asset=None):
    platform = post['platform']
    config = configuration(platform, post['language'])
    if not config or config.binding != post['destination']:
        raise DeliveryError('Live publishing is disabled or the approved destination changed.')
    token, destination, version = config.token, config.destination, config.version
    if platform == 'youtube':
        return upload_youtube(config, copy, link, asset)
    body = post_text(copy, link)
    headers = {'Authorization': f'Bearer {token}'}
    if platform == 'telegram':
        url = f'https://api.telegram.org/bot{token}/sendMessage'
        payload = {'chat_id': destination, 'text': body}
        headers = {}
    elif platform == 'facebook':
        url = f'https://graph.facebook.com/{version}/{destination}/feed'
        payload = {'message': post_text(copy, ''), 'link': link}
    elif platform == 'whatsapp':
        url = f'https://graph.facebook.com/{version}/{destination}/messages'
        payload = {
            'messaging_product': 'whatsapp', 'recipient_type': 'individual',
            'to': config.recipient, 'type': 'template',
            'template': {
                'name': config.template, 'language': {'code': config.locale},
                'components': [{'type': 'body', 'parameters': [
                    {'type': 'text', 'text': copy['hook']},
                    {'type': 'text', 'text': link},
                ]}],
            },
        }
    else:
        # Verify the token belongs to the exact account reviewed by the scheduler.
        try:
            identity = requests.get('https://api.x.com/2/users/me', headers=headers,
                                    timeout=(4, 12), allow_redirects=False)
            identity.raise_for_status()
            if str(identity.json()['data']['id']) != destination:
                raise DeliveryError('X authorization belongs to another account.')
        except (requests.RequestException, ValueError, KeyError, TypeError):
            raise DeliveryError('X account identity could not be verified.', 'retry', 120) from None
        url = 'https://api.x.com/2/tweets'
        payload = {'text': body}
    response = send(url, headers, json=payload)
    try:
        data = response.json()
        remote = (data['result']['message_id'] if platform == 'telegram'
                  else data['data']['id'] if platform == 'x'
                  else data['messages'][0]['id'] if platform == 'whatsapp' else data['id'])
        if not isinstance(remote, (str, int)) or isinstance(remote, bool) or not str(remote).strip():
            raise ValueError('Missing remote reference')
        return str(remote)[:150]
    except (ValueError, KeyError, TypeError, IndexError):
        raise DeliveryError('Provider response could not confirm delivery.', 'uncertain') from None


def send(url, headers, *, timeout=20, **kwargs):
    try:
        response = requests.post(url, headers=headers, timeout=(4, timeout), allow_redirects=False, **kwargs)
    except requests.ConnectTimeout:
        raise DeliveryError('Connection timed out before delivery.', 'retry', 60) from None
    except requests.RequestException:
        raise DeliveryError('Delivery result is unknown. Verify it on the platform.', 'uncertain') from None
    if response.status_code == 429:
        delay = response.headers.get('Retry-After', '')
        raise DeliveryError('Platform rate limit reached.', 'retry',
                            min(86400, max(60, int(delay))) if delay.isascii() and delay.isdigit() and len(delay) <= 6 else 120)
    if response.status_code >= 500:
        raise DeliveryError(f'Provider returned HTTP {response.status_code}. Verify delivery.', 'uncertain')
    if not response.ok or response.is_redirect:
        raise DeliveryError(f'Provider declined delivery (HTTP {response.status_code}).')
    return response


def upload_youtube(account, copy, link, asset):
    if not asset:
        raise DeliveryError('Render an MP4 before scheduling a YouTube upload.')
    headers = {'Authorization': f'Bearer {account.token}'}
    try:
        lookup = requests.get('https://www.googleapis.com/youtube/v3/channels', headers=headers,
                              params={'part': 'id', 'mine': 'true'}, timeout=(4, 15), allow_redirects=False)
        lookup.raise_for_status()
        identities = {item['id'] for item in lookup.json()['items']}
    except (requests.RequestException, ValueError, KeyError, TypeError):
        raise DeliveryError('YouTube channel identity could not be verified.', 'retry', 120) from None
    if account.destination not in identities:
        raise DeliveryError('YouTube authorization belongs to another channel.')
    boundary = uuid4().hex
    metadata = json.dumps({
        'snippet': {'title': copy['headline'][:100], 'description': post_text(copy, link)},
        'status': {'privacyStatus': 'public', 'selfDeclaredMadeForKids': False},
    }, ensure_ascii=False).encode()
    data = (f'--{boundary}\r\nContent-Type: application/json; charset=UTF-8\r\n\r\n'.encode()
            + metadata + f'\r\n--{boundary}\r\nContent-Type: video/mp4\r\n\r\n'.encode()
            + asset + f'\r\n--{boundary}--\r\n'.encode())
    headers['Content-Type'] = f'multipart/related; boundary={boundary}'
    response = send('https://www.googleapis.com/upload/youtube/v3/videos', headers, timeout=90,
                    params={'uploadType': 'multipart', 'part': 'snippet,status'}, data=data)
    try:
        result = response.json()
        reference = result['id']
        if not re.fullmatch(r'[A-Za-z0-9_-]{11}', reference):
            raise ValueError('Invalid remote reference')
        if result['status']['privacyStatus'] != 'public':
            raise DeliveryError(f'YouTube accepted {reference} with restricted visibility. Verify in Studio.',
                                'uncertain')
        return reference
    except (ValueError, KeyError, TypeError):
        raise DeliveryError('YouTube did not confirm a public upload. Verify in Studio.', 'uncertain') from None
