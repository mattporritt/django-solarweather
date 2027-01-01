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

from django.db import models

class SolarPeriodRevision(models.Model):
    """Revision of the committed inputs to one cached solar reporting period."""

    id = models.BigAutoField(primary_key=True)
    source_id = models.CharField(max_length=64)
    period = models.CharField(max_length=5)
    start = models.DateField()
    revision = models.UUIDField()

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=('source_id', 'period', 'start'), name='solar_period_revision_unique',
            ),
        ]


class CollectionState(models.Model):
    """Bounded operational state for one source or the partition job."""

    id = models.BigAutoField(primary_key=True)
    domain = models.CharField(max_length=12)
    source_id = models.CharField(max_length=64)
    run_id = models.UUIDField(null=True)
    last_started_at = models.DateTimeField(null=True)
    last_finished_at = models.DateTimeField(null=True)
    last_success_at = models.DateTimeField(null=True)
    next_due_at = models.DateTimeField(null=True)
    duration_seconds = models.FloatField(null=True)
    error = models.CharField(max_length=24, blank=True)
    failures = models.PositiveBigIntegerField(default=0)
    rejected = models.PositiveBigIntegerField(default=0)
    duplicates = models.PositiveBigIntegerField(default=0)
    latest_observed_at = models.IntegerField(null=True)
    last_arrival_at = models.DateTimeField(null=True)
    last_interval_seconds = models.FloatField(null=True)
    missed_intervals = models.PositiveBigIntegerField(default=0)
    last_gap_started_at = models.DateTimeField(null=True)
    last_recovered_at = models.DateTimeField(null=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=('domain', 'source_id'), name='collection_state_source_unique'),
        ]


class DailySummary(models.Model):
    """Rebuildable measurements for one source, timezone and civil day."""

    id = models.BigAutoField(primary_key=True)

    domain = models.CharField(max_length=12)
    source_id = models.CharField(max_length=64)
    zone = models.CharField(max_length=64)
    day = models.DateField()
    samples = models.PositiveIntegerField(default=0)
    minimum = models.JSONField(default=dict)
    maximum = models.JSONField(default=dict)
    intervals = models.JSONField(default=dict)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=('domain', 'source_id', 'zone', 'day'), name='daily_summary_source_day_unique',
            ),
        ]


class SummaryRevision(models.Model):
    """Version of the committed daily summaries and rebuild progress for a source."""

    id = models.BigAutoField(primary_key=True)

    domain = models.CharField(max_length=12)
    source_id = models.CharField(max_length=64)
    revision = models.UUIDField()
    zones = models.JSONField(default=list)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=('domain', 'source_id'), name='summary_revision_source_unique'),
        ]


class SummaryRebuild(models.Model):
    """Checkpoint for a rebuild with an inclusive end date."""

    id = models.BigAutoField(primary_key=True)

    domain = models.CharField(max_length=12)
    source_id = models.CharField(max_length=64)
    zone = models.CharField(max_length=64)
    start_day = models.DateField()
    end_day = models.DateField()
    next_day = models.DateField()

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=('domain', 'source_id', 'zone', 'start_day', 'end_day'), name='summary_rebuild_range_unique',
            ),
        ]
