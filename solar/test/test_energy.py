"""Energy in Wh from instantaneous W readings at UTC epoch seconds."""

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from django.core.management import call_command
from django.test import SimpleTestCase, TestCase, override_settings

from solar.models import SolarData as Reading
from solar.solardata import SolarData
from system.observations import Sample, ingest, source_id


GENERATED = 'inverter_ac_power'
USED = 'power_consumption'
GRID = 'grid_power_usage_real'
SITE = ZoneInfo('Australia/Melbourne')


class EnergyTests(SimpleTestCase):
    def test_area(self):
        # The mathematical integral has no device polling policy.
        for samples, expected in (
            ([], None),
            ([(0, 100)], None),
            ([(0, 0), (3600, 0)], 0),
            ([(0, 100), (3600, 100)], 100),
            ([(0, 0), (3600, 1000)], 500),
            ([(0, 1000), (3600, 0)], 500),
            ([(0, -300), (1800, 100)], -50),
            # 15 minutes at a mean of 200 W, then 45 minutes at 300 W.
            ([(3600, 300), (0, 100), (900, 300), (900, 900)], 275),
            ([(0, 100), (0, 200)], None),
            ([(0, 100), (900, None), (3600, 300)], None),
        ):
            with self.subTest(samples=samples):
                rows = [dict(t=t, watts=p) for t, p in samples]
                self.assertEqual(SolarData.get_accumulated_area(rows, 'watts', 't'), expected)


@override_settings(TIME_ZONE=SITE.key, SOLAR_POLL_SECONDS=20)
class PeriodEnergyTests(TestCase):
    def store(self, observed, watts, grid=None):
        channels = {GENERATED: 'W', GRID: 'W'}
        sample = Sample(observed, {GENERATED: watts, GRID: grid})
        ingest('solar', source_id('solar'), channels, sample, observed)

    def energy(self, observed, period='day'):
        return SolarData.get_period_energy(period, SolarData.get_date_obj(observed.timestamp()))

    def test_gap_and_partial_meter_on_both_dashboards(self):
        start = datetime(2025, 1, 1, 12, tzinfo=SITE)
        for seconds, grid in ((0, 60), (60, 60), (121, None), (141, None)):
            self.store(start + timedelta(seconds=seconds), 180, grid)
        for report in (SolarData.get_data, SolarData.get_history):
            data = report(start.timestamp())
            self.assertEqual(data[GENERATED]['day'], 4)
            self.assertEqual(data[USED]['day'], 4)
            self.assertIsNone(data['energy_balance']['day'])
            self.assertEqual(data['energy_coverage']['day'], {
                'period_seconds': 86400, GENERATED: 80, USED: 60,
            })
        with override_settings(SOLAR_POLL_SECONDS=30):
            self.assertAlmostEqual(self.energy(start)[GENERATED], 7.05)

    def test_split_midnight_ramp_across_month_and_year(self):
        midnight = datetime(2025, 1, 1, tzinfo=SITE)
        before = midnight - timedelta(seconds=10)
        self.store(before, 0, 0)
        self.store(midnight + timedelta(seconds=10), 3600, 0)
        # The two ten-second pieces average 900 W and 2700 W respectively.
        for period in ('day', 'month', 'year'):
            self.assertEqual(self.energy(before, period)[GENERATED], 2.5)
            self.assertEqual(self.energy(midnight, period)[GENERATED], 7.5)
        self.assertEqual(self.energy(midnight, 'week')[GENERATED], 10)
        self.assertEqual(SolarData.get_trend(GENERATED, 'day', SolarData.get_date_obj(before.timestamp())),
                         [(int(before.timestamp()), 0)])
        self.assertEqual(Reading.objects.count(), 2)

    def test_legacy_collision_uses_first_row_without_removing_either(self):
        start = datetime(2025, 1, 1, 12, tzinfo=SITE)
        for seconds, generated in ((0, 180), (20, 180), (20, 900), (40, 180)):
            Reading.objects.create(
                time_stamp=int(start.timestamp()) + seconds, time_year=2025, time_month=1, time_day=1,
                inverter_ac_power=generated,
            )
        call_command('rebuildsummaries', domain='solar', verbosity=0)
        total = self.energy(start)
        self.assertEqual(total[GENERATED], 2)
        self.assertIsNone(total[USED])
        self.assertIsNone(total['surplus'])
        self.assertEqual(Reading.objects.count(), 4)

    def test_equal_durations_on_different_intervals_have_no_balance(self):
        start = datetime(2025, 1, 1, 12, tzinfo=SITE)
        for seconds, generated, used in ((0, 180, None), (20, 180, 180), (40, None, 180)):
            Reading.objects.create(
                time_stamp=int(start.timestamp()) + seconds, time_year=2025, time_month=1, time_day=1,
                inverter_ac_power=generated, power_consumption=used,
            )
        call_command('rebuildsummaries', domain='solar', verbosity=0)
        energy = self.energy(start)
        self.assertEqual((energy[GENERATED], energy[USED]), (1, 1))
        self.assertIsNone(energy['surplus'])

    def test_weekly_balance_across_year_end(self):
        sunday = datetime(2024, 12, 29, tzinfo=SITE)
        for offset, grid in ((0, -90), (1, 180), (6, -90), (7, 360)):
            start = sunday + timedelta(days=offset, hours=12)
            self.store(start, 360, grid)
            self.store(start + timedelta(seconds=20), 360, grid)
            self.assertEqual(self.energy(start)['surplus'], -grid / 180)
            parts = SolarData.get_date_obj(start.timestamp())
            self.assertEqual(SolarData.get_accumulated(GRID, 'day', parts), grid / 180)
        for offset in (0, 1, 3, 6, 7):
            day = sunday + timedelta(days=offset)
            for report in (SolarData.get_data, SolarData.get_history):
                data = report(day.timestamp())
                self.assertEqual(data[GENERATED]['week'], 6 if offset < 7 else 2)
                self.assertEqual(data[USED]['week'], 6 if offset < 7 else 4)

    @override_settings(SOLAR_POLL_SECONDS=3600)
    def test_short_and_long_days_use_elapsed_utc_seconds(self):
        for month, day, hours in ((4, 6, 25), (10, 5, 23)):
            midnight = datetime(2025, month, day, tzinfo=SITE)
            for hour in range(hours + 1):
                instant = datetime.fromtimestamp(midnight.timestamp() + hour * 3600, SITE)
                self.store(instant, 100, 0)
            total = self.energy(midnight)
            self.assertEqual(total[GENERATED], hours * 100)
            self.assertEqual(total['coverage']['period_seconds'], hours * 3600)
            self.assertEqual(total['coverage'][GENERATED], hours * 3600)
            self.assertIsNone(self.energy(midnight + timedelta(days=1))[GENERATED])
