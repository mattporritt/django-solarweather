from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from io import StringIO
from threading import Barrier
from unittest.mock import patch

from django.core.cache import cache
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import connection, connections, transaction
from django.test import TestCase, TransactionTestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.utils.timezone import get_default_timezone
import requests
import requests_mock

from solar.models import SolarData
from solar.solardata import SolarData as SolarReporting
from solar.test.test_data import test_grid_data, test_inverter_data
from system.models import CollectionState, SolarPeriodRevision
from system.observations import Sample, collect, ingest, source_id
from system.summaries import aggregate_period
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

    def test_weather_rejects_nul_in_protocol_metadata_without_storing_an_observation(self):
        initial_count = WeatherData.objects.count()
        for second, field in enumerate(('softwaretype', 'action')):
            with self.subTest(field=field):
                payload = {
                    'dateutc': f'2024-02-16 00:00:{second:02d}',
                    'tempf': '68',
                    field: 'station\x00test',
                }
                response = self.client.get(WEATHER_URL, payload)
                self.assertEqual(response.status_code, 400)
                self.assertEqual(WeatherData.objects.count(), initial_count)
        self.assertEqual(CollectionState.objects.get(domain='weather').rejected, 2)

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


@override_settings(SOLAR_POLL_SECONDS=3600)  # Synthetic inverter samples are one hour apart.
class ObservationTransactionTests(TransactionTestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)

    def test_rollback_and_after_commit_visibility(self):
        first = datetime(2024, 2, 16, 10, tzinfo=get_default_timezone())
        time_obj = SolarReporting.get_date_obj(first.timestamp())
        self.store_solar(first, 100)
        self.store_solar(first + timedelta(hours=1), 100)
        self.assertEqual(SolarReporting.get_period_energy('day', time_obj)['inverter_ac_power'], 100)
        version = SolarPeriodRevision.objects.get(period='day', start=first.date()).revision
        payload = {'dateutc': '2024-02-15 23:00:00', 'tempf': '68'}
        self.client.get(WEATHER_URL, payload)

        def committed_values():
            try:
                return (
                    SolarPeriodRevision.objects.get(period='day', start=first.date()).revision,
                    SolarReporting.get_period_energy('day', time_obj)['inverter_ac_power'],
                    WeatherReporting.get_latest('outdoor_temp')['outdoor_temp_latest'],
                )
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=1) as pool:
            with transaction.atomic():
                self.store_solar(first + timedelta(hours=2), 100)
                collect('weather', 'push', {'dateutc': '2024-02-16 00:00:00', 'tempf': '86'})
                self.assertEqual(pool.submit(committed_values).result(timeout=10), (version, 100, 20))
                transaction.set_rollback(True)
            self.assertEqual(pool.submit(committed_values).result(timeout=10), (version, 100, 20))
            self.assertEqual(SolarData.objects.count(), 2)
            self.assertEqual(WeatherData.objects.count(), 1)

            with transaction.atomic():
                self.store_solar(first + timedelta(hours=2), 100)
                collect('weather', 'push', {'dateutc': '2024-02-16 00:00:00', 'tempf': '86'})
            new_version, total, temperature = pool.submit(committed_values).result(timeout=10)
            self.assertNotEqual(new_version, version)
            self.assertEqual((total, temperature), (200, 30))

    def test_cache_outage_during_commit_and_history(self):
        first = datetime(2024, 2, 16, 10, tzinfo=get_default_timezone())
        self.store_solar(first, 100)
        self.store_solar(first + timedelta(hours=1), 100)
        request = {'dashboard': 'solar', 'history': '1', 'date': first.date().isoformat()}
        self.assertEqual(self.client.get('/dataajax/', request).json()['inverter_ac_power']['day'], 100)

        with patch.object(cache, 'get', side_effect=OSError('Cache offline')), \
                patch.object(cache, 'set', side_effect=OSError('Cache offline')):
            self.store_solar(first + timedelta(hours=2), 100)
            with self.assertLogs('django', level='WARNING'):
                solar = self.client.get('/dataajax/', request).json()
            weather = self.client.get(WEATHER_URL, {'dateutc': '2024-02-16 00:00:00', 'tempf': '68'})
            self.assertEqual(weather.status_code, 200)
            with self.assertLogs('django', level='WARNING'):
                weather = self.client.get('/dataajax/', {**request, 'dashboard': 'weather'}).json()
        self.assertEqual(weather['outdoor_temp']['latest'], 20)
        self.assertEqual(solar['inverter_ac_power']['day'], 200)
        self.assertEqual(self.client.get('/dataajax/', request).json(), solar)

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

    def test_concurrent_solar_writes_revise_shared_periods(self):
        first = datetime(2024, 2, 16, 10, tzinfo=get_default_timezone())
        time_obj = SolarReporting.get_date_obj(first.timestamp())
        self.assertIsNone(SolarReporting.get_period_energy('day', time_obj)['inverter_ac_power'])
        barrier = Barrier(2)

        def store(hour):
            try:
                barrier.wait(timeout=5)
                self.store_solar(first + timedelta(hours=hour), 100)
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            writes = [pool.submit(store, hour) for hour in (1, 0)]
            for write in writes:
                write.result(timeout=10)

        self.assertEqual(SolarData.objects.count(), 2)
        self.assertEqual(
            set(SolarPeriodRevision.objects.filter(period='day').values_list('start', flat=True)),
            {
                (first + timedelta(hours=hour)).astimezone(timezone.utc).date() + timedelta(days=offset)
                for hour in (0, 1) for offset in (-1, 0, 1)
            },
        )
        self.assertEqual(SolarReporting.get_period_energy('day', time_obj)['inverter_ac_power'], 100)
        with override_settings(SOLAR_SOURCE_ID='another-inverter'):
            self.store_solar(first, 200)
            self.store_solar(first + timedelta(hours=1), 200)
            self.assertEqual(SolarReporting.get_period_energy('day', time_obj)['inverter_ac_power'], 200)
        self.assertEqual(SolarReporting.get_period_energy('day', time_obj)['inverter_ac_power'], 100)

    def test_energy_does_not_bridge_a_missing_reading(self):
        rows = [{'time': index * 60, 'power': power} for index, power in enumerate((10, None, 10))]
        self.assertIsNone(SolarReporting.get_accumulated_area(rows, 'power', 'time'))
        rows += [{'time': 180, 'power': 10}]
        self.assertAlmostEqual(SolarReporting.get_accumulated_area(rows, 'power', 'time'), 10 / 60)

    def test_weather_refreshes_after_upload_stay_within_query_budget(self):
        timestamp = int(datetime(2024, 2, 16, tzinfo=timezone.utc).timestamp())
        self.assertEqual(self.client.get(
            WEATHER_URL, {'dateutc': '2024-02-16 00:00:00', 'tempf': '32'},
        ).status_code, 200)
        self.client.get('/dataajax/', {'timestamp': timestamp})
        self.assertEqual(self.client.get(
            WEATHER_URL, {'dateutc': '2024-02-16 00:01:00', 'tempf': '68'},
        ).status_code, 200)

        for _ in range(2):
            with CaptureQueriesContext(connection) as queries:
                response = self.client.get('/dataajax/', {'timestamp': timestamp})
            self.assertEqual(response.status_code, 200)
            self.assertLessEqual(len(queries), 10)
            data = response.json()['outdoor_temp']
            for period in ('daily', 'monthly', 'yearly'):
                self.assertEqual(data[f'{period}_min'], 0)
                self.assertEqual(data[f'{period}_max'], 20)

    def store_solar(self, observed, generation, grid=None):
        channels = {'inverter_ac_power': 'W', 'grid_power_usage_real': 'W'}
        measurements = {'inverter_ac_power': generation, 'grid_power_usage_real': grid}
        ingest('solar', source_id('solar'), channels, Sample(observed, measurements), observed)

    def test_late_sunday_updates_the_same_week_across_year_end(self):
        sunday = datetime(2024, 12, 29, 10, tzinfo=get_default_timezone())
        monday = sunday + timedelta(days=1)
        new_year = sunday + timedelta(days=3)
        self.store_solar(monday, 100)
        self.store_solar(monday + timedelta(hours=1), 100)

        def week_total(observed):
            time_obj = SolarReporting.get_date_obj(observed.timestamp())
            return SolarReporting.get_accumulated('inverter_ac_power', 'week', time_obj)

        self.assertEqual(week_total(monday), 100)
        self.assertEqual(week_total(new_year), 100)
        self.store_solar(sunday, 100)
        self.assertEqual(week_total(monday), 100)  # No energy across the overnight gap.
        self.store_solar(sunday + timedelta(hours=1), 100)
        self.assertEqual(week_total(monday), 200)
        self.assertEqual(week_total(new_year), 200)
        self.assertEqual(week_total(sunday), 200)
        self.assertIsNone(week_total(sunday + timedelta(days=7)))

    @override_settings(TIME_ZONE='Australia/Melbourne')
    def test_late_reading_from_collector_in_a_different_timezone_revises_day_and_week(self):
        first = datetime(2024, 12, 28, 14, 5, tzinfo=timezone.utc)
        time_obj = {'year': 2024, 'month': 12, 'day': 29}
        self.store_solar(first, 100)
        self.store_solar(first + timedelta(hours=1), 100)
        for period in ('day', 'week'):
            self.assertEqual(SolarReporting.get_accumulated('inverter_ac_power', period, time_obj), 100)

        with override_settings(TIME_ZONE='UTC'):
            self.store_solar(first - timedelta(hours=1), 100)

        for period in ('day', 'week'):
            self.assertEqual(SolarReporting.get_accumulated(
                'inverter_ac_power', period, time_obj, usecache=False,
            ), 200)
            self.assertEqual(SolarReporting.get_accumulated('inverter_ac_power', period, time_obj), 200)

    @override_settings(SOLAR_POLL_SECONDS=20)
    def test_late_neighbour_invalidates_previous_period_and_gap_policy_is_cached_separately(self):
        midnight = datetime(2023, 1, 1, tzinfo=get_default_timezone())  # Sunday
        before = midnight - timedelta(seconds=10)
        parts = SolarReporting.get_date_obj(before.timestamp())
        periods = ('day', 'week', 'month', 'year')

        def totals():
            return [SolarReporting.get_accumulated('inverter_ac_power', period, parts) for period in periods]

        self.store_solar(before, 360)
        self.assertEqual(totals(), [None] * 4)
        self.store_solar(midnight + timedelta(seconds=10), 360)
        self.assertEqual(totals(), [1] * 4)
        with override_settings(SOLAR_POLL_SECONDS=5):
            self.assertEqual(totals(), [None] * 4)
        self.assertEqual(totals(), [1] * 4)

    def test_commit_during_energy_cache_fill_leaves_next_reader_fresh(self):
        first = datetime(2024, 2, 16, 10, tzinfo=get_default_timezone())
        self.store_solar(first, 100)
        self.store_solar(first + timedelta(hours=1), 100)
        time_obj = SolarReporting.get_date_obj(first.timestamp())
        def commit_after_query(*args):
            result = aggregate_period(*args)
            self.store_solar(first + timedelta(hours=2), 100)
            return result

        with patch('system.summaries.aggregate_period', side_effect=commit_after_query):
            self.assertEqual(SolarReporting.get_accumulated('inverter_ac_power', 'day', time_obj), 100)
        self.assertEqual(SolarReporting.get_accumulated('inverter_ac_power', 'day', time_obj), 200)

    def test_live_and_dated_balance_requires_matching_coverage(self):
        first = datetime(2024, 2, 16, 10, tzinfo=get_default_timezone())
        for hour, grid in enumerate((0, 0, None, None)):
            self.store_solar(first + timedelta(hours=hour), 100, grid)
        next_day = first + timedelta(days=1)
        for hour in range(2):
            self.store_solar(next_day + timedelta(hours=hour), 0, 0)

        for history in ('0', '1'):
            with self.subTest(history=history):
                outage = self.client.get('/dataajax/', {
                    'dashboard': 'solar', 'history': history, 'date': first.date().isoformat(),
                }).json()
                self.assertEqual(outage['inverter_ac_power']['day'], 300)
                self.assertEqual(outage['power_consumption']['day'], 100)
                self.assertIsNone(outage['energy_balance']['day'])
                measured_zero = self.client.get('/dataajax/', {
                    'dashboard': 'solar', 'history': history, 'date': next_day.date().isoformat(),
                }).json()
                self.assertEqual(measured_zero['energy_balance']['day'], 0)
