from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timezone
from io import StringIO
from unittest.mock import patch
from zoneinfo import ZoneInfo

from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import DatabaseError, connection, connections, transaction
from django.test import SimpleTestCase, TransactionTestCase, override_settings

from solar.models import SolarData
from system.history import period_bounds
from system.management.commands.createpartitions import MAINTENANCE_LOCK, partitions
from weather.models import WeatherData

ZONE = ZoneInfo('Australia/Melbourne')
MODELS = (SolarData, WeatherData)


class CalendarBoundsTests(SimpleTestCase):
    def test_melbourne_months_and_days_across_dst(self):
        for day, length in ((date(2025, 4, 1), 30 * 24 + 1), (date(2025, 10, 1), 31 * 24 - 1)):
            start, stop = period_bounds(day, 'month', ZONE)
            self.assertEqual(stop - start, length * 3600)
        for day, hours in ((date(2025, 4, 6), 25), (date(2025, 10, 5), 23)):
            start, stop = period_bounds(day, 'day', ZONE)
            self.assertEqual(stop - start, hours * 3600)


@override_settings(TIME_ZONE=ZONE.key)
class PartitionTests(TransactionTestCase):
    def setUp(self):
        today = patch('system.management.commands.createpartitions.timezone.localdate', return_value=date(2025, 12, 31))
        self.addCleanup(today.stop)
        today.start()
        # TransactionTestCase flushes observations. Remove the test DDL too.
        self.original = {model: self.layout(model) for model in MODELS}
        self.addCleanup(self.restore_test_partitions)

    def restore_test_partitions(self):
        with connection.cursor() as cursor:
            for model in MODELS:
                _, ranges = partitions(cursor, model._meta.db_table)
                original = self.original[model]
                for bounds in ranges.keys() - original.keys():
                    cursor.execute(f'DROP TABLE {ranges[bounds]}')
                for lower, upper in original.keys() - ranges.keys():
                    child = original[lower, upper]
                    table = connection.ops.quote_name(model._meta.db_table)
                    cursor.execute(f'CREATE TABLE {child} PARTITION OF {table} FOR VALUES FROM ({lower}) TO ({upper})')

    def run_command(self, *args, stdout=None):
        output = stdout if stdout is not None else StringIO()
        call_command('createpartitions', *args, stdout=output)
        return output.getvalue()

    def layout(self, model):
        with connection.cursor() as cursor:
            return partitions(cursor, model._meta.db_table)[1]

    def add_reading(self, model, timestamp, **fields):
        observed = datetime.fromtimestamp(timestamp, timezone.utc)
        # Simulate a historic collector that stored UTC date components.
        if model is WeatherData:
            fields['date_utc'] = observed
        return model.objects.create(time_stamp=timestamp, time_year=observed.year,
                                    time_month=observed.month, time_day=observed.day, **fields)

    def test_empty_tables_and_idempotent_year_rollover(self):
        december = date(2025, 12, 1)
        january = date(2026, 1, 1)
        expected = {period_bounds(month, 'month', ZONE) for month in (december, january)}
        preview = self.run_command('--dry')
        self.assertEqual(preview, self.run_command('--dry-run'))
        self.assertIn('default rows=0', preview)
        for model in MODELS:
            self.assertEqual(self.layout(model), self.original[model])
        with self.assertRaisesMessage(CommandError, 'maintenance is required'):
            self.run_command('--check')
        self.run_command()
        self.assertNotIn('created', self.run_command())
        for model in MODELS:
            self.assertEqual(self.layout(model).keys() - self.original[model].keys(), expected)
        self.run_command('--repair')  # Historical bounds shipped by the migrations.
        self.run_command('--check')

    def test_audit_and_repair_preserve_rows_and_route_the_final_second(self):
        start, stop = period_bounds(date(2025, 10, 1), 'month', ZONE)
        with connection.schema_editor() as editor:
            for model in MODELS:
                editor.add_range_partition(model, '2025_10', start + 1, stop - 1)
        old_rows = {}
        for model in MODELS:
            metric = 'indoor_temp' if model is WeatherData else 'inverter_ac_power'
            for ts, value in ((start, 0), (start + 1, 17), (stop - 1, None)):
                self.add_reading(model, ts, **{metric: value})
            # Legacy duplicates are valid and carry distinct primary keys.
            self.add_reading(model, start + 1, **{metric: 18})
            old_rows[model] = list(model.objects.order_by('id').values())
        result = StringIO()
        with self.assertRaisesMessage(CommandError, 'maintenance is required'):
            self.run_command('--check', stdout=result)
        self.assertIn(f', {start + 1})', result.getvalue())
        self.assertIn('overlaps planned 2025-10', result.getvalue())
        self.assertEqual(result.getvalue().count('default rows=2'), 2)
        self.run_command()
        self.assertEqual(self.run_command('--repair').count('moved 4 row(s)'), 2)
        self.assertIn('uncovered', self.run_command('--check'))  # Empty November remains visible.
        for model in MODELS:
            self.assertEqual(list(model.objects.order_by('id').values()), old_rows[model])
            self.assertIn((start, stop), self.layout(model))
            with connection.cursor() as cursor:
                table = connection.ops.quote_name(model._meta.db_table)
                cursor.execute(f'SELECT DISTINCT tableoid::regclass::text FROM {table}')
                self.assertEqual(cursor.fetchall(), [(f'{model._meta.db_table}_2025_10',)])
            january = self.add_reading(model, period_bounds(date(2026, 1, 1), 'month', ZONE)[0])
            self.assertGreater(january.id, old_rows[model][-1]['id'])

        sample = datetime.fromtimestamp(stop - 1, ZONE).date()
        parts = {'year': sample.year, 'month': sample.month, 'day': sample.day}
        from solar.solardata import SolarData as SolarReport
        from weather.weatherdata import WeatherData as WeatherReport
        self.assertEqual(SolarReport.get_trend('inverter_ac_power', 'day', parts), [(stop - 1, None)])
        self.assertEqual(WeatherReport.get_trend('indoor_temp', 'day', parts), [(stop - 1, None)])

    def test_unexpected_ddl_failure_rolls_back_both_tables(self):
        timestamp = period_bounds(date(2025, 12, 1), 'month', ZONE)[0]
        for model in MODELS:
            self.add_reading(model, timestamp)
        with connection.cursor() as cursor:
            cursor.execute('CREATE TABLE weather_weatherdata_2025_12 (id int)')
        try:
            with self.assertRaises(DatabaseError):
                self.run_command('--repair')
            for model in MODELS:
                self.assertEqual(self.layout(model), self.original[model])
                self.assertEqual(model.objects.get().time_stamp, timestamp)
        finally:
            with connection.cursor() as cursor:
                cursor.execute('DROP TABLE weather_weatherdata_2025_12')

    def test_other_maintenance_session_fails_immediately(self):
        def check():
            try:
                self.run_command('--check')
            finally:
                connections.close_all()

        with transaction.atomic(), connection.cursor() as cursor, ThreadPoolExecutor(max_workers=1) as pool:
            cursor.execute('SELECT pg_advisory_xact_lock(%s, %s)', MAINTENANCE_LOCK)
            with self.assertRaisesMessage(CommandError, 'Another partition maintenance command'):
                pool.submit(check).result(timeout=5)
