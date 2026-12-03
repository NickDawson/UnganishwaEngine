"""Rank recent visible stories and cluster likely repeat coverage."""
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
import re
import unicodedata
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit


def canonical_link(link):
    parts = urlsplit(link)
    query = sorted((key, value) for key, value in parse_qsl(parts.query)
                   if not key.lower().startswith('utm_') and key.lower() not in ('fbclid', 'gclid'))
    return urlunsplit(('', parts.netloc.lower().removeprefix('www.'),
                       parts.path.rstrip('/'), urlencode(query), ''))


def words(title):
    folded = unicodedata.normalize('NFKC', title).casefold()
    return set(re.findall(r'\w+', folded)) - {
        'the', 'and', 'for', 'with', 'from', 'after', 'kwa', 'katika', 'kwenye', 'hiyo', 'hili'
    }


def rank(articles, audience=None, topic=None, current=None, collapse=True):
    current = current or datetime.now(timezone.utc)
    clusters = []
    for article in articles:
        timestamp = article['published'].strip()
        known_date = True
        try:
            published = datetime.fromisoformat(timestamp.replace('Z', '+00:00'))
        except (ValueError, OverflowError):
            try:
                published = parsedate_to_datetime(timestamp)
            except (TypeError, ValueError, OverflowError):
                known_date = False
                published = datetime.fromisoformat(article['created_at'])
        age = max(0, (current - published.replace(tzinfo=published.tzinfo or timezone.utc)).total_seconds() / 3600)
        tokens = words(article['title'])
        link = canonical_link(article['link'])
        relevance = 18 * bool(audience and article['country'] == audience) + 10 * bool(topic and article['topic'] == topic)
        entry = dict(article, score=round(65 / (1 + age / 18) + relevance, 1),
                     age=age, known_date=known_date, tokens=tokens, link_key=link)
        for group in clusters:
            first = group[0]
            if link == first['link_key'] or (article['country'] == first['country'] and
                    len(tokens & first['tokens']) >= 4 and
                    len(tokens & first['tokens']) / len(tokens | first['tokens']) >= .72):
                group.append(entry)
                break
        else:
            clusters.append([entry])
    result = []
    for group in clusters:
        lead = max(group, key=lambda row: (row['score'], row['id']))
        publishers = len({row['source'].casefold() for row in group if row['age'] <= 24})
        confirmed = len({row['source'].casefold() for row in group
                         if row['age'] <= 3 and row['known_date']})
        for entry in ([lead] if collapse else group):
            entry['duplicates'] = len(group) - 1
            entry['score'] += min(24, max(0, publishers - 1) * 8)
            entry['signal'] = ('Breaking candidate' if entry['age'] <= 3 and confirmed >= 2 else
                               'Trending' if publishers >= 2 else 'Recent' if entry['age'] <= 24 else 'Archive')
            result.append(entry)
    return sorted(result, key=lambda row: (-row['score'], row['age'], row['id']))
