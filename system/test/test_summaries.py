from datetime import date, datetime, timedelta, timezone
from io import StringIO
from itertools import pairwise
from unittest.mock import patch
from zoneinfo import ZoneInfo

from django.core.management import call_command
from django.db import connection
from django.test import TestCase, TransactionTestCase, override_settings
from django.test.utils import CaptureQueriesContext

from solar.models import SolarData
from system.energy import BALANCE_METRICS
from system.models import DailySummary, SummaryRebuild, SummaryRevision
from system.observations import Sample, ingest, source_id
from system.summaries import read_periods
from weather.models import WeatherData

ZONE = ZoneInfo('Australia/Melbourne')
GENERATION, CONSUMPTION = BALANCE_METRICS
PERIODS = ('day', 'week', 'month', 'year')
CHANNELS = {GENERATION: 'W', CONSUMPTION: 'W'}
TEMP = 'outdoor_temp'


def local(year, month, day, hour=0, minute=0, second=0, *, fold=0):
    return int(datetime(year, month, day, hour, minute, second, tzinfo=ZONE, fold=fold).timestamp())


def window(period, day):
    if period == 'day':
        return lambda when: when == day
    if period == 'week':
        starts = day - timedelta(days=(day.toordinal() % 7))
        return lambda when: 0 <= (when - starts).days < 7
    if period == 'month':
        return lambda when: (when.year, when.month) == (day.year, day.month)
    return lambda when: when.year == day.year


def raw_reference(samples, include, gap):
    """Assign each measured second to its exact civil day before summing."""
    unique = {}
    for stamp, *channels in sorted(samples, key=lambda row: row[0]):
        unique.setdefault(stamp, channels)
    totals, coverage = [0, 0], [0, 0]
    matching = True
    for (start, initial), (end, final) in pairwise(unique.items()):
        if end - start > gap:
            continue
        for stamp in range(start, end):
            if not include(datetime.fromtimestamp(stamp, ZONE).date()):
                continue
            measured = [a is not None and b is not None for a, b in zip(initial, final)]
            matching &= measured[0] == measured[1]
            for index, (a, b) in enumerate(zip(initial, final)):
                if measured[index]:
                    at_mid_second = (stamp + 0.5 - start) / (end - start)
                    totals[index] += ((1 - at_mid_second) * a + at_mid_second * b) / 3600
                    coverage[index] += 1
    return [total if seconds else None for total, seconds in zip(totals, coverage)], coverage, matching


def inserted(model, stamp, **values):
    local_time = datetime.fromtimestamp(stamp, ZONE)
    return model.objects.create(
        time_stamp=stamp, time_year=2000, time_month=1, time_day=1, source_id=source_id(
            'weather' if model is WeatherData else 'solar',
        ), **({'date_utc': local_time} if model is WeatherData else {}), **values,
    )


@override_settings(TIME_ZONE=ZONE.key, SOLAR_POLL_SECONDS=20)
class DailySummaryTests(TestCase):
    def assert_raw(self, day, samples, first_day_seconds=86400):
        reports = read_periods('solar', day, PERIODS, usecache=False, metrics=BALANCE_METRICS)
        for period, report in reports.items():
            with self.subTest(day=day, period=period):
                include = window(period, day)
                values, coverage, matching = raw_reference(samples, include, 60)
                totals = report['totals']
                for index, metric in enumerate(BALANCE_METRICS):
                    if values[index] is None:
                        self.assertIsNone(totals[metric])
                    else:
                        self.assertAlmostEqual(totals[metric], values[index], places=9)
                    self.assertEqual(totals['coverage'][metric], coverage[index])
                    extrema = [sample[index + 1] for sample in samples if sample[index + 1] is not None
                               and include(datetime.fromtimestamp(sample[0], ZONE).date())]
                    self.assertEqual(report['minimum'].get(metric), min(extrema, default=None))
                    self.assertEqual(report['maximum'].get(metric), max(extrema, default=None))
                if period == 'day':
                    self.assertEqual(totals['coverage']['period_seconds'], first_day_seconds)
                    if values[0] is not None and matching:
                        self.assertAlmostEqual(totals['surplus'], values[0] - values[1], places=9)
                    else:
                        self.assertIsNone(totals['surplus'])

    def test_archive_matches_raw_at_dst_and_sunday_year_boundary(self):
        first_fold, second_fold = (local(2025, 4, 6, 2, 15, fold=fold) for fold in (0, 1))
        spring = local(2025, 10, 5, 3)
        midnight = local(2025, 1, 1)
        sunday = local(2024, 12, 29)
        samples = [
            (sunday - 10, 0, 20), (sunday + 10, 60, 60),
            (midnight - 5, 180, 60), (midnight + 15, 360, 120), (midnight + 35, 0, 60),
            (first_fold, 70, None), (first_fold + 20, 140, 0),
            (second_fold, 10, 20), (second_fold + 25, 8, 10), (second_fold + 25, 900, 200),
            (spring - 10, 44, 55), (spring + 10, 88, 110), (spring + 50, 0, 0),
        ]
        temperatures = [(stamp, 0 if index % 2 else index) for index, (stamp, _, _) in enumerate(samples)]
        for stamp, generation, consumption in samples:
            inserted(SolarData, stamp, **{GENERATION: generation, CONSUMPTION: consumption})
        for stamp, temperature in temperatures:
            inserted(WeatherData, stamp, **{TEMP: temperature})

        call_command('rebuildsummaries', start=date(2024, 12, 28), end=date(2025, 10, 6), batch_days=31, verbosity=0)
        for day, seconds in ((date(2024, 12, 28), 86400), (date(2024, 12, 29), 86400),
                             (date(2025, 1, 1), 86400), (date(2025, 1, 3), 86400),
                             (date(2025, 4, 6), 90000), (date(2025, 10, 5), 82800)):
            self.assert_raw(day, samples, seconds)
            for period, report in read_periods('weather', day, PERIODS, usecache=False).items():
                include = window(period, day)
                expected = [value for stamp, value in temperatures if include(datetime.fromtimestamp(stamp, ZONE).date())]
                self.assertEqual(report['minimum'].get(TEMP), min(expected, default=None))
                self.assertEqual(report['maximum'].get(TEMP), max(expected, default=None))
                self.assertTrue(report['complete'])

    def test_late_sample_replaces_the_bridge_across_midnight_and_replay_is_noop(self):
        midnight = local(2025, 1, 1)

        def store(seconds, generation, consumption):
            stamp = midnight + seconds
            instant = datetime.fromtimestamp(stamp, timezone.utc)
            return ingest('solar', source_id('solar'), CHANNELS,
                          Sample(instant, {GENERATION: generation, CONSUMPTION: consumption}), instant)

        store(-20, 0, 100)
        store(20, 120, 100)
        store(0, 180, None)
        points = [(midnight - 20, 0, 100), (midnight, 180, None), (midnight + 20, 120, 100)]
        for day in (date(2024, 12, 31), date(2025, 1, 1)):
            self.assert_raw(day, points)
        revision = SummaryRevision.objects.get(domain='solar').revision
        self.assertFalse(store(0, 9000, 500)[1])
        self.assertEqual(SummaryRevision.objects.get(domain='solar').revision, revision)
        self.assertEqual(DailySummary.objects.count(), 2)

    @override_settings(TIME_ZONE='America/Goose_Bay', SOLAR_POLL_SECONDS=60)
    def test_raw_neighbours_can_straddle_a_date_with_no_observation(self):
        zone = ZoneInfo('America/Goose_Bay')
        day = date(2009, 11, 1)
        midnight = int(datetime(2009, 11, 1, tzinfo=zone).timestamp())
        for stamp in (midnight - 30, midnight + 90):
            reading = inserted(SolarData, stamp, **{GENERATION: 120})
            self.assertEqual(datetime.fromtimestamp(reading.time_stamp, zone).date(), day - timedelta(days=1))
        before = read_periods('solar', day, ('day',), metrics=BALANCE_METRICS)['day']
        self.assertFalse(before['complete'])
        # A later poll-gap change can use the interval even if it was too
        # long for the settings in effect during the rebuild.
        with override_settings(SOLAR_POLL_SECONDS=20):
            call_command('rebuildsummaries', domain='solar', verbosity=0)
        job = SummaryRebuild.objects.get(domain='solar')
        self.assertEqual((job.start_day, job.end_day), (date(2009, 10, 31), day))
        self.assertEqual(DailySummary.objects.get(domain='solar', day=day).samples, 0)
        after = read_periods('solar', day, ('day',), metrics=BALANCE_METRICS)['day']
        self.assertTrue(after['complete'])
        self.assertEqual(after['totals'][GENERATION], 2)
        self.assertEqual(after['totals']['coverage'][GENERATION], 60)

    def test_dashboard_period_reads_daily_rows_without_raw_aggregates(self):
        start, end = date(2025, 1, 1), date(2025, 1, 31)
        inserted(SolarData, local(2025, 1, 31, 12), **{GENERATION: 17})
        call_command('rebuildsummaries', domain='solar', start=start, end=end, verbosity=0)
        for history in (0, 1):
            with CaptureQueriesContext(connection) as queries:
                data = self.client.get('/dataajax/', {
                    'dashboard': 'solar', 'date': end, 'history': history,
                }).json()
            self.assertEqual(data['summary_complete'], dict.fromkeys(('day', 'week', 'month'), True))
            self.assertLessEqual(len(queries), 10)
            self.assertEqual(sum('FROM "system_dailysummary"' in item['sql'] for item in queries), 1)
            self.assertFalse(any('MAX(' in item['sql'] or 'MIN(' in item['sql'] for item in queries))


@override_settings(TIME_ZONE=ZONE.key, SOLAR_POLL_SECONDS=20)
class SummaryRebuildTests(TransactionTestCase):
    def test_restart_and_interrupted_batch_are_visible_and_resume_idempotently(self):
        start, end = date(2025, 1, 2), date(2025, 1, 6)
        for day in (2, 4, 6):
            for second in (0, 20):
                inserted(SolarData, local(2025, 1, day, 12, second=second), **{GENERATION: 180, CONSUMPTION: 360})
            inserted(WeatherData, local(2025, 1, day, 12), **{TEMP: day})

        def read(domain, day):
            return self.client.get('/dataajax/', {'dashboard': domain, 'date': day, 'history': 1}).json()

        self.assertFalse(read('solar', end)['summary_complete']['month'])
        self.assertFalse(read('weather', end)['summary_complete']['day'])
        args = {'start': start, 'end': end, 'batch_days': 2, 'stdout': StringIO()}
        call_command('rebuildsummaries', max_batches=1, **args)
        self.assertTrue(read('weather', start)['summary_complete']['day'])
        self.assertFalse(read('weather', date(2025, 1, 5))['summary_complete']['day'])
        self.assertEqual(read('solar', end)[GENERATION]['month'], 1)

        from system.management.commands.rebuildsummaries import build_day

        def interrupted(domain, alias, day, zone):
            if day == date(2025, 1, 5):
                raise RuntimeError('simulated interruption')
            return build_day(domain, alias, day, zone)

        with patch('system.management.commands.rebuildsummaries.build_day', side_effect=interrupted):
            with self.assertRaisesMessage(RuntimeError, 'simulated interruption'):
                call_command('rebuildsummaries', **args)
        self.assertEqual(set(SummaryRebuild.objects.values_list('next_day', flat=True)), {date(2025, 1, 4)})
        self.assertEqual(DailySummary.objects.count(), 4)
        self.assertFalse(read('solar', end)['summary_complete']['month'])

        call_command('rebuildsummaries', **args)
        totals = read('solar', end)
        self.assertTrue(totals['summary_complete']['month'])
        self.assertEqual(totals[GENERATION]['month'], 3)
        self.assertEqual(totals[CONSUMPTION]['month'], 6)
        self.assertTrue(read('weather', end)['summary_complete']['day'])
        revisions = list(SummaryRevision.objects.order_by('domain').values_list('revision', flat=True))
        call_command('rebuildsummaries', **args)
        self.assertEqual(list(SummaryRevision.objects.order_by('domain').values_list('revision', flat=True)), revisions)

        call_command('rebuildsummaries', domain='solar', restart=True, max_batches=1, **args)
        self.assertFalse(read('solar', end)['summary_complete']['month'])
        call_command('rebuildsummaries', **args)
        self.assertEqual(read('solar', end), totals)

    def test_completion_during_a_restart_does_not_mark_stale_totals_complete(self):
        start, end = date(2025, 1, 2), date(2025, 1, 3)
        arguments = {'domain': 'solar', 'start': start, 'end': end, 'batch_days': 1, 'verbosity': 0}
        for second in (0, 20):
            inserted(SolarData, local(2025, 1, 3, 12, second=second), **{GENERATION: 180})
        call_command('rebuildsummaries', **arguments)
        inserted(SolarData, local(2025, 1, 3, 12, second=40), **{GENERATION: 180})
        call_command('rebuildsummaries', restart=True, max_batches=1, **arguments)
        completed = False

        def finish_after_read(execute, sql, params, many, context):
            nonlocal completed
            result = execute(sql, params, many, context)
            if not completed and 'FROM "system_dailysummary"' in sql:
                completed = True
                call_command('rebuildsummaries', **arguments)
            return result

        with connection.execute_wrapper(finish_after_read):
            before = read_periods('solar', end, ('day',), usecache=False, metrics=BALANCE_METRICS)['day']
        self.assertTrue(completed)
        self.assertEqual(before['totals'][GENERATION], 1)
        self.assertFalse(before['complete'])
        after = read_periods('solar', end, ('day',), usecache=False, metrics=BALANCE_METRICS)['day']
        self.assertEqual(after['totals'][GENERATION], 2)
        self.assertTrue(after['complete'])
