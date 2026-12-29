from datetime import timedelta
from io import StringIO
from unittest.mock import patch

from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import connection
from django.test import TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.utils.timezone import get_default_timezone

from system.observations import AdapterUnavailable, Sample
from system.test.test_observations import FakeSolar, OBSERVED, WEATHER_URL


FAKE_SOLAR = 'system.test.test_observations.FakeSolar'


class SolarWithoutChannels:
    domain = 'solar'
    transport = 'pull'


class InstallationModeTests(TestCase):
    fixtures = ['weatherdata.json']

    @override_settings(SOLAR_ADAPTER='', SOLAR_API='invalid\\host', SOLAR_SOURCE_ID='ignored alias')
    def test_weather_only(self):
        self.assertContains(self.client.get('/'), 'aria-label="Weather"')
        self.assertNotContains(self.client.get('/'), 'href="/solar/')
        self.assertContains(self.client.get('/history/'), '2021-06-17')
        self.assertEqual(self.client.get('/dataajax/').status_code, 200)
        with self.assertNumQueries(0), patch('requests.get') as device:
            self.assertEqual(self.client.get('/solar/').status_code, 404)
            self.assertEqual(self.client.get('/solar/history/').status_code, 404)
            response = self.client.get('/dataajax/', {'dashboard': 'solar'})
            self.assertEqual(response.status_code, 404)
            self.assertEqual(response.json(), {'error': 'Dashboard disabled'})
            call_command('check', stdout=StringIO())
            with self.assertRaisesMessage(CommandError, 'Source is disabled'):
                call_command('queryinverter')
            device.assert_not_called()

    @override_settings(WEATHER_ADAPTER='', WEATHER_SOURCE_ID='ignored alias', SOLAR_ADAPTER=FAKE_SOLAR, SOLAR_API='')
    def test_solar_only(self):
        call_command('check', stdout=StringIO())
        call_command('queryinverter', stdout=StringIO())
        root = self.client.get('/')
        self.assertTemplateUsed(root, 'system/solar.html')
        self.assertNotContains(root, 'href="/history/')
        self.assertNotContains(root, 'dashboard-light-card')
        self.assertNotContains(root, 'dashboard-energy-balance-card')
        self.assertNotContains(root, 'current-usage-now')
        self.assertEqual(self.client.get('/history/').status_code, 404)
        with self.assertNumQueries(0):
            self.assertEqual(self.client.get(WEATHER_URL).status_code, 404)
            self.assertEqual(self.client.get('/dataajax/', {'dashboard': 'weather'}).status_code, 404)

        with CaptureQueriesContext(connection) as queries, patch('requests.get') as device:
            live = self.client.get('/dataajax/').json()
            device.assert_not_called()
        self.assertFalse(any('weather_weatherdata' in query['sql'] for query in queries))
        self.assertEqual(live['inverter_ac_power']['latest'], 0)
        self.assertIsNone(live['grid_power_usage_real']['latest'])
        self.assertIsNone(live['power_consumption']['latest'])
        self.assertIsNone(live['uv_index']['latest'])
        date = OBSERVED.astimezone(get_default_timezone()).date().isoformat()
        self.assertContains(self.client.get('/solar/history/'), date)
        history = self.client.get('/dataajax/', {'dashboard': 'solar', 'history': '1', 'date': date}).json()
        self.assertEqual(history['inverter_ac_power']['daily_max'], 0)
        self.assertIsNone(history['power_consumption']['daily_max'])

    @override_settings(WEATHER_ADAPTER='', SOLAR_ADAPTER='', WEATHER_SOURCE_ID='', SOLAR_SOURCE_ID='')
    def test_no_sources(self):
        with self.assertNumQueries(0), patch('requests.get') as device:
            self.assertContains(self.client.get('/'), 'Enable a source in your environment')
            self.assertNotContains(self.client.get('/'), 'js/dashboard/')
            self.assertEqual(self.client.get('/dataajax/').status_code, 404)
            self.assertEqual(self.client.get(WEATHER_URL).status_code, 404)
            call_command('check', stdout=StringIO())
            device.assert_not_called()

    @override_settings(SOLAR_ADAPTER='solar.adapters.FroniusAdapter', SOLAR_API='')
    def test_enabled_fronius_requires_configuration(self):
        with self.assertRaisesMessage(CommandError, 'Set SOLAR_API'):
            call_command('check', stdout=StringIO())

    @override_settings(SOLAR_ADAPTER='solar.adapters.FroniusAdapter')
    def test_invalid_fronius_address(self):
        for host in (
            'http://inverter.invalid', 'inverter.invalid/path', 'inverter.invalid\\path',
            'invalid..host', 'invalid_host', '-invalid.host', '300.0.0.1', '[::g]', '[::1]suffix',
            '::1', 'inverter.invalid:', 'inverter.invalid:0', 'inverter.invalid:65536',
            'inverter.invalid%2fpath', 'inverter.invalid\n',
        ):
            with self.subTest(host=host), self.settings(SOLAR_API=host), patch('requests.get') as device:
                with self.assertRaisesMessage(CommandError, 'hostname or IP address'):
                    call_command('check', stdout=StringIO())
                device.assert_not_called()

    @override_settings(SOLAR_ADAPTER='solar.adapters.FroniusAdapter')
    def test_valid_fronius_address(self):
        for host in ('inverter', 'inverter.example.', '127.0.0.1:8080', '[::1]', '[2001:db8::1]:65535'):
            with self.subTest(host=host), self.settings(SOLAR_API=host), patch('requests.get') as device:
                call_command('check', stdout=StringIO())
                device.assert_not_called()

    @override_settings(SOLAR_ADAPTER='system.test.test_modes.SolarWithoutChannels')
    def test_enabled_adapter_requires_channel_metadata(self):
        with patch('requests.get') as device:
            with self.assertRaisesMessage(CommandError, 'nonempty mapping of channels to units'):
                call_command('check', stdout=StringIO())
            device.assert_not_called()

    @override_settings(SOLAR_ADAPTER=FAKE_SOLAR)
    def test_rejects_invalid_channel_mappings(self):
        for channels, message in (
            ({}, 'nonempty mapping'),
            (['inverter_ac_power'], 'nonempty mapping'),
            ({'inverter_ac_power': 'kW'}, 'Unsupported channel or unit'),
            ({'outdoor_temp': '°C'}, 'Unsupported channel or unit'),
        ):
            with self.subTest(channels=channels), patch.object(FakeSolar, 'channels', channels):
                with patch.object(FakeSolar, 'read') as read:
                    with self.assertRaisesMessage(CommandError, message):
                        call_command('check', stdout=StringIO())
                    read.assert_not_called()

    @override_settings(SOLAR_ADAPTER=FAKE_SOLAR, SOLAR_API='')
    def test_combined_outage_and_recovery(self):
        def upload_weather(timestamp, temperature):
            response = self.client.get(WEATHER_URL, {
                'dateutc': timestamp.strftime('%Y-%m-%d %H:%M:%S'),
                'tempf': temperature,
            })
            self.assertEqual(response.status_code, 200)

        call_command('queryinverter', stdout=StringIO())
        upload_weather(OBSERVED, '32')
        later = OBSERVED + timedelta(minutes=5)
        with patch.object(FakeSolar, 'read', side_effect=AdapterUnavailable('Device offline')):
            with self.assertRaisesMessage(CommandError, 'Device offline'):
                call_command('queryinverter')
        upload_weather(later, '50')

        with patch('system.freshness.now', return_value=later), patch('requests.get') as device:
            self.assertContains(self.client.get('/'), 'href="/solar/history/"')
            solar = self.client.get('/dataajax/', {'dashboard': 'solar'}).json()
            weather = self.client.get('/dataajax/').json()
            self.assertEqual(solar['observation'], {'timestamp': int(OBSERVED.timestamp()),
                                                    'source_id': 'legacy-fronius', 'stale': True})
            self.assertEqual(solar['inverter_ac_power']['latest'], 0)
            self.assertEqual(weather['observation'], {'timestamp': int(later.timestamp()),
                                                      'source_id': 'legacy-weather', 'stale': False})
            self.assertEqual(weather['outdoor_temp']['latest'], 10)
            device.assert_not_called()

            with patch.object(FakeSolar, 'read', return_value=Sample(later, {'inverter_ac_power': 300})):
                call_command('queryinverter', stdout=StringIO())
            solar = self.client.get('/dataajax/', {'dashboard': 'solar'}).json()
            self.assertFalse(solar['observation']['stale'])
            self.assertEqual(solar['inverter_ac_power']['latest'], 300)
