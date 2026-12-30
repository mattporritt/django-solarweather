from datetime import datetime, timedelta, timezone
from threading import Event, Thread
import time
from unittest.mock import patch
from urllib.parse import urlencode
from uuid import uuid4

from django.core.management import call_command, CommandError
from django.db import connections, IntegrityError
from django.test import SimpleTestCase, TestCase, TransactionTestCase, override_settings

from system.collection_jobs import Job, job_lock, next_weekly_check, retry_delay, run_job
from system.models import CollectionState
from weather.models import WeatherData


class CollectionScheduleTests(SimpleTestCase):
    @override_settings(TIME_ZONE='Australia/Melbourne')
    def test_weekly_check_uses_local_time_across_daylight_saving(self):
        current = datetime(2026, 9, 27, 17, tzinfo=timezone.utc)
        scheduled = next_weekly_check(current)
        self.assertEqual(scheduled.isoformat(), '2026-10-05T03:00:00+11:00')

    def test_backoff_is_jittered_and_capped(self):
        with patch('system.collection_jobs.uniform', side_effect=(0.75, 1)):
            self.assertEqual(retry_delay(20, 1), 30)
            self.assertEqual(retry_delay(20, 100), 300)


@override_settings(WEATHER_ADAPTER='weather.adapters.EcowittWeatherAdapter', WEATHER_SOURCE_ID='test-push',
                   ECOWITT_PASSKEY='test-credential', WEATHER_PUSH_SECONDS=60, WEATHER_PUSH_JITTER_SECONDS=15,
                   SOLAR_ADAPTER='')
class PushHealthTests(TestCase):
    START = datetime(2026, 12, 29, 12, tzinfo=timezone.utc)

    def upload(self, stamp, received, temp='32', passkey='test-credential'):
        with patch('system.observations.now', return_value=received), patch(
            'system.collection_status.now', return_value=received,
        ):
            return self.client.post('/ecowitt', urlencode({
                'PASSKEY': passkey, 'dateutc': stamp.strftime('%Y-%m-%d %H:%M:%S'), 'tempf': temp,
            }), content_type='application/x-www-form-urlencoded')

    def health(self, current):
        with patch('system.collection_status.now', return_value=current):
            response = self.client.get('/source-health/')
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, 'test-credential')
        self.assertEqual(self.client.get('/healthz/').json(), {'status': 'ok'})
        return response.json()['sources']['weather']

    def test_rejected_delivery_leaves_gap_then_newer_sample_recovers(self):
        first = self.START
        failed = first + timedelta(seconds=60)
        recovered = first + timedelta(seconds=124)
        self.assertEqual(self.health(first)['state'], 'waiting')
        self.assertEqual(self.upload(first, first).status_code, 200)
        self.assertEqual(self.upload(first, first + timedelta(seconds=10)).status_code, 200)
        self.assertEqual(self.upload(first, first, passkey='incorrect').status_code, 403)
        with patch('system.collection_status.collect', side_effect=IntegrityError('test-credential')):
            with self.assertLogs('weather.views', level='ERROR'):
                self.assertEqual(self.upload(failed, failed).status_code, 503)

        self.assertFalse(self.health(first + timedelta(seconds=75))['stale'])
        stale = self.health(first + timedelta(seconds=90))
        self.assertTrue(stale['stale'])
        self.assertEqual(stale['current_missed_intervals'], 1)
        self.assertEqual(stale['error'], 'storage_error')
        self.assertEqual(stale['duplicates'], 1)
        self.assertEqual(stale['rejected'], 1)
        self.assertEqual(stale['age_seconds'], 90)
        self.assertEqual(stale['current_gap_started_at'], '2026-12-29T12:01:15Z')

        self.assertEqual(self.upload(recovered, recovered).status_code, 200)
        self.assertEqual(self.upload(first - timedelta(seconds=30), recovered).status_code, 200)
        status = self.health(recovered)
        self.assertEqual(status['last_interval_seconds'], 124)
        self.assertFalse(status['stale'])
        self.assertIsNone(status['error'])
        self.assertEqual(status['missed_intervals'], 1)
        self.assertEqual(status['current_missed_intervals'], 0)
        self.assertEqual(status['last_recovered_at'], '2026-12-29T12:02:04Z')
        self.assertGreaterEqual(status['duration_seconds'], 0)
        self.assertFalse(WeatherData.objects.filter(time_stamp=int(failed.timestamp())).exists())
        self.assertEqual(WeatherData.objects.get(time_stamp=int(recovered.timestamp())).outdoor_temp, 0)

    def test_late_observations_keep_receipt_cadence_current(self):
        newest = self.START - timedelta(minutes=5)
        for index in range(3):
            observed = newest - timedelta(seconds=60 * index)
            received = self.START + timedelta(seconds=60 * index)
            self.assertEqual(self.upload(observed, received).status_code, 200)

        replayed = received + timedelta(seconds=10)
        self.assertEqual(self.upload(observed, replayed).status_code, 200)
        status = self.health(replayed)
        self.assertEqual(WeatherData.objects.count(), 3)
        self.assertEqual(status['duplicates'], 1)
        self.assertEqual(status['last_observed_at'], int(newest.timestamp()))
        self.assertEqual(status['age_seconds'], 430)
        self.assertTrue(status['stale'])
        self.assertEqual(status['arrival_age_seconds'], 10)
        self.assertEqual(status['last_interval_seconds'], 60)
        self.assertEqual(status['missed_intervals'], 0)
        self.assertEqual(status['current_missed_intervals'], 0)
        self.assertIsNone(status['current_gap_started_at'])


class CollectionWorkerTests(TransactionTestCase):
    def test_startup_waits_for_the_active_reservation_to_expire(self):
        job = Job('partitions', '', 604800, 90)
        current = datetime(2026, 12, 29, 12, tzinfo=timezone.utc)
        expiry = current + timedelta(seconds=30)
        state = CollectionState.objects.create(
            **job.key, run_id=uuid4(), last_started_at=current - timedelta(seconds=72), next_due_at=expiry,
        )
        with patch('system.collection_jobs.maintain_partitions') as maintain:
            with patch('system.collection_jobs.now', return_value=current):
                self.assertEqual(run_job(job, startup=True), (None, ''))
                maintain.assert_not_called()
                state.refresh_from_db()
                self.assertEqual(state.next_due_at, expiry)
            with patch('system.collection_jobs.now', return_value=expiry):
                self.assertEqual(run_job(job, startup=True), (None, ''))
                maintain.assert_called_once()
        state.refresh_from_db()
        self.assertIsNone(state.run_id)
        self.assertEqual(state.last_success_at, expiry)

    @override_settings(SOLAR_ADAPTER='system.test.test_observations.FakeSolar')
    def test_manual_poll_and_replica_use_same_lock(self):
        job = Job('solar', 'legacy-fronius', 20, 1)
        holding = Event()
        release = Event()

        def hold_lock():
            try:
                with job_lock(job) as locked:
                    if locked:
                        holding.set()
                    release.wait(5)
            finally:
                connections.close_all()

        replica = Thread(target=hold_lock)
        replica.start()
        try:
            self.assertTrue(holding.wait(5))
            with self.assertRaisesMessage(CommandError, 'Another collection job'):
                call_command('queryinverter')
            self.assertEqual(run_job(job), (None, ''))
        finally:
            release.set()
            replica.join(timeout=5)
        self.assertFalse(replica.is_alive())
        self.assertFalse(CollectionState.objects.exists())

    def test_timeout_records_backoff_and_never_replays_queued_work(self):
        job = Job('solar', 'solar-test', 3, 1)
        with patch('system.collection_jobs.collect', side_effect=lambda *_: time.sleep(4)) as collect:
            self.assertEqual(run_job(job), (None, 'timeout'))
            self.assertEqual(run_job(job), (None, ''))
            collect.assert_called_once()
        state = CollectionState.objects.get(**job.key)
        self.assertIsNone(state.run_id)
        self.assertEqual(state.error, 'timeout')
        self.assertGreater(state.next_due_at, state.last_finished_at + timedelta(seconds=3))
        self.assertLess(state.duration_seconds, 2)
        with job_lock(job) as locked:
            self.assertTrue(locked)

    def test_partition_failure_does_not_skip_audit(self):
        job = Job('partitions', '', 604800, 3)
        with patch('system.collection_jobs.call_command', side_effect=[CommandError('private'), None]) as command:
            self.assertEqual(run_job(job, startup=True), (None, 'partition_check_failed'))
        self.assertEqual(command.call_count, 2)
        self.assertTrue(command.call_args.kwargs['check'])
        state = CollectionState.objects.get(**job.key)
        self.assertEqual(state.error, 'partition_check_failed')
        self.assertIsNone(state.last_success_at)
