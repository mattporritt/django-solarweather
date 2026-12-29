"""Site-local calendar bounds for reporting and partition maintenance."""

from datetime import date, datetime, time, timedelta

from django.db.models import Max, Min
from django.utils.timezone import get_default_timezone


def date_range(readings):
    """Read both bounds in one query, independently for each dashboard."""
    bounds = readings.aggregate(first=Min("time_stamp"), last=Max("time_stamp"))
    if bounds["first"] is None:
        return {"minimum": "", "maximum": "", "value": ""}

    zone = get_default_timezone()
    first = datetime.fromtimestamp(bounds["first"], zone).date()
    last = datetime.fromtimestamp(bounds["last"], zone).date()
    return {"minimum": first.isoformat(), "maximum": last.isoformat(), "value": last.isoformat()}


def shift_month(month):
    year, offset = divmod(month.month, 12)
    return month.replace(year=month.year + year, month=offset + 1, day=1)


def period_bounds(start, period, zone):
    """Unix seconds bounding a local calendar period from its first date."""
    if period == 'year':
        end = start.replace(year=start.year + 1)
    elif period == 'month':
        end = shift_month(start)
    else:
        end = start + timedelta(days=7 if period == 'week' else 1)
    return tuple(int(datetime.combine(day, time.min, zone).timestamp()) for day in (start, end))


def period_readings(rows, period, parts):
    """Apply half-open integer bounds so PostgreSQL can prune partitions."""
    start = date(parts['year'], parts['month'] if period != 'year' else 1,
                 parts['day'] if period == 'day' else 1)
    lo, hi = period_bounds(start, period, get_default_timezone())
    return rows.filter(time_stamp__gte=lo, time_stamp__lt=hi)
