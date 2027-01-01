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

from django.test import TestCase
import solar.test.test_data as test_data
import requests_mock
from solar.solardata import SolarData
from solar.adapters import FroniusAdapter
from system.observations import collect
from django.conf import settings
import json
from django.core.cache import cache
from django.core.management import call_command
from datetime import datetime

import logging

# Get an instance of a logger
logger = logging.getLogger('django')


# Unit testing.
class SolarDataUnitTestCase(TestCase):
    # Load the fixtures used in this test.
    fixtures = ['solardata.json']

    @classmethod
    def setUpTestData(cls):
        call_command('rebuildsummaries', domain='solar', verbosity=0)

    @requests_mock.Mocker()
    def test_get_grid_data(self, m):
        """
        Test getting grid data.
        """

        # Get test data.
        test_json_data = json.dumps(test_data.test_grid_data)

        # Setup mock response.
        inverter_domain = getattr(settings, 'SOLAR_API')
        inverter_uri = 'http://{0}/solar_api/v1/GetMeterRealtimeData.cgi?Scope=System'.format(inverter_domain)
        m.get(inverter_uri, text=test_json_data)

        grid_data = FroniusAdapter().get_grid_data().measurements

        self.assertEqual(grid_data['grid_power_usage_real'], 980.11)
        self.assertEqual(grid_data['grid_power_factor'], 0.93)
        self.assertEqual(grid_data['grid_power_apparent'], 1046.23)
        self.assertEqual(grid_data['grid_power_reactive'], -325.19)
        self.assertEqual(grid_data['grid_ac_voltage'], 246)
        self.assertEqual(grid_data['grid_ac_current'], 4.253)

    @requests_mock.Mocker()
    def test_get_inverter_data(self, m):
        """
        Test getting inverter data.
        """

        # Get test data.
        test_json_data = json.dumps(test_data.test_inverter_data)

        # Setup mock response.
        inverter_domain = getattr(settings, 'SOLAR_API')
        inverter_uri = 'http://{0}/solar_api/v1/GetInverterRealtimeData.cgi?Scope=Device&DeviceId=1&DataCollection=CommonInverterData'.format(inverter_domain)
        m.get(inverter_uri, text=test_json_data)

        inverter_data = FroniusAdapter().get_inverter_data().measurements

        self.assertEqual(inverter_data['inverter_ac_frequency'], 49.99)
        self.assertEqual(inverter_data['inverter_ac_current'], 0.93)
        self.assertEqual(inverter_data['inverter_ac_voltage'], 242.1)
        self.assertEqual(inverter_data['inverter_ac_power'], 222)
        self.assertEqual(inverter_data['inverter_dc_current'], 0.85)
        self.assertEqual(inverter_data['inverter_dc_voltage'], 309.9)

    @requests_mock.Mocker()
    def test_get_inverter_data_dark(self, m):
        """
        Test getting inverter data when it is dark outside.
        When the inverter is not generating any power,
        the response object has a different signature.
        """

        # Get test data.
        test_json_data = json.dumps(test_data.test_inverter_data_dark)

        # Setup mock response.
        inverter_domain = getattr(settings, 'SOLAR_API')
        inverter_uri = 'http://{0}/solar_api/v1/GetInverterRealtimeData.cgi?Scope=Device&DeviceId=1&DataCollection=CommonInverterData'.format(inverter_domain)
        m.get(inverter_uri, text=test_json_data)

        inverter_data = FroniusAdapter().get_inverter_data().measurements

        self.assertEqual(inverter_data, {})

    @requests_mock.Mocker()
    def test_store(self, m):
        """
        Test getting inverter data.
        """

        # Get test data.
        grid_test_json_data = json.dumps(test_data.test_grid_data)
        inverter_test_json_data = json.dumps(test_data.test_inverter_data)

        # Setup mock response.
        inverter_domain = getattr(settings, 'SOLAR_API')
        inverter_uri = 'http://{0}/solar_api/v1/GetMeterRealtimeData.cgi?Scope=System'.format(inverter_domain)
        m.get(inverter_uri, text=grid_test_json_data)

        inverter_uri = 'http://{0}/solar_api/v1/GetInverterRealtimeData.cgi?Scope=Device&DeviceId=1&DataCollection=CommonInverterData'.format(inverter_domain)
        m.get(inverter_uri, text=inverter_test_json_data)

        data_record, created = collect('solar', 'pull')

        self.assertTrue(created)
        self.assertEqual(data_record.inverter_ac_frequency, 49.99)
        # These captured device snapshots are more than ten seconds apart.
        self.assertIsNone(data_record.grid_power_usage_real)
        self.assertIsNone(data_record.power_consumption)

    def test_get_date_obj(self):
        """
        Test the date object processing.
        """

        timestamp = 1632429492

        solar_data = SolarData()
        date_obj = solar_data.get_date_obj(timestamp)

        self.assertEqual(date_obj['year'], 2021)
        self.assertEqual(date_obj['month'], 9)
        self.assertEqual(date_obj['week'], 38)
        self.assertEqual(date_obj['day'], 24)
        self.assertEqual(date_obj['week_start_day'], 19)
        self.assertEqual(date_obj['week_end_day'], 25)

    def test_get_accumulated_area(self):
        """
        Test getting the accumulated data.
        """

        data_set = [
            {'time_stamp': 1631858701, 'inverter_ac_power': 1308.0},
            {'time_stamp': 1631858721, 'inverter_ac_power': 1323.0},
            {'time_stamp': 1631858741, 'inverter_ac_power': 1653.0},
            {'time_stamp': 1631858761, 'inverter_ac_power': 2249.0},
            {'time_stamp': 1631858781, 'inverter_ac_power': 1968.0},
            {'time_stamp': 1631858801, 'inverter_ac_power': 1263.0},
            {'time_stamp': 1631858821, 'inverter_ac_power': 1206.0},
            {'time_stamp': 1631858841, 'inverter_ac_power': 1173.0},
            {'time_stamp': 1631858861, 'inverter_ac_power': 1155.0},
            {'time_stamp': 1631858882, 'inverter_ac_power': 1155.0},
            {'time_stamp': 1631858902, 'inverter_ac_power': 1167.0},
        ]

        solar_data = SolarData()

        # Test.
        accum_area = solar_data.get_accumulated_area(data_set, 'inverter_ac_power', 'time_stamp')
        self.assertAlmostEqual(accum_area, 288805 / 3600)

    def test_get_accumulated(self):
        """
        Test getting accumulated data.
        """
        # Start by clearing the cache.
        # If this test was ever run in a production environment it would clear all caches
        cache.clear()

        metric = 'inverter_ac_power'
        time_obj = {
            'year': 2021,
            'month': 10,
            'week': 38,
            'day': 17,
            'week_start_day': 17,
            'week_end_day': 23,
        }

        solar_data = SolarData()

        # Test year.
        accum_val = solar_data.get_accumulated(metric, 'year', time_obj)
        # Rectangles at the lower endpoint plus triangles for each change
        # sum to 14,529,022.5 watt-seconds over the 207 September intervals.
        expected = 14529022.5 / 3600
        self.assertAlmostEqual(accum_val, expected)

        # Some September samples have October date fields. Each report uses
        # the actual timestamps, so October is empty and September includes them.
        for period in ('day', 'week', 'month'):
            self.assertIsNone(solar_data.get_accumulated(metric, period, time_obj))
            september = solar_data.get_accumulated(metric, period, {**time_obj, 'month': 9})
            self.assertAlmostEqual(september, expected)

    def test_get_trend(self):
        """
        Test getting the trend data.
        """

        # Start by clearing the cache.
        # If this test was ever run in a production environment it would clear all caches.
        cache.clear()

        date_object = datetime.fromtimestamp(1631859241)
        time_obj = {
            'year': date_object.year,
            'month': date_object.month,
            'day': date_object.day
        }

        solar_data = SolarData()
        result_data = solar_data.get_trend('grid_power_usage_real', 'day', time_obj)

        self.assertTrue(all(1631855161 <= timestamp <= 1631859301 for timestamp, _ in result_data))
        values = [value for _, value in result_data if value is not None]
        self.assertEqual(min(values), -3906.15)
        self.assertEqual(max(values), -603.62)

    def test_get_date_range(self):
        """
        Test getting the date range.
        """

        # Start by clearing the cache.
        # If this test was ever run in a production environment it would clear all caches.
        cache.clear()

        solar_data = SolarData()
        result_data = solar_data.get_date_range()

        self.assertEqual(result_data['value'], result_data['maximum'])
        self.assertEqual(result_data['maximum'], '2022-10-18')
        self.assertEqual(result_data['minimum'], '2021-09-17')
