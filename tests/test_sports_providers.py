from datetime import date, timedelta, timezone
from unittest import TestCase
from unittest.mock import Mock, patch

from sports_providers import fixtures, FeedError


def response(status, **payload):
    return Mock(status_code=status, json=Mock(return_value=payload))


class FixtureDates(TestCase):
    day = date(2027, 1, 1)
    zone = timezone(timedelta(hours=3))

    @patch('sports_providers.requests.get')
    def test_split_rejected_range_across_year(self, get):
        match = dict(id=1, utcDate='2026-12-31T21:00:00Z', status='TIMED',
                     competition=dict(id=2021, code='PL', name='Premier League'),
                     area=dict(name='England'), homeTeam=dict(id=3), awayTeam=dict(id=4),
                     score=dict(fullTime=dict(home=None, away=None)))
        get.side_effect = [response(400, message='Invalid range'),
                           response(200, matches=[dict(match,id=2,utcDate='2027-01-01T20:59:00Z')]),
                           response(200, matches=[match, dict(match,id=3,utcDate='2026-12-31T20:59:00Z')])]
        games = fixtures('test-token', self.day, self.zone)
        self.assertEqual({x['fixture']['id'] for x in games}, {1,2})
        self.assertEqual([call.kwargs['params'] for call in get.call_args_list[1:]],
                         [{'dateFrom':'2027-01-01','dateTo':'2027-01-02'},
                          {'dateFrom':'2026-12-31','dateTo':'2027-01-01'}])

    @patch('sports_providers.requests.get')
    def test_safe_diagnostic_and_no_quota_retry(self, get):
        get.return_value = response(400, message='Invalid date for test-token')
        with self.assertRaisesRegex(FeedError, 'Invalid date') as error:
            fixtures('test-token', self.day, self.zone)
        self.assertNotIn('test-token', str(error.exception))
        get.reset_mock()
        get.return_value = response(429)
        with self.assertRaisesRegex(FeedError, 'limit'):
            fixtures('test-token', self.day, self.zone)
        get.assert_called_once()
