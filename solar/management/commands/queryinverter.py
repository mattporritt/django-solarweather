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

from django.core.management.base import BaseCommand, CommandError

from system.collection_jobs import job_for, run_job
from system.observations import AdapterUnavailable, InvalidObservation


class Command(BaseCommand):
    help = 'Collect the latest observation from the configured solar source.'

    def handle(self, *args, **options):
        try:
            (_, created), _ = run_job(job_for('solar'), manual=True)
        except (AdapterUnavailable, InvalidObservation) as exc:
            raise CommandError(str(exc)) from exc

        message = 'Successfully processed data.' if created else 'Observation already stored.'
        self.stdout.write(self.style.SUCCESS(message))
