"""Bounded PostgreSQL chart series for a source's local calendar period."""

from django.db.models import BigIntegerField, Count, F, Q, Value, Window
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
    # One ascending sort places the earliest minimum first, the latest maximum
    # last among known values, and the first missing value just after it.
    rows = (
        readings_in_ranges(observations, ranges)
        .annotate(chart_bucket=bucket)
        .alias(
            chart_rank=Window(RowNumber(), partition_by=bucket, order_by=[
                F(metric).asc(nulls_last=True), F('time_stamp').asc(), F('id').asc(),
            ]),
            chart_known=Window(Count(metric), partition_by=bucket),
            chart_count=Window(Count('*')),
        )
        .filter(
            Q(chart_count__lte=SPARSE_LIMIT) | Q(chart_rank=1)
            | Q(chart_rank=F('chart_known')) | Q(chart_rank=F('chart_known') + 1)
        )
        .order_by('chart_bucket', 'time_stamp', 'id')
        .values_list('chart_bucket', 'time_stamp', metric)
    )

    points = []
    previous = None
    for bucket_index, timestamp, value in rows:
        # One null point breaks a line across any run of empty buckets.
        if previous is not None and bucket_index > previous + 1:
            points.append((lower + (previous + 1) * width, None))
        points.append((timestamp, value))
        previous = bucket_index

    return points
