"""Site-local calendar bounds for reporting and partition maintenance."""

from datetime import date, datetime, time, timedelta

from django.db.models import Max, Min, Q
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


def period_end(start, period):
    if period == 'year':
        return start.replace(year=start.year + 1)
    if period == 'month':
        return shift_month(start)
    return start + timedelta(days=7 if period == 'week' else 1)


def midnight_boundary(day, zone):
    """Return the first instant of the date and any subsequent return to the previous date."""
    midnight = datetime.combine(day, time.min, zone)
    first, second = sorted(int(midnight.replace(fold=fold).timestamp()) for fold in (0, 1))
    if first == second:
        return first, None

    # A transition straddles midnight. Find its exact second between the
    # two offset interpretations, including when midnight itself is skipped.
    before, after = first, second
    offset = datetime.fromtimestamp(before, zone).utcoffset()
    while after - before > 1:
        middle = (before + after) // 2
        if datetime.fromtimestamp(middle, zone).utcoffset() == offset:
            before = middle
        else:
            after = middle

    if datetime.fromtimestamp(first, zone).date() < day:
        return after, None
    return first, (after, second) if after < second else None


def period_bounds(start, period, zone):
    """Contiguous partition bounds between the first instants of two dates."""
    return tuple(midnight_boundary(day, zone)[0] for day in (start, period_end(start, period)))


def calendar_ranges(start, period, zone):
    """Exact local-calendar membership, possibly split by a midnight rollback."""
    return calendar_date_ranges(start, period_end(start, period), zone)


def calendar_date_ranges(start, end, zone):
    lower, start_rollback = midnight_boundary(start, zone)
    upper, end_rollback = midnight_boundary(end, zone)
    ranges = []
    if start_rollback:
        ranges.append((lower, start_rollback[0]))
        lower = start_rollback[1]
    if lower < upper:
        ranges.append((lower, upper))
    if end_rollback:
        ranges.append(end_rollback)
    return ranges


def readings_in_ranges(rows, ranges):
    if not ranges:
        return rows.none()
    bounds = Q()
    for lower, upper in ranges:
        bounds |= Q(time_stamp__gte=lower, time_stamp__lt=upper)
    return rows.filter(bounds)


def period_ranges(period, parts):
    start = date(parts['year'], parts['month'] if period != 'year' else 1,
                 parts['day'] if period == 'day' else 1)
    return calendar_ranges(start, period, get_default_timezone())


def period_readings(rows, period, parts):
    """Apply half-open integer bounds so PostgreSQL can prune partitions."""
    return readings_in_ranges(rows, period_ranges(period, parts))
