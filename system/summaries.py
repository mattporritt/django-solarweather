"""Update and read derived daily reporting rows. Raw observations remain authoritative."""

from datetime import datetime, timedelta, timezone
from itertools import groupby, pairwise
from operator import itemgetter
from uuid import uuid4
from zoneinfo import ZoneInfo
import logging

from django.conf import settings
from django.core.cache import cache
from django.db import connection
from django.db.models import Count, DateField, F, JSONField, Max, Min, Value
from django.utils.timezone import get_default_timezone

from system.energy import BALANCE_METRICS, MAX_GAP_SECONDS, power_intervals
from system.history import calendar_date_ranges, calendar_ranges, period_end, readings_in_ranges
from system.models import DailySummary, SummaryRebuild, SummaryRevision
from system.observations import DOMAINS, SOLAR_CHANNELS, solar_period_start, source_id

logger = logging.getLogger('django')
ONE_DAY = timedelta(days=1)
# Support the legacy arbitrary-channel integral as well as the power metrics.
SOLAR_METRICS = tuple(name for name, channel in SOLAR_CHANNELS.items() if channel.unit != 'Wh')
SAMPLE_FIELDS = ('time_stamp', *SOLAR_METRICS)
BALANCE_COLUMNS = tuple(SOLAR_METRICS.index(name) for name in BALANCE_METRICS)


def source_lock(domain, alias):
    """Serialize a source's inserts and rebuild batches inside their transaction."""
    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 15))", [f'{domain}:{alias}'])


def source_revision(domain, alias):
    return SummaryRevision.objects.filter(domain=domain, source_id=alias).first()


def revise(domain, alias, *, zone, state):
    if state is None:
        SummaryRevision.objects.create(domain=domain, source_id=alias, revision=uuid4(), zones=[zone.key])
    else:
        state.revision = uuid4()
        if zone.key not in state.zones:
            state.zones.append(zone.key)
        state.save(update_fields=('revision', 'zones'))


def observations(domain, alias):
    return DOMAINS[domain][0].objects.filter(source_id=alias)


def archive_days(domain, alias, zone):
    raw = observations(domain, alias)
    first = raw.order_by('time_stamp').values_list('time_stamp', flat=True).first()
    last = raw.order_by('-time_stamp').values_list('time_stamp', flat=True).first()
    if first is None:
        return None
    first_day, last_day = (datetime.fromtimestamp(stamp, zone).date() for stamp in (first, last))
    # A midnight rollback can interleave adjacent dates. Include a date
    # touched only by solar intervals at any supported polling gap.
    max_gap = MAX_GAP_SECONDS if domain == 'solar' else 0
    for day in (first_day - ONE_DAY, last_day + ONE_DAY):
        ranges = [(lower, upper) for lower, upper in calendar_ranges(day, 'day', zone)
                  if first < upper and lower <= last]
        if has_raw_inputs(raw, ranges, max_gap):
            first_day, last_day = min(first_day, day), max(last_day, day)
    return min(first_day, last_day), max(first_day, last_day)


def merge_extrema(target, values, choose):
    for name, value in values.items():
        if value is not None:
            target[name] = choose(target[name], value) if name in target else value


def change_interval(summary, previous, current, ranges, sign=1):
    """Add or remove a clipped interval from its original duration bucket."""
    if previous is None or current is None:
        return
    elapsed = current[0] - previous[0]
    if elapsed > MAX_GAP_SECONDS:
        return
    gap = str(elapsed)
    for seconds, means in power_intervals(previous, current, ranges):
        bucket = summary.intervals.setdefault(gap, {'energy': {}, 'unmatched_seconds': 0})
        energy = bucket['energy']
        for name, mean in zip(SOLAR_METRICS, means):
            if mean is not None:
                wh, covered = energy.get(name, (0, 0))
                covered += sign * seconds
                if covered:
                    energy[name] = (wh + sign * mean * seconds / 3600, covered)
                else:
                    energy.pop(name, None)
        generated, used = (means[index] for index in BALANCE_COLUMNS)
        if (generated is None) != (used is None):
            bucket['unmatched_seconds'] += sign * seconds
        if not energy:
            summary.intervals.pop(gap, None)


def build_day(domain, alias, day, zone):
    """Calculate all channels with the day's extrema and bounded solar neighbours."""
    ranges = calendar_ranges(day, 'day', zone)
    raw = observations(domain, alias)
    channels = DOMAINS[domain][1]
    stats = readings_in_ranges(raw, ranges).aggregate(
        samples=Count('id'), **{
            f'{name}_{suffix}': aggregate(name)
            for name in channels
            for suffix, aggregate in (('min', Min), ('max', Max))
        },
    )
    summary = DailySummary(
        domain=domain, source_id=alias, zone=zone.key, day=day, samples=stats['samples'],
        minimum={name: stats[f'{name}_min'] for name in channels if stats[f'{name}_min'] is not None},
        maximum={name: stats[f'{name}_max'] for name in channels if stats[f'{name}_max'] is not None},
    )
    if domain == 'solar' and ranges:
        # Include neighbours only to clip their intervals. Duplicate legacy
        # observations retain the first value at each timestamp for integration.
        windows = [(lower - MAX_GAP_SECONDS, upper + MAX_GAP_SECONDS) for lower, upper in ranges]
        ordered = readings_in_ranges(raw, windows).order_by('time_stamp', 'id').values_list(*SAMPLE_FIELDS)
        unique = (next(group) for _, group in groupby(ordered.iterator(chunk_size=4000), itemgetter(0)))
        for previous, current in pairwise(unique):
            change_interval(summary, previous, current, ranges)
    return summary


def upsert(summaries):
    DailySummary.objects.bulk_create(
        summaries, update_conflicts=True, update_fields=('samples', 'minimum', 'maximum', 'intervals'),
        unique_fields=('domain', 'source_id', 'zone', 'day'),
    )


def update_for_observation(domain, alias, row):
    """Update extrema and replace the bridged interval after a new sample is stored."""
    stamp = row.time_stamp
    utc_day = datetime.fromtimestamp(stamp, timezone.utc).date()
    dates = [utc_day - ONE_DAY, utc_day, utc_day + ONE_DAY]
    stored = {
        (summary.zone, summary.day): summary
        for summary in DailySummary.objects.filter(domain=domain, source_id=alias, day__in=dates)
    }
    active_zone = get_default_timezone()
    state = source_revision(domain, alias)
    zones = {ZoneInfo(name) for name in state.zones} if state else set()
    zones.add(active_zone)
    previous = current = following = None
    if domain == 'solar':
        raw = observations(domain, alias).values_list(*SAMPLE_FIELDS)
        previous = raw.filter(
            time_stamp__gte=stamp - MAX_GAP_SECONDS, time_stamp__lt=stamp,
        ).order_by('-time_stamp', 'id').first()
        following = raw.filter(
            time_stamp__gt=stamp, time_stamp__lte=stamp + MAX_GAP_SECONDS,
        ).order_by('time_stamp', 'id').first()
        current = (stamp, *(getattr(row, name) for name in SOLAR_METRICS))
    first = previous[0] if previous else stamp
    last = following[0] if following else stamp
    values = {name: getattr(row, name) for name in DOMAINS[domain][1]}
    updates = []
    for zone in zones:
        local_day = datetime.fromtimestamp(stamp, zone).date()
        for day in dates:
            ranges = calendar_ranges(day, 'day', zone)
            if day != local_day and not any(lower < last and first < upper for lower, upper in ranges):
                continue
            summary = stored.get((zone.key, day))
            if summary is None:
                # A newly encountered day may already contain archive data.
                updates.append(build_day(domain, alias, day, zone))
                continue
            if day == local_day:
                summary.samples += 1
                merge_extrema(summary.minimum, values, min)
                merge_extrema(summary.maximum, values, max)
            if domain == 'solar':
                change_interval(summary, previous, following, ranges, sign=-1)
                change_interval(summary, previous, current, ranges)
                change_interval(summary, current, following, ranges)
            updates.append(summary)
    upsert(updates)
    revise(domain, alias, zone=active_zone, state=state)


def date_sequence(start, end):
    for offset in range((end - start).days):
        yield start + offset * ONE_DAY


def missing_ranges(start, end, summaries, zone):
    """Join consecutive unbuilt dates before probing for archived raw data."""
    absent = groupby(date_sequence(start, end), lambda day: day not in summaries)
    for missing, days in absent:
        if missing:
            dates = list(days)
            yield from calendar_date_ranges(dates[0], dates[-1] + ONE_DAY, zone)


def has_raw_inputs(raw, ranges, max_gap):
    """Find observations or bracketing intervals in a local calendar range."""
    if not ranges:
        return False
    if readings_in_ranges(raw, ranges).exists():
        return True
    for lower, upper in ranges:
        if upper - lower >= max_gap:
            continue
        # In a short midnight fold, both ends of an interval can belong to a
        # neighbouring date. Check only the nearest endpoints of such a gap.
        before = raw.filter(time_stamp__gte=upper - max_gap, time_stamp__lt=lower).order_by(
            '-time_stamp',
        ).values_list('time_stamp', flat=True).first()
        if before is not None and raw.filter(time_stamp__gte=upper, time_stamp__lte=before + max_gap).exists():
            return True
    return False


def reporting_snapshot(scope, first, last):
    """Read derived rows and rebuild checkpoints in one PostgreSQL snapshot."""
    summaries = DailySummary.objects.filter(**scope, day__gte=first, day__lt=last).annotate(
        pending_end=Value(None, output_field=DateField()),
    ).values_list('day', 'minimum', 'maximum', 'intervals', 'pending_end')
    pending = SummaryRebuild.objects.filter(
        **scope, next_day__lte=F('end_day'), next_day__lt=last, end_day__gte=first,
    ).annotate(
        minimum=Value(None, output_field=JSONField()), maximum=Value(None, output_field=JSONField()),
        intervals=Value(None, output_field=JSONField()), pending_end=F('end_day'),
    ).values_list('next_day', 'minimum', 'maximum', 'intervals', 'pending_end')
    rows, rebuilds = {}, []
    for day, minimum, maximum, intervals, pending_end in summaries.union(pending, all=True):
        if pending_end is None:
            rows[day] = (minimum, maximum, intervals)
        else:
            rebuilds.append((day, pending_end))
    return rows, rebuilds


def aggregate_period(rows, start, end, zone, metrics, max_gap):
    minimum, maximum = {}, {}
    watt_hours = dict.fromkeys(metrics, 0)
    measured = dict.fromkeys(metrics, 0)
    unmatched_seconds = 0
    for day_minimum, day_maximum, intervals in rows:
        merge_extrema(minimum, day_minimum, min)
        merge_extrema(maximum, day_maximum, max)
        for gap, bucket in intervals.items():
            if int(gap) > max_gap:
                continue
            unmatched_seconds += bucket['unmatched_seconds']
            for name in metrics:
                wh, seconds = bucket['energy'].get(name, (0, 0))
                watt_hours[name] += wh
                measured[name] += seconds

    totals = {name: watt_hours[name] if measured[name] else None for name in metrics}
    ranges = calendar_date_ranges(start, end, zone)
    totals['coverage'] = {'period_seconds': sum(upper - lower for lower, upper in ranges), **measured}
    if metrics == BALANCE_METRICS and end == start + ONE_DAY:
        generated, used = BALANCE_METRICS
        totals['surplus'] = totals[generated] - totals[used] if not unmatched_seconds and measured[generated] else None
    return {'minimum': minimum, 'maximum': maximum, 'totals': totals}


def read_periods(domain, day, periods, *, usecache=True, metrics=()):
    """Read at most one year's daily rows and signal incomplete archive summaries."""
    zone = get_default_timezone()
    alias = source_id(domain)
    max_gap = min(3 * settings.SOLAR_POLL_SECONDS, MAX_GAP_SECONDS)
    key = None
    if usecache and not connection.in_atomic_block:
        revision = SummaryRevision.objects.filter(domain=domain, source_id=alias).values_list('revision', flat=True).first()
        if revision is not None:
            key = ':'.join(map(str, ('daily-summary-v1', domain, alias, zone.key, day, revision, max_gap,
                                     ','.join(periods), ','.join(metrics))))
            try:
                if (cached := cache.get(key)) is not None:
                    return cached
            except Exception:
                logger.warning('Unable to read daily summary cache.', exc_info=True)

    scope = dict(domain=domain, source_id=alias, zone=zone.key)
    starts = {period: solar_period_start(day, period) for period in periods}
    bounds = {period: (start, period_end(start, period)) for period, start in starts.items()}
    first = min(start for start, _ in bounds.values())
    last = max(end for _, end in bounds.values())
    summaries, pending = reporting_snapshot(scope, first, last)
    raw = observations(domain, alias)
    result = {}
    completed_bounds = []
    # A complete larger period already proves that any of its sub-periods has
    # no unbuilt readings. Most refreshes therefore take only one archive probe.
    for period, (start, end) in sorted(bounds.items(), key=lambda entry: entry[1][1] - entry[1][0], reverse=True):
        rows = [summaries[day] for day in date_sequence(start, end) if day in summaries]
        report = result[period] = aggregate_period(rows, start, end, zone, metrics, max_gap)
        if any(start < right + ONE_DAY and left < end for left, right in pending):
            report['complete'] = False
        elif any(left <= start and end <= right for left, right in completed_bounds):
            report['complete'] = True
        else:
            ranges = list(missing_ranges(start, end, summaries, zone))
            report['complete'] = not has_raw_inputs(raw, ranges, max_gap if domain == 'solar' else 0)
            if report['complete']:
                completed_bounds.append((start, end))

    result = {period: result[period] for period in periods}
    if key is not None:
        try:
            cache.set(key, result, 600)
        except Exception:
            logger.warning('Unable to write daily summary cache.', exc_info=True)
    return result
