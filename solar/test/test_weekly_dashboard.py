"""Exercise site-local weekly energy through the live and dated HTTP API."""

from datetime import datetime
from io import StringIO
from unittest.mock import patch
from zoneinfo import ZoneInfo

from django.core.cache import cache
from django.core.management import call_command
from django.test import TransactionTestCase, override_settings

from system.observations import Sample, ingest, source_id
from system.summaries import aggregate_period


SITE = ZoneInfo('Australia/Melbourne')
GENERATED = 'inverter_ac_power'
USED = 'power_consumption'
GRID = 'grid_power_usage_real'
CHANNELS = {GENERATED: 'W', GRID: 'W'}


@override_settings(TIME_ZONE=SITE.key, SOLAR_POLL_SECONDS=20, WEATHER_ADAPTER='')
class WeeklySolarDashboardTests(TransactionTestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)

    def store(self, stamp, generated, grid):
        observed = datetime.fromisoformat(stamp)
        sample = Sample(observed, {GENERATED: generated, GRID: grid})
        ingest('solar', source_id('solar'), CHANNELS, sample, observed)

    def live(self, day):
        local_noon = datetime.fromisoformat(f'{day}T12:00:00').replace(tzinfo=SITE)
        with patch('system.views.now', return_value=local_noon):
            response = self.client.get('/dataajax/', {'dashboard': 'solar'})
        self.assertEqual(response.status_code, 200)
        return response.json()

    def assert_week(self, data, generated, used, measured, hours=168):
        self.assertEqual(data[GENERATED]['week'], generated)
        self.assertEqual(data[USED]['week'], used)
        self.assertEqual(data['energy_coverage']['week'], {
            'period_seconds': hours * 3600, GENERATED: measured, USED: measured,
        })

    def test_live_week_refreshes_after_late_reading_and_cache_rebuild(self):
        day = '2025-02-19'
        self.assert_week(self.live(day), None, None, 0)

        self.store('2025-02-18T12:00:00+11:00', 1800, 3600)
        self.store('2025-02-18T12:00:20+11:00', 1800, 3600)
        # Twenty seconds at 1,800 W generated and 5,400 W used.
        with patch('system.summaries.aggregate_period', wraps=aggregate_period) as aggregate:
            self.assert_week(self.live(day), 10, 30, 20)
            aggregate.assert_called()
            aggregate.reset_mock()
            self.assert_week(self.live(day), 10, 30, 20)
            aggregate.assert_not_called()

        # A late reading doubles the measured duration and changes both cached totals.
        self.store('2025-02-18T11:59:40+11:00', 1800, 3600)
        self.assert_week(self.live(day), 20, 60, 40)
        cache.clear()
        self.assert_week(self.live(day), 20, 60, 40)

        local_noon = datetime(2025, 2, 19, 12, tzinfo=SITE)
        with patch('system.management.commands.rebuildcache.localtime', return_value=local_noon):
            call_command('rebuildcache', stdout=StringIO())
        with patch('system.summaries.aggregate_period', wraps=aggregate_period) as aggregate:
            self.assert_week(self.live(day), 20, 60, 40)
            aggregate.assert_not_called()

    def test_live_and_dated_weeks_agree_across_year_end(self):
        for stamp, generated, grid in (
            ('2024-12-28T23:59:50+11:00', 3600, 1800),
            ('2024-12-29T00:00:10+11:00', 3600, 1800),
            ('2024-12-31T23:59:50+11:00', 1800, 1800),
            ('2025-01-01T00:00:10+11:00', 5400, 1800),
            ('2025-01-04T23:59:40+11:00', 7200, -3600),
            ('2025-01-05T00:00:00+11:00', 7200, -3600),
            ('2025-01-05T00:00:20+11:00', 7200, -3600),
        ):
            self.store(stamp, generated, grid)

        # 29 Dec–4 Jan contains half of the first 20 s, the full New Year
        # ramp and 20 s at the end of Saturday. Those give (10, 15),
        # (20, 30) and (40, 20) Wh respectively for generation and use.
        for day in ('2024-12-29', '2024-12-30', '2025-01-01', '2025-01-04', '2025-01-05'):
            with self.subTest(day=day):
                expected = (40, 20, 20) if day == '2025-01-05' else (70, 65, 50)
                self.assert_week(self.live(day), *expected)
                response = self.client.get('/dataajax/', {'dashboard': 'solar', 'history': '1', 'date': day})
                self.assertEqual(response.status_code, 200)
                self.assert_week(response.json(), *expected)

    def test_live_week_ends_at_local_midnight_after_each_dst_transition(self):
        for sunday, saturday, next_sunday, prior_day, offset, hours in (
            ('2025-04-06', '2025-04-12', '2025-04-13', '2025-04-05', '+10:00', 169),
            ('2025-10-05', '2025-10-11', '2025-10-12', '2025-10-04', '+11:00', 167),
        ):
            with self.subTest(sunday=sunday):
                # In both Melbourne transitions the clocks change at 16:00 UTC.
                self.store(f'{prior_day}T15:59:50+00:00', 3600, 1800)
                self.store(f'{prior_day}T16:00:10+00:00', 3600, 1800)
                self.store(f'{saturday}T23:59:50{offset}', 7200, -3600)
                self.store(f'{next_sunday}T00:00:10{offset}', 7200, -3600)
                self.store(f'{next_sunday}T00:59:10{offset}', 7200, -3600)
                self.store(f'{next_sunday}T00:59:30{offset}', 7200, -3600)

                # 20 s through the clock change adds (20, 30) Wh. The
                # last 10 s of Saturday adds (20, 10) Wh. Sunday adds none.
                self.assert_week(self.live(sunday), 40, 40, 30, hours)
                self.assert_week(self.live(next_sunday), 60, 30, 30)
