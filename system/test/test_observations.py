from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from datetime import datetime, timezone
from io import StringIO
from threading import Barrier
from unittest.mock import patch

from django.core.cache import cache
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import connections, transaction
from django.test import TestCase, TransactionTestCase, override_settings
import requests
import requests_mock

from solar.models import SolarData
from solar.solardata import SolarData as SolarReporting
from solar.test.test_data import test_grid_data, test_inverter_data
from system.observations import Sample, collect, period_cache_key
from weather.models import WeatherData
from weather.weatherdata import WeatherData as WeatherReporting


WEATHER_URL = '/weatherstation/updateweatherstation.php'
METER_URL = 'http://inverter.invalid/solar_api/v1/GetMeterRealtimeData.cgi'
INVERTER_URL = 'http://inverter.invalid/solar_api/v1/GetInverterRealtimeData.cgi'
OBSERVED = datetime(2022, 1, 1, tzinfo=timezone.utc)


class FakeWeather:
    domain = 'weather'
    transport = 'push'
    channels = {'outdoor_temp': '°C', 'rain': 'mm'}

    def read(self, payload):
        return Sample(datetime.fromisoformat(payload['at']), {'rain': int(payload['rain'])})


class FakeSolar:
    domain = 'solar'
    transport = 'pull'
    channels = {'inverter_ac_power': 'W'}

    def read(self):
        return Sample(OBSERVED, {'inverter_ac_power': 0})


class ObservationEntryPointTests(TestCase):
    def test_weather_replay_late_partial_and_invalid(self):
        newest = {'dateutc': '2024-02-15 13:00:00', 'tempf': '32', 'humidity': '0', 'rainin': '0'}
        older = {'dateutc': '2024-02-15 12:55:00', 'tempf': '60'}
        self.assertEqual(self.client.get(WEATHER_URL, newest).content, b'success')
        self.assertEqual(self.client.get(WEATHER_URL, {**newest, 'tempf': '80'}).content, b'success')
        self.assertEqual(self.client.get(WEATHER_URL, older).status_code, 200)

        for fields in ({'humidity': '101'}, {'tempf': 'NaN'}, {'winddir': '-1'}, {'dateutc': 'now'}):
            with self.subTest(fields=fields):
                self.assertEqual(self.client.get(WEATHER_URL, {**newest, **fields}).status_code, 400)
        self.assertEqual(WeatherData.objects.count(), 2)
        latest = WeatherData.objects.latest('time_stamp')
        self.assertEqual(latest.date_utc.isoformat(), '2024-02-15T13:00:00+00:00')
        self.assertEqual(latest.time_day, 16)
        self.assertIsNotNone(latest.received_at)
        self.assertEqual(latest.quality, 'partial')
        self.assertEqual(latest.rain, 0)
        self.assertEqual(latest.outdoor_humidity, 0)
        self.assertIsNone(latest.outdoor_dew_temp)
        self.assertEqual(WeatherReporting.get_latest('outdoor_temp'), {'outdoor_temp_latest': 0})

        with patch('requests.get', side_effect=AssertionError('Dashboard called a device')):
            live = self.client.get('/dataajax/', {'dashboard': 'weather'}).json()
            older_day = self.client.get('/dataajax/', {
                'dashboard': 'weather', 'history': '1', 'date': '2024-02-15',
            }).json()
        self.assertEqual(live['outdoor_temp']['latest'], 0)
        self.assertIsNone(live['pressure']['latest'])
        self.assertEqual(older_day['outdoor_temp']['latest'], 15.556)

    @override_settings(
        WEATHER_ADAPTER='system.test.test_observations.FakeWeather', WEATHER_SOURCE_ID='weather-fixture',
        SOLAR_ADAPTER='system.test.test_observations.FakeSolar', SOLAR_SOURCE_ID='solar-fixture',
    )
    def test_alternate_adapters_use_the_normal_entry_points(self):
        with override_settings(WEATHER_SOURCE_ID='another-weather-fixture'):
            self.client.get(WEATHER_URL, {'at': OBSERVED.isoformat(), 'rain': '1'})
        with patch('requests.get', side_effect=AssertionError('Unexpected Fronius request')):
            self.assertEqual(self.client.get(WEATHER_URL, {'at': OBSERVED.isoformat(), 'rain': '0'}).status_code, 200)
            output = StringIO()
            call_command('queryinverter', stdout=output)
            call_command('queryinverter', stdout=output)
            live = self.client.get('/dataajax/', {'dashboard': 'solar'}).json()
            dated = self.client.get('/dataajax/', {
                'dashboard': 'solar', 'history': '1', 'date': '2022-01-01',
            }).json()

        self.assertIn('Observation already stored.', output.getvalue())
        self.assertEqual(WeatherData.objects.count(), 2)
        self.assertEqual(WeatherReporting.get_latest('rain'), {'rain_latest': 0})
        self.assertIsNone(WeatherData.objects.get(source_id='weather-fixture').outdoor_temp)
        solar = SolarData.objects.get(source_id='solar-fixture')
        self.assertEqual(solar.quality, 'complete')
        self.assertEqual(live['inverter_ac_power']['latest'], 0)
        self.assertIsNone(live['grid_power_usage_real']['latest'])
        self.assertEqual(dated['inverter_ac_power']['daily_max'], 0)
        self.assertIsNone(dated['power_consumption']['day'])

    @override_settings(WEATHER_ADAPTER='', SOLAR_API='')
    def test_disabled_collection(self):
        self.assertEqual(self.client.get(WEATHER_URL, {}).status_code, 404)
        with self.assertRaisesMessage(CommandError, 'Set SOLAR_API'):
            call_command('queryinverter')

    @requests_mock.Mocker()
    def test_fronius_retry_and_aligned_replay(self, mock):
        meter = deepcopy(test_grid_data)
        meter['Head']['Timestamp'] = test_inverter_data['Head']['Timestamp']
        mock.get(METER_URL, [{'status_code': 503}, {'json': meter}])
        mock.get(INVERTER_URL, json=test_inverter_data)
        with patch('requests.get', wraps=requests.get) as request:
            call_command('queryinverter', stdout=StringIO())
            self.assertEqual(request.call_count, 3)
            for attempt in request.call_args_list:
                self.assertEqual(attempt.kwargs['timeout'], (1, 2))
                self.assertFalse(attempt.kwargs['allow_redirects'])
        call_command('queryinverter', stdout=StringIO())
        row = SolarData.objects.get()
        self.assertEqual(row.time_stamp, int(datetime.fromisoformat(meter['Head']['Timestamp']).timestamp()))
        self.assertAlmostEqual(row.power_consumption, 1202.11)

    @requests_mock.Mocker()
    def test_fronius_keeps_remaining_endpoint_after_bounded_timeouts(self, mock):
        mock.get(METER_URL, exc=requests.Timeout)
        mock.get(INVERTER_URL, json=test_inverter_data)
        call_command('queryinverter', stdout=StringIO())
        self.assertEqual(mock.call_count, 3)
        row = SolarData.objects.get()
        self.assertEqual(row.inverter_ac_power, 222)
        self.assertIsNone(row.power_consumption)
        self.assertEqual(row.quality, 'partial')

    @requests_mock.Mocker()
    def test_invalid_fronius_units_reject_whole_sample(self, mock):
        invalid = deepcopy(test_inverter_data)
        invalid['Body']['Data']['PAC']['Unit'] = 'kW'
        mock.get(METER_URL, json=test_grid_data)
        mock.get(INVERTER_URL, json=invalid)
        with self.assertRaisesMessage(CommandError, 'Invalid Fronius channel PAC'):
            call_command('queryinverter')
        self.assertFalse(SolarData.objects.exists())


class ObservationTransactionTests(TransactionTestCase):
    def test_rollback_and_after_commit_invalidation(self):
        key = period_cache_key('weather', 'max', 'outdoor_temp', 2022, 1, 1)
        cache.set(key, 7)
        self.addCleanup(cache.delete, key)
        payload = {'dateutc': '2022-01-01 00:00:00', 'tempf': '68'}
        with transaction.atomic():
            collect('weather', 'push', payload)
            self.assertEqual(cache.get(key), 7)
            transaction.set_rollback(True)

        self.assertEqual(cache.get(key), 7)
        self.assertFalse(WeatherData.objects.exists())
        collect('weather', 'push', payload)
        self.assertIsNone(cache.get(key))
        self.assertEqual(WeatherReporting.get_latest('outdoor_temp'), {'outdoor_temp_latest': 20})

    def test_concurrent_replays_create_one_row(self):
        barrier = Barrier(2)

        def upload():
            try:
                barrier.wait(timeout=5)
                row, created = collect('weather', 'push', {'dateutc': '2024-01-01 00:00:00', 'UV': '0'})
                return row.id, created
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            first, second = [pool.submit(upload) for _ in range(2)]
            results = [first.result(timeout=10), second.result(timeout=10)]
        self.assertEqual(results[0][0], results[1][0])
        self.assertEqual(sorted(created for _, created in results), [False, True])
        self.assertEqual(WeatherData.objects.count(), 1)

    def test_energy_does_not_bridge_a_missing_reading(self):
        rows = [{'time': index * 60, 'power': power} for index, power in enumerate((10, None, 10))]
        self.assertIsNone(SolarReporting.get_accumulated_area(rows, 'power', 'time'))
        rows += [{'time': 180, 'power': 10}]
        self.assertAlmostEqual(SolarReporting.get_accumulated_area(rows, 'power', 'time'), 10 / 60)
