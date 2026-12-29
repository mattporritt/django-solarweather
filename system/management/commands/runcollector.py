"""Supervise independent collection and maintenance workers."""

from dataclasses import dataclass
import signal
import subprocess
import sys
from threading import Event
import time
from uuid import UUID, uuid4

from django.conf import settings
from django.core.management.base import BaseCommand
from django.db import DatabaseError, connection
from django.utils.timezone import now

from system.collection_jobs import enabled_jobs, Job, record_worker_exit
from system.models import CollectionState


@dataclass
class Worker:
    job: Job
    startup: bool = False
    process: subprocess.Popen | None = None
    run_id: UUID | None = None
    started: float = 0
    check_at: float = 0

    def tick(self, log):
        clock = time.monotonic()
        if self.process is not None:
            status = self.process.poll()
            if status is None:
                if clock < self.started + self.job.timeout + 10:
                    return
                self.process.kill()
                self.process.wait()
                self.exit('timeout', log)
            elif status:
                self.exit('worker_error', log)
            self.process = None
            self.check_at = clock + 1
            return
        if clock < self.check_at:
            return
        state = CollectionState.objects.filter(**self.job.key).values('next_due_at', 'run_id').first()
        current = now()
        if not self.startup and state and state['next_due_at'] and state['next_due_at'] > current:
            remaining = (state['next_due_at'] - current).total_seconds()
            # An active replica can finish and advance the due time before its
            # deadline. Recheck its reservation so failover stays prompt.
            self.check_at = clock + min(1 if state['run_id'] else 60, remaining)
            return

        self.run_id = uuid4()
        command = [sys.executable, str(settings.BASE_DIR / 'manage.py'), 'runcollectionjob',
                   self.job.domain, str(self.run_id)]
        if self.startup:
            command.append('--startup')
        self.process = subprocess.Popen(command, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.startup = False
        self.started = time.monotonic()

    def exit(self, error, log):
        record_worker_exit(self.job, self.run_id, error)
        state = CollectionState.objects.filter(**self.job.key).values_list('error', flat=True).first()
        # Stable codes only. Backoff bounds the rate of repeated failures.
        log(f'Collection job {self.job.domain}: {state or error}')


class Command(BaseCommand):
    help = 'Run scheduled device collection and partition maintenance.'

    def handle(self, *args, **options):
        stopped = Event()
        previous = {sig: signal.signal(sig, lambda *_: stopped.set()) for sig in (signal.SIGTERM, signal.SIGINT)}
        workers = [Worker(job, startup=job.maintenance) for job in enabled_jobs()]
        try:
            while not stopped.is_set():
                try:
                    for worker in workers:
                        if stopped.is_set():
                            break
                        worker.tick(self.stderr.write)
                except DatabaseError:
                    connection.close()
                    self.stderr.write('Collection scheduler: storage unavailable')
                    stopped.wait(10)
                stopped.wait(0.2)
        finally:
            active = [worker for worker in workers if worker.process and worker.process.poll() is None]
            for worker in active:
                worker.process.terminate()
            for worker in active:
                try:
                    worker.process.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    worker.process.kill()
                    worker.process.wait()
                try:
                    record_worker_exit(worker.job, worker.run_id, 'interrupted')
                except DatabaseError:
                    connection.close()
            for sig, handler in previous.items():
                signal.signal(sig, handler)
