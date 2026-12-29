from io import BytesIO
from unittest.mock import patch
from urllib.parse import urlencode

from django.db import OperationalError, connection
from django.test import Client, TestCase, TransactionTestCase, override_settings

from system.checks import check_sources
from weather.models import WeatherData


URL = '/ecowitt'
CONTENT_TYPE = 'application/x-www-form-urlencoded'
ADAPTER = 'weather.adapters.EcowittWeatherAdapter'
PASSKEY = 'SyntheticStationKey'
SOURCE = 'trial-ecowitt'
PAYLOAD = {
    'PASSKEY': PASSKEY, 'stationtype': 'SyntheticStationIdentifier',
    'dateutc': '2026-12-29 03:00:00', 'tempf': '68', 'rainratein': '0',
}


@override_settings(WEATHER_ADAPTER=ADAPTER, WEATHER_SOURCE_ID=SOURCE, ECOWITT_PASSKEY=PASSKEY)
class EcowittReceiverTests(TestCase):
    def setUp(self):
        self.client = Client(enforce_csrf_checks=True)

    def test_accepts_authenticated_partial_upload_and_duplicate(self):
        response = self.client.post(URL, urlencode(PAYLOAD), content_type=CONTENT_TYPE)
        self.assertEqual((response.status_code, response.content), (200, b'success'))
        duplicate = self.client.post(URL, urlencode({**PAYLOAD, 'tempf': '70'}), content_type=CONTENT_TYPE)
        self.assertEqual((duplicate.status_code, duplicate.content), (200, b'success'))
        row = WeatherData.objects.get(source_id=SOURCE)
        self.assertEqual((row.outdoor_temp, row.rain_rate, row.quality), (20, 0, 'partial'))
        self.assertIsNone(row.indoor_temp)
        self.assertIsNone(row.software_type)
        self.assertEqual(self.client.get('/weatherstation/updateweatherstation.php').status_code, 404)

    def test_rejects_invalid_uploads(self):
        form = urlencode(PAYLOAD)
        cases = (
            (URL, '{}', 'application/json', 415),
            (URL, 'x' * 4097, CONTENT_TYPE, 413),
            (URL, '', CONTENT_TYPE, 400),
            (URL, form + '&broken', CONTENT_TYPE, 400),
            (URL, form + '&PASSKEY=other', CONTENT_TYPE, 400),
            (URL, form + '&tempf=70', CONTENT_TYPE, 400),
            (URL, form + '&' + urlencode({f'x{i}': i for i in range(64)}), CONTENT_TYPE, 400),
            (URL, urlencode({**PAYLOAD, 'tempf': 'NaN'}), CONTENT_TYPE, 400),
            (URL, urlencode({**PAYLOAD, 'dateutc': 'invalid'}), CONTENT_TYPE, 400),
            (URL + '?tempf=50', form, CONTENT_TYPE, 400),
            (URL, urlencode({**PAYLOAD, 'PASSKEY': ''}), CONTENT_TYPE, 403),
            (URL, urlencode({**PAYLOAD, 'PASSKEY': 'OtherStationKey'}), CONTENT_TYPE, 403),
        )
        for url, body, content_type, status in cases:
            with self.subTest(status=status, length=len(body)):
                response = self.client.generic('POST', url, body, CONTENT_TYPE=content_type)
                self.assertEqual(response.status_code, status)
                self.assertNotIn(PASSKEY.encode(), response.content)
                self.assertNotIn(PAYLOAD['stationtype'].encode(), response.content)
        response = self.client.get(URL)
        self.assertEqual((response.status_code, response.headers['Allow']), (405, 'POST'))
        self.assertFalse(WeatherData.objects.exists())

    def test_rejects_body_shorter_than_content_length(self):
        # The bytes received form a valid observation, so only the length check can reject it.
        body = urlencode(PAYLOAD).encode()
        response = self.client.generic('POST', URL, **{
            'CONTENT_TYPE': CONTENT_TYPE,
            'CONTENT_LENGTH': str(len(body) + 1),
            'wsgi.input': BytesIO(body),
        })
        self.assertEqual((response.status_code, response.content), (400, b'Invalid observation'))
        self.assertFalse(WeatherData.objects.exists())

    def test_configuration_selects_only_one_weather_protocol(self):
        for adapter in ('', 'weather.adapters.LegacyWeatherAdapter'):
            with self.subTest(adapter=adapter), self.settings(WEATHER_ADAPTER=adapter, ECOWITT_PASSKEY=''):
                self.assertEqual(self.client.post(URL, urlencode(PAYLOAD), content_type=CONTENT_TYPE).status_code, 404)
                self.assertFalse(check_sources(None))
        with self.settings(ECOWITT_PASSKEY=''):
            self.assertEqual([error.id for error in check_sources(None)], ['system.E001'])


@override_settings(WEATHER_ADAPTER=ADAPTER, WEATHER_SOURCE_ID=SOURCE, ECOWITT_PASSKEY=PASSKEY)
class EcowittCommitTests(TransactionTestCase):
    def test_commit_failure_rolls_back_and_omits_request_data_from_error_log(self):
        with patch.object(connection, 'commit', side_effect=OperationalError(PASSKEY)):
            with self.assertLogs('weather.views', level='ERROR') as logs:
                response = self.client.post(URL, urlencode(PAYLOAD), content_type=CONTENT_TYPE)
        self.assertEqual((response.status_code, response.content), (503, b'Storage unavailable'))
        self.assertEqual(logs.output, ['ERROR:weather.views:Ecowitt observation could not be committed.'])
        self.assertFalse(WeatherData.objects.exists())

        response = self.client.post(URL, urlencode(PAYLOAD), content_type=CONTENT_TYPE)
        self.assertEqual((response.status_code, response.content), (200, b'success'))
        self.assertEqual(WeatherData.objects.filter(source_id=SOURCE).count(), 1)
