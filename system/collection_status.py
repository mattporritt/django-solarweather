"""Persist collection outcomes and describe freshness independently of readiness."""

from datetime import timedelta
import math
import time

from django.conf import settings
from django.db import DatabaseError, transaction
from django.utils.timezone import now

from system.models import CollectionState
from system.observations import InvalidObservation, adapter_class, adapter_path, collect, readings, source_id


def missed_slots(seconds, cadence, jitter):
    return max(0, math.ceil((seconds - jitter) / cadence) - 1)


def record_arrival(state, row, created, *, track_gaps=False):
    if not created:
        state.duplicates += 1
        return
    if state.latest_observed_at is None or row.time_stamp > state.latest_observed_at:
        state.latest_observed_at = row.time_stamp

    # Receipt order can differ from observation order (or commit order).
    arrival = row.received_at
    previous = state.last_arrival_at
    if previous is not None:
        if arrival <= previous:
            return
        state.last_interval_seconds = (arrival - previous).total_seconds()
        if track_gaps:
            cadence = settings.WEATHER_PUSH_SECONDS
            jitter = settings.WEATHER_PUSH_JITTER_SECONDS
            missed = missed_slots(state.last_interval_seconds, cadence, jitter)
            if missed:
                state.missed_intervals += missed
                state.last_gap_started_at = previous + timedelta(seconds=cadence + jitter)
                state.last_recovered_at = arrival
    state.last_arrival_at = arrival


def record_push(result, started, error=''):
    state, _ = CollectionState.objects.select_for_update().get_or_create(
        domain='weather', source_id=source_id('weather'),
    )
    state.last_finished_at = now()
    state.duration_seconds = time.monotonic() - started
    state.error = error
    if error:
        state.rejected += 1
    else:
        state.last_success_at = state.last_finished_at
        record_arrival(state, *result, track_gaps=True)
    state.save()


def collect_push(payload, started, *, durable=False):
    # A success and its counters become visible in the same commit as the row.
    with transaction.atomic(durable=durable):
        record_push(collect('weather', 'push', payload), started)


def reject_push(started, error):
    try:
        with transaction.atomic():
            record_push(None, started, error)
    except (DatabaseError, InvalidObservation):
        # A database outage or invalid alias prevents persisting the counter.
        pass


def job_status(state):
    error = state.error
    running = state.run_id is not None
    if running and state.next_due_at and state.next_due_at < now():
        running = False
        error = 'interrupted'
    return {
        'state': 'running' if running else 'error' if error else 'ok' if state.last_success_at else 'waiting',
        'last_started_at': state.last_started_at,
        'last_finished_at': state.last_finished_at,
        'last_success_at': state.last_success_at,
        'next_due_at': state.next_due_at,
        'duration_seconds': state.duration_seconds,
        'error': error or None,
    }


def source_status(domain, current):
    alias = source_id(domain)
    adapter = adapter_class(domain)
    state = CollectionState.objects.filter(domain=domain, source_id=alias).first() or CollectionState()
    latest = readings(domain).order_by('-time_stamp', '-id').values_list('time_stamp', flat=True).first()
    age = None if latest is None else max(0, current.timestamp() - latest)
    result = {
        **job_status(state), 'source_id': alias, 'transport': adapter.transport,
        'last_observed_at': latest, 'age_seconds': age,
        'duplicates': state.duplicates, 'rejected': state.rejected,
    }
    if adapter.transport == 'push':
        cadence = settings.WEATHER_PUSH_SECONDS
        jitter = settings.WEATHER_PUSH_JITTER_SECONDS
        arrival_age = None if state.last_arrival_at is None else max(
            0, (current - state.last_arrival_at).total_seconds(),
        )
        missed = missed_slots(arrival_age or 0, cadence, jitter)
        result.update(
            cadence_seconds=cadence, jitter_seconds=jitter,
            stale=max(age or 0, arrival_age or 0) > cadence + jitter,
            last_arrival_at=state.last_arrival_at, arrival_age_seconds=arrival_age,
            last_interval_seconds=state.last_interval_seconds, missed_intervals=state.missed_intervals + missed,
            current_missed_intervals=missed,
            current_gap_started_at=state.last_arrival_at + timedelta(seconds=cadence + jitter) if missed else None,
            last_gap_started_at=state.last_gap_started_at, last_recovered_at=state.last_recovered_at,
        )
    else:
        cadence = getattr(settings, f'{domain.upper()}_POLL_SECONDS')
        result.update(cadence_seconds=cadence, stale=age is not None and age > 3 * cadence)
    return result


def collection_status():
    current = now()
    maintenance = CollectionState.objects.filter(domain='partitions', source_id='').first() or CollectionState()
    return {
        'sources': {domain: source_status(domain, current) for domain in ('weather', 'solar') if adapter_path(domain)},
        'maintenance': {**job_status(maintenance), 'timezone': settings.TIME_ZONE},
    }
