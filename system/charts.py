"""Bounded PostgreSQL chart series for a source's local calendar period."""

from django.db.models import BigIntegerField, Count, F, Min, Q, Value, Window
from django.db.models.functions import Cast, RowNumber

from system.history import period_ranges, readings_in_ranges

BUCKETS = 64
SPARSE_LIMIT = 192
POINT_LIMIT = SPARSE_LIMIT + BUCKETS - 1


def chart_series(observations, metric, period, parts):
    """Keep sparse samples and select dense bucket extrema before fetching rows."""
    if period not in ('day', 'month', 'year'):
        return []

    ranges = period_ranges(period, parts)
    if not ranges:
        return []

    lower, upper = ranges[0][0], ranges[-1][1]
    width = (upper - lower + BUCKETS - 1) // BUCKETS
    bucket = (Cast('time_stamp', BigIntegerField()) - Value(lower)) / Value(width)
    missing = Q(**{f'{metric}__isnull': True})
    rows = (
        readings_in_ranges(observations, ranges)
        .annotate(chart_bucket=bucket)
        .alias(
            chart_min=Window(RowNumber(), partition_by=bucket, order_by=[
                F(metric).asc(nulls_last=True), F('time_stamp').asc(), F('id').asc(),
            ]),
            chart_max=Window(RowNumber(), partition_by=bucket, order_by=[
                F(metric).desc(nulls_last=True), F('time_stamp').desc(), F('id').desc(),
            ]),
        )
        .annotate(
            chart_count=Window(Count('*')),
            chart_missing=Window(Min('time_stamp', filter=missing), partition_by=bucket),
        )
        .filter(Q(chart_count__lte=SPARSE_LIMIT) | Q(chart_min=1) | Q(chart_max=1))
        .order_by('chart_bucket', 'time_stamp', 'id')
        .values_list('chart_bucket', 'time_stamp', metric, 'chart_count', 'chart_missing')
    )

    points = []
    previous = None
    for bucket_index, timestamp, value, count, first_missing in rows:
        # One null point breaks a line across any run of empty buckets.
        if previous is not None and bucket_index > previous + 1:
            points.append((lower + (previous + 1) * width, None))
        if bucket_index != previous and count > SPARSE_LIMIT and first_missing is not None:
            points.append((first_missing, None))
        if count <= SPARSE_LIMIT or value is not None:
            points.append((timestamp, value))
        previous = bucket_index

    return sorted(points, key=lambda point: point[0])
