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
from solar.solardata import SolarData as SolarReport
from system.history import calendar_ranges, period_bounds, period_readings
from system.management.commands.createpartitions import MAINTENANCE_LOCK, partitions
from weather.models import WeatherData
from weather.weatherdata import WeatherData as WeatherReport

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

    def test_midnight_skipped_by_offset_change(self):
        zone = ZoneInfo('Asia/Kathmandu')
        day = date(1986, 1, 1)
        start, stop = period_bounds(day, 'day', zone)
        self.assertEqual(datetime.fromtimestamp(start, zone).strftime('%Y-%m-%d %H:%M:%S'),
                         '1986-01-01 00:15:00')
        self.assertEqual(datetime.fromtimestamp(start - 1, zone).date(), date(1985, 12, 31))
        self.assertEqual(calendar_ranges(day, 'day', zone), [(start, stop)])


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
        self.assertEqual(SolarReport.get_trend('inverter_ac_power', 'day', parts), [(stop - 1, None)])
        self.assertEqual(WeatherReport.get_trend('indoor_temp', 'day', parts), [(stop - 1, None)])

    def test_repair_at_both_integer_limits(self):
        timestamps = (-2**31, 1759276800, 2**31 - 1)
        names = ('1901_12', '2025_10', '2038_01')
        original = {}
        for model in MODELS:
            for timestamp in timestamps:
                self.add_reading(model, timestamp)
            original[model] = list(model.objects.order_by('id').values())

        self.run_command('--repair')
        self.assertEqual(self.run_command('--check').count('default rows=0'), 2)
        self.assertNotIn('created', self.run_command('--repair'))
        for model in MODELS:
            self.assertEqual(list(model.objects.order_by('id').values()), original[model])
            table = model._meta.db_table
            with connection.cursor() as cursor:
                cursor.execute(f'SELECT time_stamp, tableoid::regclass::text FROM {table} ORDER BY time_stamp')
                self.assertEqual(cursor.fetchall(), list(zip(timestamps, [f'{table}_{name}' for name in names])))
            for timestamp in (timestamps[0], timestamps[-1]):
                day = datetime.fromtimestamp(timestamp, ZONE).date()
                rows = period_readings(model.objects.all(), 'month', {'year': day.year, 'month': day.month})
                self.assertEqual(list(rows.values_list('time_stamp', flat=True)), [timestamp])

    @override_settings(TIME_ZONE='America/St_Johns')
    def test_repair_and_reporting_when_clock_returns_to_previous_month(self):
        # November starts at 02:30 UTC. At 02:31 the clock returns to
        # October, then November starts again at 03:30 UTC.
        first_midnight = 1257042600
        second_midnight = 1257046200
        october = [(first_midnight - 60, 60), (second_midnight - 60, 60)]
        november = [(first_midnight, 60), (second_midnight, 60), (second_midnight + 60, 60)]

        # Only a repeated October row is present during repair, so routing
        # rather than the presence of a November reading must drive the plan.
        for model in MODELS:
            self.add_reading(model, october[-1][0])
        self.assertEqual(self.run_command('--dry-run').count('default month 2009-11: 1 row(s)'), 2)
        for timestamp, value in [october[0], *november]:
            self.add_reading(WeatherData, timestamp, indoor_temp=value)
        audit = self.run_command('--dry-run')
        self.assertIn('default month 2009-10: 1 row(s)', audit)
        self.assertIn('default month 2009-11: 4 row(s)', audit)

        original = {model: list(model.objects.order_by('id').values()) for model in MODELS}
        self.run_command('--repair')
        self.assertEqual(self.run_command('--check').count('default rows=0'), 2)
        for model, report, metric in (
            (SolarData, SolarReport, 'inverter_ac_power'),
            (WeatherData, WeatherReport, 'indoor_temp'),
        ):
            self.assertEqual(list(model.objects.order_by('id').values()), original[model])
            row = model.objects.get(time_stamp=october[-1][0])
            with connection.cursor() as cursor:
                table = model._meta.db_table
                cursor.execute(f'SELECT tableoid::regclass::text FROM {table} WHERE time_stamp = %s',
                               [row.time_stamp])
                self.assertEqual(cursor.fetchone(), (f'{table}_2009_11',))
            setattr(row, metric, october[-1][1])
            row.save(update_fields=[metric])
            if model is SolarData:
                for timestamp, value in [october[0], *november]:
                    self.add_reading(model, timestamp, **{metric: value})

            for day, expected in ((date(2009, 10, 31), october), (date(2009, 11, 1), november)):
                parts = {'year': day.year, 'month': day.month, 'day': day.day}
                self.assertEqual([point for point in report.get_trend(metric, 'day', parts)
                                  if point[1] is not None], expected)
                self.assertEqual(report.get_trend(metric, 'month', parts), expected)
        call_command('rebuildsummaries', domain='solar', verbosity=0)
        self.assertEqual(SolarReport.get_accumulated(
            'inverter_ac_power', 'month', {'year': 2009, 'month': 11, 'day': 1}, usecache=False,
        ), 1)
        self.run_command('--repair')
        self.assertEqual(self.run_command('--check').count('default rows=0'), 2)

    def test_repair_when_database_and_site_timezone_rules_differ(self):
        class SiteZone(ZoneInfo):
            # Give PostgreSQL a different offset for the same reported zone.
            @property
            def key(self):
                return 'Etc/GMT+5'

        site_zone = SiteZone('Etc/GMT+4')
        boundary = int(datetime(2026, 12, 1, 4, tzinfo=timezone.utc).timestamp())
        rows = [self.add_reading(WeatherData, timestamp) for timestamp in (boundary - 1, boundary, boundary + 1800)]
        original = list(WeatherData.objects.order_by('id').values())

        with (
            patch('system.management.commands.createpartitions.timezone.get_default_timezone', return_value=site_zone),
            patch('system.management.commands.createpartitions.timezone.localdate', return_value=date(2027, 2, 1)),
        ):
            audit = self.run_command('--dry-run')
            self.assertIn('default month 2026-11: 1 row(s)', audit)
            self.assertIn('default month 2026-12: 2 row(s)', audit)
            self.assertEqual(audit, self.run_command('--dry-run'))
            self.assertIn('moved 3 row(s)', self.run_command('--repair'))
            self.assertEqual(self.run_command('--check').count('default rows=0'), 2)

        self.assertEqual(list(WeatherData.objects.order_by('id').values()), original)
        with connection.cursor() as cursor:
            cursor.execute('SELECT id, tableoid::regclass::text FROM weather_weatherdata ORDER BY id')
            self.assertEqual(cursor.fetchall(), [
                (rows[0].id, 'weather_weatherdata_2026_11'),
                (rows[1].id, 'weather_weatherdata_2026_12'),
                (rows[2].id, 'weather_weatherdata_2026_12'),
            ])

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
