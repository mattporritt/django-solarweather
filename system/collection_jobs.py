"""Run each scheduled job under a database session lock held by its worker."""

from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, time as wall_time, timedelta
from io import StringIO
from random import uniform
import signal
import time
from uuid import uuid4

from django.conf import settings
from django.core.management import call_command, CommandError
from django.db import DatabaseError, connection, transaction
from django.utils.timezone import get_default_timezone, now

from system.collection_status import record_arrival
from system.models import CollectionState
from system.observations import AdapterUnavailable, InvalidObservation, adapter_class, adapter_path, collect, source_id


@dataclass(frozen=True)
class Job:
    domain: str
    alias: str
    cadence: int
    timeout: int

    @property
    def key(self):
        return {'domain': self.domain, 'source_id': self.alias}

    @property
    def maintenance(self):
        return self.domain == 'partitions'


def job_for(domain):
    if domain == 'partitions':
        return Job(domain, '', 7 * 86400, settings.PARTITION_TIMEOUT_SECONDS)
    if adapter_class(domain).transport != 'pull':
        raise AdapterUnavailable('Source does not support this collection method.')
    return Job(domain, source_id(domain), getattr(settings, f'{domain.upper()}_POLL_SECONDS'),
               getattr(settings, f'{domain.upper()}_POLL_TIMEOUT_SECONDS'))


def enabled_jobs():
    jobs = [job_for('partitions')]
    for domain in ('weather', 'solar'):
        if adapter_path(domain) and adapter_class(domain).transport == 'pull':
            jobs.append(job_for(domain))
    return jobs


@contextmanager
def job_lock(job):
    # Lock and work use the same PostgreSQL session. Session death releases the
    # lock even if the worker is killed. The tag keeps it separate from #17's
    # two-integer transaction lock.
    name = f'solarweather:collection:{job.domain}:{job.alias}'
    with connection.cursor() as cursor:
        cursor.execute('SELECT pg_try_advisory_lock(hashtextextended(%s, 0))', [name])
        locked = cursor.fetchone()[0]
    try:
        yield locked
    finally:
        if locked:
            with connection.cursor() as cursor:
                cursor.execute('SELECT pg_advisory_unlock(hashtextextended(%s, 0))', [name])


class JobStopped(BaseException):
    def __init__(self, code):
        self.code = code


@contextmanager
def deadline(seconds):
    def stop(signum, frame):
        raise JobStopped('timeout' if signum == signal.SIGALRM else 'interrupted')

    previous = {sig: signal.signal(sig, stop) for sig in (signal.SIGTERM, signal.SIGALRM)}
    signal.setitimer(signal.ITIMER_REAL, seconds)
    try:
        yield
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        for sig, handler in previous.items():
            signal.signal(sig, handler)


def next_weekly_check(current):
    tz = get_default_timezone()
    local = current.astimezone(tz)
    monday = local.date() + timedelta(days=(-local.weekday()) % 7)
    scheduled = datetime.combine(monday, wall_time(3), tz)
    if scheduled <= local:
        scheduled += timedelta(weeks=1)
    return scheduled


def retry_delay(cadence, failures):
    ceiling = max(cadence, 300)
    delay = min(ceiling, cadence * 2 ** min(failures, 8))
    return min(ceiling, delay * uniform(0.75, 1))


def maintain_partitions():
    # Always audit, including after a failed apply. Command output is available
    # on demand through the standalone management command.
    try:
        call_command('createpartitions', stdout=StringIO())
    except (CommandError, DatabaseError):
        call_command('createpartitions', check=True, stdout=StringIO())
        raise
    call_command('createpartitions', check=True, stdout=StringIO())


def finish(job, state, error, duration, result=None):
    current = now()
    state.run_id = None
    state.last_finished_at = current
    state.duration_seconds = duration
    state.error = error
    if error:
        state.failures += 1
        if error in ('invalid_reading', 'storage_error'):
            state.rejected += 1
        delay = retry_delay(900 if job.maintenance else job.cadence, state.failures)
        state.next_due_at = current + timedelta(seconds=delay)
    else:
        state.failures = 0
        state.last_success_at = current
        if result is not None:
            record_arrival(state, *result)
        if job.maintenance:
            state.next_due_at = next_weekly_check(current)
        else:
            state.next_due_at = max(current, state.last_started_at + timedelta(seconds=job.cadence))
    state.save()


def execute(job, state, manual):
    started = time.monotonic()
    failure = None
    try:
        with deadline(job.timeout):
            if job.maintenance:
                maintain_partitions()
                finish(job, state, '', time.monotonic() - started)
                return None, ''
            with transaction.atomic():
                result = collect(job.domain, 'pull')
                finish(job, state, '', time.monotonic() - started, result)
            return result, ''
    except JobStopped as exc:
        error = exc.code
    except (AdapterUnavailable, InvalidObservation, CommandError, DatabaseError) as exc:
        failure = exc
        error = failure_code(job, exc)
    except Exception:
        error = 'worker_error'

    # An interrupted transaction can have mutated the Python instance.
    state.refresh_from_db()
    if state.run_id is not None:
        finish(job, state, error, time.monotonic() - started)
    if manual:
        message = str(failure) if isinstance(failure, (AdapterUnavailable, InvalidObservation)) else error
        raise CommandError(message)
    return None, error


def failure_code(job, exc):
    if job.maintenance:
        return 'partition_check_failed'
    if isinstance(exc, InvalidObservation):
        return 'invalid_reading'
    if isinstance(exc, DatabaseError):
        return 'storage_error'
    return 'device_unavailable'


def run_job(job, *, run_id=None, startup=False, manual=False):
    with job_lock(job) as locked:
        if not locked:
            if manual:
                raise CommandError('Another collection job is running for this source.')
            return None, ''
        state, _ = CollectionState.objects.get_or_create(**job.key)
        current = now()
        startup_due = startup and (
            state.last_started_at is None or current - state.last_started_at >= timedelta(minutes=1)
        )
        if state.next_due_at and state.next_due_at > current:
            # A worker can lose its database session while a device read is
            # still active. No entry point may bypass its durable reservation.
            if state.run_id is not None or not (manual or startup_due):
                if manual:
                    raise CommandError('Another collection job is running for this source.')
                return None, ''

        state.last_started_at = current
        state.run_id = run_id or uuid4()
        # Reserve a slot across crashes and replicas until the timeout and
        # supervisor grace have elapsed.
        state.next_due_at = current + timedelta(seconds=job.timeout + 12)
        state.save()
        return execute(job, state, manual)


def record_worker_exit(job, run_id, error):
    with job_lock(job) as locked:
        if locked:
            state = CollectionState.objects.filter(**job.key, run_id=run_id).first()
            if state:
                duration = max(0, (now() - state.last_started_at).total_seconds())
                finish(job, state, error, duration)
