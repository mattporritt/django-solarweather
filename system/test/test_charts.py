from collections import defaultdict
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from django.db import connection
from django.test import TestCase, override_settings

from solar.models import SolarData
from system.charts import BUCKETS, POINT_LIMIT
from weather.models import WeatherData

ZONE = ZoneInfo('Australia/Melbourne')
DOMAIN_MODELS = (
    ('weather', WeatherData, 'indoor_temp', 'outdoor_temp'),
    ('solar', SolarData, 'inverter_ac_power', 'grid_power_usage_real'),
)


def reference_series(samples, start, width):
    """Calculate the dense chart from the original samples in Python."""
    buckets = defaultdict(list)
    for timestamp, value in samples:
        buckets[(timestamp - start) // width].append((timestamp, value))

    points = []
    previous = None
    for index, bucket in sorted(buckets.items()):
        if previous is not None and index - previous > 1:
            points.append((start + (previous + 1) * width, None))
        known = [(time, value) for time, value in bucket if value is not None]
        unknown = [time for time, value in bucket if value is None]
        if known:
            low = min(known, key=lambda point: (point[1], point[0]))
            high = max(known, key=lambda point: (point[1], point[0]))
            points.extend({low, high})
        if unknown:
            points.append((min(unknown), None))
        previous = index
    return sorted(points)


@override_settings(TIME_ZONE='Australia/Melbourne', WEATHER_SOURCE_ID='chart-weather', SOLAR_SOURCE_ID='chart-solar')
class ChartSeriesTest(TestCase):
    def insert(self, domain, model, metric, second_metric, samples, source=None):
        observations = []
        for timestamp, value, second in samples:
            instant = datetime.fromtimestamp(timestamp, ZONE)
            fields = {metric: value, second_metric: second}
            if domain == 'weather':
                fields['date_utc'] = instant
            observations.append(model(
                time_stamp=timestamp, source_id=source or f'chart-{domain}', quality='partial',
                time_year=instant.year, time_month=instant.month, time_day=instant.day, **fields,
            ))
        model.objects.bulk_create(observations)

    def endpoint_series(self, domain, timestamp, metric):
        results = []
        for history in (0, 1):
            response = self.client.get('/dataajax/', {'dashboard': domain, 'timestamp': timestamp, 'history': history})
            self.assertEqual(response.status_code, 200)
            results.append([tuple(point) for point in response.json()[metric]['daily_trend']])
        self.assertEqual(*results)
        return results[0]

    def test_sparse_irregular_samples_and_empty_buckets(self):
        start = int(datetime(2025, 1, 7, tzinfo=ZONE).timestamp())
        width = 86400 // BUCKETS
        samples = [(start + 3, None, 1), (start + 12, 0, 2), (start + 4 * width + 8, 9, 3)]
        expected = [(start + 3, None), (start + 12, 0), (start + width, None), (start + 4 * width + 8, 9)]
        for domain, model, metric, second_metric in DOMAIN_MODELS:
            with self.subTest(domain=domain):
                self.insert(domain, model, metric, second_metric, samples)
                self.insert(domain, model, metric, second_metric, [(start + 4, 100, 40)], 'other-source')
                self.insert(domain, model, metric, second_metric, [(start - 1, 8, 4), (start + 86400, 8, 4)])
                self.assertEqual(self.endpoint_series(domain, start, metric), expected)

    def test_database_row_budget_for_live_and_history(self):
        start = int(datetime(2025, 1, 7, tzinfo=ZONE).timestamp())
        width = 86400 // BUCKETS
        # Each bucket has distinct extrema, an extra known value and one missing value.
        samples = [
            (start + bucket * width + offset, value, value)
            for bucket in range(BUCKETS)
            for offset, value in enumerate((1, 2, 3, None))
        ]
        self.assertGreater(len(samples), 192)
        for domain, model, metric, second_metric in DOMAIN_MODELS:
            self.insert(domain, model, metric, second_metric, samples)
            for history in (0, 1):
                with self.subTest(domain=domain, history=history):
                    chart_rows = defaultdict(list)

                    def record_chart_rows(execute, sql, params, many, context):
                        result = execute(sql, params, many, context)
                        cursor = context['cursor']
                        columns = tuple(column.name for column in cursor.description or ())
                        for channel in (metric, second_metric):
                            if columns in (('time_stamp', channel), ('chart_bucket', 'time_stamp', channel)):
                                chart_rows[channel].append(cursor.rowcount)
                        return result

                    with connection.execute_wrapper(record_chart_rows):
                        response = self.client.get('/dataajax/', {
                            'dashboard': domain, 'timestamp': start, 'history': history,
                        })
                    self.assertEqual(response.status_code, 200)
                    for channel in (metric, second_metric):
                        self.assertEqual(len(chart_rows[channel]), 1, chart_rows)
                        self.assertGreater(chart_rows[channel][0], 0, chart_rows)
                        self.assertLessEqual(chart_rows[channel][0], 192, chart_rows)

    def test_dense_series_on_short_and_long_days(self):
        for month, day, hours in ((4, 6, 25), (10, 5, 23)):
            local = datetime(2025, month, day, tzinfo=ZONE)
            start = int(local.timestamp())
            stop = int((local + timedelta(days=1)).timestamp())
            self.assertEqual(stop - start, hours * 3600)
            width = (stop - start + BUCKETS - 1) // BUCKETS
            offsets = [
                n + n % 13 for n in range(0, stop - start - 13, 81)
                if not 40 <= n // width <= 44
            ]
            spikes = {10: 1000, 11: -1000}
            samples = []
            for index, offset in enumerate(offsets):
                value = None if index % 23 == 0 else index % 9
                second = None if index % 17 == 0 else 0
                samples.append((start + offset, spikes.get(index, value), second))
            samples.append((stop - 1, 1800, 0))
            for domain, model, metric, second_metric in DOMAIN_MODELS:
                with self.subTest(domain=domain, hours=hours):
                    self.insert(domain, model, metric, second_metric, samples)
                    self.insert(domain, model, metric, second_metric, [(stop, 9999, 9999)])
                    for column, channel in enumerate((metric, second_metric), start=1):
                        expected = reference_series(
                            [(sample[0], sample[column]) for sample in samples], start, width,
                        )
                        points = self.endpoint_series(domain, start, channel)
                        self.assertEqual(points, expected)
                        self.assertLessEqual(len(points), POINT_LIMIT)
                    self.assertIn((stop - 1, 1800), self.endpoint_series(domain, start, metric))
