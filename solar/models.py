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
from psqlextra.types import PostgresPartitioningMethod
from psqlextra.models import PostgresPartitionedModel


class SolarData(PostgresPartitionedModel):
    """
    This model stores the data received from the solar inverter.
    """
    class PartitioningMeta:
        method = PostgresPartitioningMethod.RANGE
        key = ['time_stamp']

    source_id = models.CharField(max_length=64, default='legacy-fronius')
    received_at = models.DateTimeField(null=True, blank=True)
    quality = models.CharField(max_length=8, default='legacy')

    grid_power_usage_real = models.FloatField(null=True, blank=True)
    grid_power_factor = models.FloatField(null=True, blank=True)
    grid_power_apparent = models.FloatField(null=True, blank=True)
    grid_power_reactive = models.FloatField(null=True, blank=True)
    grid_ac_voltage = models.FloatField(null=True, blank=True)
    grid_ac_current = models.FloatField(null=True, blank=True)
    inverter_ac_frequency = models.FloatField(null=True, blank=True)  # FAC
    inverter_ac_current = models.FloatField(null=True, blank=True)  # IAC
    inverter_ac_voltage = models.FloatField(null=True, blank=True)  # UAC
    inverter_ac_power = models.FloatField(null=True, blank=True)  # PAC
    inverter_daily_energy_wh = models.PositiveIntegerField(null=True, blank=True)
    inverter_dc_current = models.FloatField(null=True, blank=True)  # IDC
    inverter_dc_voltage = models.FloatField(null=True, blank=True)  # UDC
    power_consumption = models.FloatField(null=True, blank=True)
    time_stamp = models.IntegerField(db_index=True)
    time_year = models.IntegerField(db_index=True)
    time_month = models.IntegerField(db_index=True)
    time_day = models.IntegerField(db_index=True)


    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=['source_id', 'time_stamp'],
                condition=~models.Q(quality='legacy'),
                name='solar_canonical_observation',
            ),
        ]
        indexes = [
            models.Index(fields=['time_stamp', 'grid_power_usage_real']),
            models.Index(fields=['time_stamp', 'grid_power_factor']),
            models.Index(fields=['time_stamp', 'grid_power_apparent']),
            models.Index(fields=['time_stamp', 'grid_power_reactive']),
            models.Index(fields=['time_stamp', 'grid_ac_voltage']),
            models.Index(fields=['time_stamp', 'grid_ac_current']),
            models.Index(fields=['time_stamp', 'inverter_ac_frequency']),
            models.Index(fields=['time_stamp', 'inverter_ac_current']),
            models.Index(fields=['time_stamp', 'inverter_ac_voltage']),
            models.Index(fields=['time_stamp', 'inverter_ac_power']),
            models.Index(fields=['time_stamp', 'inverter_dc_current']),
            models.Index(fields=['time_stamp', 'inverter_dc_voltage']),
            models.Index(fields=['time_stamp', 'power_consumption']),
        ]
