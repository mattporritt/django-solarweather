"""Worker entry point used by the collection scheduler."""

from uuid import UUID

from django.core.management.base import BaseCommand, CommandError

from system.collection_jobs import job_for, run_job


class Command(BaseCommand):
    help = 'Run one due collection or partition job. Intended for the scheduler.'
    requires_system_checks = []

    def add_arguments(self, parser):
        parser.add_argument('domain', choices=('solar', 'weather', 'partitions'))
        parser.add_argument('run_id', type=UUID)
        parser.add_argument('--startup', action='store_true')

    def handle(self, *args, domain, run_id, startup, **options):
        _, error = run_job(job_for(domain), run_id=run_id, startup=startup and domain == 'partitions')
        if error:
            raise CommandError(error)
