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

from django.core.cache import cache
from django.core.management.base import BaseCommand, CommandError
from django.utils.timezone import localtime

from solar.solardata import SolarData
from system.observations import adapter_path


class Command(BaseCommand):
    help = 'Clear the application cache and warm the enabled solar source’s current energy totals'

    def handle(self, *args, **options):
        try:
            cache.clear()
        except Exception as error:
            raise CommandError('Could not clear the application cache.') from error
        self.stdout.write('Cleared the application cache.')

        if adapter_path('solar'):
            today = localtime()
            period_date = {'year': today.year, 'month': today.month, 'day': today.day}
            for period in ('day', 'week', 'month', 'year'):
                SolarData.get_period_energy(period, period_date)
            self.stdout.write('Read current solar energy totals.')
