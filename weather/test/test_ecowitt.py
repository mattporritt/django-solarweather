import csv
from datetime import datetime, timezone
import json
from pathlib import Path

from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import TestCase, TransactionTestCase, override_settings

from system.observations import InvalidObservation, ingest
from weather.ecowitt import CHANNELS, normalize
from weather.models import WeatherData
from weather.weatherdata import WeatherData as WeatherReporting


SOURCE = 'trial-weather'
RECEIVED = datetime(2026, 12, 29, 1, 20, tzinfo=timezone.utc)


class ReviewedWeatherAdapter:
    domain = 'weather'
    transport = 'push'
    channels = CHANNELS
    read = staticmethod(normalize)


@override_settings(WEATHER_SOURCE_ID=SOURCE, TIME_ZONE='Australia/Melbourne')
class EcowittStorageTests(TestCase):
    def store(self, payload):
        row, created = ingest('weather', SOURCE, CHANNELS, normalize(payload), RECEIVED)
        row.refresh_from_db()
        return row, created

    def test_six_reviewed_issue_5_observations(self):
        fixture = Path(__file__).with_name('fixtures') / 'ws2910_reviewed.csv'
        with fixture.open(newline='') as stream:
            payloads = list(csv.DictReader(stream))
        self.assertEqual(len(payloads), 6)
        for payload in payloads:
            with self.subTest(observed=payload['dateutc']):
                sample = normalize(payload)
                row, created = self.store(payload)
                self.assertTrue(created)
                self.assertEqual((row.source_id, row.received_at, row.quality), (SOURCE, RECEIVED, 'complete'))
                self.assertEqual((row.time_year, row.time_month, row.time_day), (2026, 12, 29))
                self.assertEqual(row.date_utc.strftime('%Y-%m-%d %H:%M:%S'), payload['dateutc'])
                self.assertEqual(row.time_stamp, int(row.date_utc.timestamp()))
                self.assertEqual(row.upload_interval_seconds, 60)
                self.assertIsNone(row.rain)
                self.assertEqual(set(sample.measurements), set(CHANNELS))
                self.assertEqual({name: getattr(row, name) for name in CHANNELS}, sample.measurements)

        first = WeatherData.objects.filter(source_id=SOURCE).earliest('time_stamp')
        self.assertEqual(
            {name: getattr(first, name) for name in CHANNELS},
            {
                'indoor_temp': 25.222, 'indoor_humidity': 43, 'pressure': 1006.909,
                'absolute_pressure': 949.002, 'outdoor_temp': 31.778, 'outdoor_humidity': 36,
                'wind_direction': 24, 'wind_speed': 2.881, 'wind_gust': 5.407,
                'daily_max_gust': 29.515, 'solar_radiation': 470.66, 'uv_index': 4,
                'rain_rate': 0, 'event_rain': 0, 'hourly_rain': 0, 'daily_rain': 0,
                'weekly_rain': 2.794, 'monthly_rain': 2.794, 'yearly_rain': 2.794, 'total_rain': 2.794,
            },
        )

    def test_synthetic_late_sample_duplicate_and_counter_reset(self):
        # The console's local midnight falls at 13:00 UTC on this date.
        reset, _ = self.store({
            'dateutc': '2026-12-29 13:00:00', 'rainratein': '0', 'eventrainin': '0',
            'hourlyrainin': '0', 'dailyrainin': '0', 'weeklyrainin': '0.7',
            'monthlyrainin': '1.3', 'yearlyrainin': '2.5', 'totalrainin': '0',
        })
        late_payload = {
            'dateutc': '2026-12-29 12:59:59', 'rainratein': '0.5', 'eventrainin': '0.4',
            'hourlyrainin': '0.3', 'dailyrainin': '0.6', 'weeklyrainin': '0.7',
            'monthlyrainin': '1.3', 'yearlyrainin': '2.5', 'totalrainin': '3',
        }
        late, created = self.store(late_payload)
        self.assertTrue(created)
        duplicate, created = self.store({**late_payload, 'dailyrainin': '10'})
        self.assertFalse(created)
        self.assertEqual(duplicate.pk, late.pk)
        self.assertEqual(duplicate.daily_rain, 15.24)
        self.assertEqual(WeatherData.objects.filter(source_id=SOURCE).count(), 2)
        self.assertEqual((late.rain_rate, late.event_rain, late.hourly_rain), (12.7, 10.16, 7.62))
        self.assertEqual((reset.daily_rain, reset.weekly_rain, reset.total_rain), (0, 17.78, 0))
        self.assertEqual(reset.monthly_rain, 33.02)
        self.assertEqual(reset.yearly_rain, 63.5)
        self.assertEqual(reset.quality, 'partial')
        self.assertIsNone(reset.indoor_temp)
        self.assertIsNone(reset.upload_interval_seconds)
        self.assertIsNone(reset.rain)
        live = WeatherReporting.get_data(reset.time_stamp)
        self.assertEqual(live['rain_rate']['latest'], 0)
        self.assertEqual(live['total_rain']['latest'], 0)
        self.assertIsNone(live['rain']['latest'])
        dated = WeatherReporting.get_history(late.time_stamp)
        self.assertEqual(dated['rain_rate']['latest'], 12.7)
        self.assertEqual(dated['total_rain']['latest'], 76.2)
        self.assertEqual(dated['daily_rain']['latest'], 15.24)
        self.assertEqual(dated['monthly_rain']['latest'], 33.02)
        self.assertEqual(dated['yearly_rain']['latest'], 63.5)

    def test_live_and_dated_rain_cards_use_the_configured_units(self):
        self.store({'dateutc': '2026-12-29 01:10:23', 'rainratein': '0'})

        for route in ('/', '/history/'):
            with self.subTest(route=route):
                with self.settings(WEATHER_ADAPTER='weather.adapters.LegacyWeatherAdapter'):
                    response = self.client.get(route)
                    self.assertContains(response, 'data-metric="rain"')
                    self.assertContains(response, 'LEGACY AMOUNT')
                with self.settings(WEATHER_ADAPTER=f'{__name__}.ReviewedWeatherAdapter'):
                    response = self.client.get(route)
                    self.assertContains(response, 'data-metric="rain_rate"')
                    self.assertContains(response, 'RATE MM/H')

    def test_invalid_or_measurement_free_synthetic_samples(self):
        for fields in ({'interval': '60'}, {'rainratein': 'NaN'}, {'tempf': '32', 'interval': '0'},
                       {'tempf': '32', 'interval': '1.5'}, {'maxdailygust': '-1'}):
            with self.subTest(fields=fields), self.assertRaises(InvalidObservation):
                self.store({'dateutc': '2026-12-29 01:00:00', **fields})
        self.assertFalse(WeatherData.objects.filter(source_id=SOURCE).exists())


class EcowittMigrationTests(TransactionTestCase):
    def test_upgrade_and_reverse_with_legacy_and_canonical_rows(self):
        before = [('weather', '0004_observation_contract')]
        after = [('weather', '0005_ecowitt_observations')]
        executor = MigrationExecutor(connection)
        latest_targets = executor.loader.graph.leaf_nodes()
        self.addCleanup(lambda: MigrationExecutor(connection).migrate(latest_targets))
        executor.migrate(before)
        previous = executor.loader.project_state(before).apps.get_model('weather', 'WeatherData')
        fixture = Path(__file__).parents[1] / 'fixtures' / 'weatherdata.json'
        for record in json.loads(fixture.read_text()):
            previous.objects.create(id=record['pk'], **record['fields'])

        # A canonical observation in an explicit range partition, alongside
        # the fixture's historical rows in the default partition.
        previous.objects.create(
            id=10000, date_utc='2021-08-22T00:00:00Z', time_stamp=1629590400,
            time_year=2021, time_month=8, time_day=22, source_id='existing-station',
            received_at='2021-08-22T00:01:00Z', quality='partial', rain=1.27,
        )
        original = list(previous.objects.order_by('id').values())
        original_fields = tuple(original[0])
        MigrationExecutor(connection).migrate(after)
        self.assertEqual(list(WeatherData.objects.order_by('id').values(*original_fields)), original)
        new_fields = {
            'daily_max_gust', 'rain_rate', 'event_rain', 'hourly_rain', 'yearly_rain',
            'total_rain', 'upload_interval_seconds',
        }
        self.assertTrue(all(
            all(value is None for value in row)
            for row in WeatherData.objects.values_list(*new_fields)
        ))
        WeatherData.objects.filter(id=10000).update(rain_rate=1.5, upload_interval_seconds=60)
        MigrationExecutor(connection).migrate(before)
        self.assertEqual(list(previous.objects.order_by('id').values()), original)
        MigrationExecutor(connection).migrate(after)
        self.assertIsNone(WeatherData.objects.get(id=10000).rain_rate)
