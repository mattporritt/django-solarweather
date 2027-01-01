from datetime import date

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.db.models import F
from django.utils.timezone import get_default_timezone

from system.models import SummaryRebuild
from system.observations import DOMAINS, adapter_path, source_id, validate_source_id
from system.summaries import (
    ONE_DAY, archive_days, build_day, date_sequence, revise, source_lock, source_revision, upsert,
)


def initialise(domain, alias, zone, start, end, restart):
    with transaction.atomic():
        source_lock(domain, alias)
        if start is None:
            # Resume the original range if collection has advanced since an
            # interrupted run with automatically determined bounds.
            if not restart:
                active = SummaryRebuild.objects.filter(
                    domain=domain, source_id=alias, zone=zone.key,
                    next_day__lte=F('end_day'),
                ).order_by('id').first()
                if active:
                    return active
            bounds = archive_days(domain, alias, zone)
            if not bounds:
                return None
            start, end = bounds
        job, created = SummaryRebuild.objects.get_or_create(
            domain=domain, source_id=alias, zone=zone.key, start_day=start, end_day=end,
            defaults={'next_day': start},
        )
        if restart and not created:
            job.next_day = start
            job.save(update_fields=['next_day'])
        if created or restart:
            revise(domain, alias, zone=zone, state=source_revision(domain, alias))
        return job


def advance(job, zone, batch_days):
    with transaction.atomic():
        source_lock(job.domain, job.source_id)
        job.refresh_from_db(fields=['next_day'])
        stop = job.end_day + ONE_DAY
        if job.next_day >= stop:
            return False
        next_day = min(job.next_day + batch_days * ONE_DAY, stop)
        upsert([
            build_day(job.domain, job.source_id, day, zone)
            for day in date_sequence(job.next_day, next_day)
        ])
        job.next_day = next_day
        job.save(update_fields=['next_day'])
        revise(job.domain, job.source_id, zone=zone, state=source_revision(job.domain, job.source_id))
        return True


class Command(BaseCommand):
    help = 'Rebuild source daily summaries from raw observations in resumable date batches.'

    def add_arguments(self, parser):
        parser.add_argument('--domain', choices=('all', *DOMAINS), default='all')
        parser.add_argument('--source', help='Source alias, when rebuilding a single domain.')
        parser.add_argument('--start', type=date.fromisoformat, help='First site-local date (YYYY-MM-DD).')
        parser.add_argument('--end', type=date.fromisoformat, help='Last site-local date, inclusive.')
        parser.add_argument('--batch-days', type=int, default=3, help='Days per transaction (1–31).')
        parser.add_argument('--max-batches', type=int, help='Pause after this many batches per source.')
        parser.add_argument('--restart', action='store_true', help='Recompute all the days in this range.')

    def handle(self, *args, **options):
        domain, alias = options['domain'], options['source']
        start, end = options['start'], options['end']
        batch_days, max_batches = options['batch_days'], options['max_batches']
        if (start is None) != (end is None) or (start is not None and (start > end or end == date.max)):
            raise CommandError('Supply a valid inclusive range with both --start and --end.')
        if not 1 <= batch_days <= 31 or (max_batches is not None and max_batches < 1):
            raise CommandError('Use --batch-days between 1 and 31 and a positive --max-batches.')
        if alias and domain == 'all':
            raise CommandError('Select one --domain when specifying --source.')

        try:
            if domain == 'all':
                sources = {}
                for name in DOMAINS:
                    try:
                        sources[name] = source_id(name)
                    except ValueError:
                        if adapter_path(name):
                            raise
            else:
                sources = {domain: validate_source_id(alias) if alias is not None else source_id(domain)}
        except ValueError as error:
            raise CommandError(str(error)) from error
        zone = get_default_timezone()
        for name, source in sources.items():
            job = initialise(name, source, zone, start, end, options['restart'])
            if job is None:
                if options['verbosity']:
                    self.stdout.write(f'{name} {source} has no observations.')
                continue
            batches = 0
            while max_batches is None or batches < max_batches:
                if not advance(job, zone, batch_days):
                    break
                batches += 1
            state = f'resume from {job.next_day}' if job.next_day <= job.end_day else 'complete'
            if options['verbosity']:
                self.stdout.write(f'{name} {source} {zone.key} {job.start_day} to {job.end_day} {state}.')
