# ==============================================================================
#
# This file is part of SolarWeather.
#
# SolarWeather is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# SolarWeather is distributed  WITHOUT ANY WARRANTY:
# without even the implied warranty of MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.
# See the GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with this software.  If not, see <http://www.gnu.org/licenses/>.
# ==============================================================================

# ==============================================================================
#
# @author Matthew Porritt
# @copyright  2021 onwards Matthew Porritt (mattp@catalyst-au.net)
# @license    http://www.gnu.org/copyleft/gpl.html GNU GPL v3 or later
# ==============================================================================

from collections import Counter
from datetime import datetime
import re

from django.core.management.base import BaseCommand, CommandError
from django.db import connection, transaction
from django.utils import timezone
from psycopg import sql

from solar.models import SolarData
from system.history import midnight_boundary, period_bounds, shift_month
from weather.models import WeatherData


# Normalize unbounded catalog values to the effective half-open integer domain.
MIN_TIMESTAMP = -(2**31)
TIMESTAMP_STOP = 2**31
RANGE_BOUND = re.compile(r"FOR VALUES FROM \((MINVALUE|'?-?\d+'?)\) TO \((MAXVALUE|'?-?\d+'?)\)")
MAINTENANCE_LOCK = (173510039, 17)


def month_at(timestamp, tz):
    """Find the physical month even if the clock returned to the previous one."""
    month = datetime.fromtimestamp(timestamp, tz).date().replace(day=1)
    following = shift_month(month)
    if timestamp >= midnight_boundary(following, tz)[0]:
        return following
    return month


def month_bounds(month, tz):
    lower, upper = period_bounds(month, 'month', tz)
    return max(lower, MIN_TIMESTAMP), min(upper, TIMESTAMP_STOP)


def partitions(cursor, parent):
    cursor.execute("""
        SELECT child.relname, ns.nspname, child.relkind, pg_get_expr(child.relpartbound, child.oid)
        FROM pg_inherits
        JOIN pg_class AS child ON child.oid = inhrelid
        JOIN pg_namespace AS ns ON ns.oid = child.relnamespace
        WHERE inhparent = %s::regclass
    """, [parent])
    default = None
    ranges = {}
    for name, schema, kind, bound in cursor.fetchall():
        child = sql.Identifier(schema, name).as_string()
        if kind != 'r':
            raise CommandError(f'{parent}: unsupported partition type for {child}.')
        if bound == 'DEFAULT':
            default = child
        elif match := RANGE_BOUND.fullmatch(bound):
            lower, upper = match.groups()
            lower = MIN_TIMESTAMP if lower == 'MINVALUE' else int(lower.strip("'"))
            upper = TIMESTAMP_STOP if upper == 'MAXVALUE' else int(upper.strip("'"))
            ranges[lower, upper] = child
        else:
            raise CommandError(f'{parent}: unsupported bounds for {child}: {bound}.')
    if default is None:
        raise CommandError(f'{parent}: expected a default partition.')
    return default, ranges


def default_row_counts(cursor, default, tz):
    """Group default rows by the same boundaries PostgreSQL will route them to."""
    cursor.execute(f"""
        SELECT date_trunc('month', to_timestamp(time_stamp) AT TIME ZONE %s)::date,
               count(*), max(time_stamp)
        FROM ONLY {default} GROUP BY 1 ORDER BY 1
    """, [tz.key])
    counts = Counter()
    for month, count, latest in cursor.fetchall():
        following = shift_month(month)
        _, rollback = midnight_boundary(following, tz)
        if rollback and latest >= rollback[0]:
            # Only the repeated part of the previous calendar month belongs
            # to the next physical partition.
            cursor.execute(f'SELECT count(*) FROM ONLY {default} WHERE time_stamp >= %s AND time_stamp < %s',
                           rollback)
            moved = cursor.fetchone()[0]
            counts[following] += moved
            count -= moved
        if count:
            counts[month] += count
    return counts


def uncovered(ranges, start, end):
    """Yield gaps within the audit horizon, including partial months."""
    for lower, upper in sorted(ranges):
        if start < lower:
            yield start, lower
        start = max(start, upper)
    if start < end:
        yield start, end


class Command(BaseCommand):
    help = 'Audit and maintain exact monthly partitions for both observation tables.'

    def add_arguments(self, parser):
        mode = parser.add_mutually_exclusive_group()
        mode.add_argument('--dry', '--dry-run', '-d', action='store_true', help='Print the plan without writing.')
        mode.add_argument('--check', action='store_true', help='Audit and fail if maintenance is needed.')
        mode.add_argument('--repair', action='store_true', help='Move default rows and replace legacy ranges.')

    def handle(self, *args, dry, check, repair, **options):
        audit = dry or check
        tz = timezone.get_default_timezone()
        current = timezone.localdate(timezone=tz).replace(day=1)
        pending = False
        with transaction.atomic(), connection.cursor() as cursor:
            if audit:
                cursor.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY')
            cursor.execute("SET LOCAL lock_timeout = '5s'")
            cursor.execute('SELECT pg_try_advisory_xact_lock(%s, %s)', MAINTENANCE_LOCK)
            if not cursor.fetchone()[0]:
                raise CommandError('Another partition maintenance command is running.')

            for model in (SolarData, WeatherData):
                parent = connection.ops.quote_name(model._meta.db_table)
                if not audit:
                    # Hold through row moves and DDL. Inserts must see either the
                    # whole old layout or the whole new layout.
                    cursor.execute(f'LOCK TABLE {parent} IN ACCESS EXCLUSIVE MODE')
                pending |= self.maintain(cursor, model, parent, current, tz, audit, repair)

            if check and pending:
                raise CommandError('Partition maintenance is required. Review the audit above.')

    def maintain(self, cursor, model, parent, current, tz, audit, repair):
        default, existing = partitions(cursor, parent)
        default_months = default_row_counts(cursor, default, tz)
        default_count = sum(default_months.values())
        months = {current, shift_month(current), *default_months}
        legacy = {}
        for bounds, child in sorted(existing.items()):
            lower, upper = bounds
            month = month_at(lower, tz)
            if month_bounds(month, tz) != bounds:
                legacy[bounds] = child
                while month_bounds(month, tz)[0] < upper:
                    months.add(month)
                    month = shift_month(month)

        wanted = {month_bounds(month, tz): month for month in months}
        wanted = {bounds: month for bounds, month in wanted.items() if bounds[0] < bounds[1]}
        missing = {bounds: month for bounds, month in sorted(wanted.items()) if bounds not in existing}

        self.stdout.write(f'{parent}: default rows={default_count}, timezone={tz.key}')
        for month, count in sorted(default_months.items()):
            self.stdout.write(f'  default month {month:%Y-%m}: {count} row(s)')
        horizon = existing.keys() | wanted.keys()
        if horizon:
            start = min(lower for lower, _ in horizon)
            end = max(upper for _, upper in horizon)
            for lower, upper in uncovered(existing, start, end):
                self.stdout.write(f'  uncovered [{lower}, {upper})')
        for (lower, upper), child in legacy.items():
            overlaps = ', '.join(f'{month:%Y-%m}' for (start, end), month in missing.items()
                                 if start < upper and lower < end)
            self.stdout.write(f'  legacy {child} [{lower}, {upper}) overlaps planned {overlaps}')
        for (lower, upper), month in missing.items():
            self.stdout.write(f'  planned {month:%Y-%m} [{lower}, {upper})')

        if audit:
            return bool(missing or default_count)
        if not missing:
            if repair and default_count:
                raise CommandError(f'{parent}: default rows remain despite full month coverage.')
            return False
        if not repair:
            upcoming = {current, shift_month(current)}
            missing = {bounds: month for bounds, month in missing.items() if month in upcoming}
            if any(month in default_months or any(left < upper and lower < right for left, right in legacy)
                   for (lower, upper), month in missing.items()):
                raise CommandError(f'{parent}: review --dry-run and use --repair to provision the upcoming ranges.')
            if missing:
                self.apply(cursor, model, parent, default, 0, (), missing)
            return bool(missing)

        self.apply(cursor, model, parent, default, default_count, legacy.values(), missing)
        return True

    def apply(self, cursor, model, parent, default, default_count, legacy, missing):
        staged = default_count or legacy
        expected = default_count
        if staged:
            # Use the parent's column order for every copy, including child
            # tables attached with a different physical column order.
            cursor.execute("""
                SELECT string_agg(quote_ident(attname), ', ' ORDER BY attnum)
                FROM pg_attribute
                WHERE attrelid = %s::regclass AND attnum > 0 AND NOT attisdropped AND attgenerated = ''
            """, [parent])
            columns = cursor.fetchone()[0]
            cursor.execute(f'CREATE TEMP TABLE partition_rows ON COMMIT DROP AS '
                           f'SELECT {columns} FROM {parent} WITH NO DATA')
            cursor.execute(f"""
                WITH moved AS (DELETE FROM ONLY {default} RETURNING {columns})
                INSERT INTO pg_temp.partition_rows SELECT {columns} FROM moved
            """)
            if cursor.rowcount != default_count:
                raise CommandError(f'{parent}: default row count changed during the move.')
            for child in legacy:
                cursor.execute(f'ALTER TABLE {parent} DETACH PARTITION {child}')
                cursor.execute(f'INSERT INTO pg_temp.partition_rows SELECT {columns} FROM ONLY {child}')
                copied = cursor.rowcount
                cursor.execute(f'SELECT count(*) FROM ONLY {child}')
                if cursor.fetchone()[0] != copied:
                    raise CommandError(f'{parent}: legacy row count changed during the move.')
                expected += copied
                cursor.execute(f'DROP TABLE {child}')

        for (lower, upper), month in missing.items():
            child = sql.Identifier(f'{model._meta.db_table}_{month:%Y_%m}')
            cursor.execute(sql.SQL('CREATE TABLE {} PARTITION OF {} FOR VALUES FROM ({}) TO ({})').format(
                child, sql.Identifier(model._meta.db_table),
                sql.SQL('MINVALUE') if lower == MIN_TIMESTAMP else sql.Literal(lower),
                sql.SQL('MAXVALUE') if upper == TIMESTAMP_STOP else sql.Literal(upper),
            ))

        self.stdout.write(f'  created {len(missing)} partition(s)')

        if staged:
            cursor.execute(f'INSERT INTO {parent} ({columns}) SELECT {columns} FROM pg_temp.partition_rows')
            if cursor.rowcount != expected:
                raise CommandError(f'{parent}: restored row count differs from the staged count.')
            cursor.execute(f'SELECT count(*) FROM ONLY {default}')
            if cursor.fetchone()[0]:
                raise CommandError(f'{parent}: some staged rows still route to the default.')
            cursor.execute('DROP TABLE pg_temp.partition_rows')
            self.stdout.write(f'  moved {expected} row(s)')
