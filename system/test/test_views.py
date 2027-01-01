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

from django.test import TestCase, Client
from django.core.cache import cache
from django.core.management import call_command
import json

import logging

# Get an instance of a logger
logger = logging.getLogger('django')


# Basic functional testing
class SystemFunctionalTestCase(TestCase):
    # Load the fixtures used in this test.
    fixtures = ['weatherdata.json']

    @classmethod
    def setUpTestData(cls):
        call_command('rebuildsummaries', domain='weather', verbosity=0)

    def setUp(self):
        self.client = Client()

    def test_dataajax_weather_view(self):
        cache.clear()
        response = self.client.get('/dataajax/?dashboard=weather', {'timestamp': '1623906568'})
        content = json.loads(response.content)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(content['indoor_temp']['daily_min'], 19.722)
        self.assertEqual(content['indoor_temp']['daily_max'], 20.0)
        self.assertEqual(content['indoor_temp']['daily_trend'][0][0], 1623906326)
        self.assertEqual(content['indoor_temp']['daily_trend'][-1][0], 1623907827)


class EmptyHistoryTest(TestCase):
    def test_empty_history(self):
        for url in ('/history/', '/solar/history/'):
            with self.subTest(url=url):
                response = self.client.get(url)
                self.assertContains(response, 'Waiting for the first reading.')
                self.assertContains(response, 'disabled')

    def test_empty_live_json(self):
        for domain, metric in (('weather', 'outdoor_temp'), ('solar', 'inverter_ac_power')):
            with self.subTest(domain=domain):
                data = self.client.get('/dataajax/', {'dashboard': domain}).json()
                alias = {'weather': 'legacy-weather', 'solar': 'legacy-fronius'}[domain]
                self.assertEqual(data['observation'], {'timestamp': None, 'source_id': alias, 'stale': False})
                self.assertIsNone(data[metric]['latest'])
                self.assertEqual(data[metric]['daily_trend'], [])


class HistoryTest(TestCase):
    fixtures = ['weatherdata.json', 'solardata.json']

    @classmethod
    def setUpTestData(cls):
        call_command('rebuildsummaries', domain='weather', verbosity=0)

    def test_date_ranges_are_independent(self):
        for path, last in [
            ('/history/', '2021-06-17'),
            ('/solar/history/', '2022-10-18'),
            ('/history/', '2021-06-17'),
        ]:
            with self.subTest(path=path):
                context = self.client.get(path).context
                self.assertEqual(context['maximum'], last)
                self.assertEqual(context['value'], last)

    def test_weather_uses_day_end_not_live_cache(self):
        cache.set('indoor_temp_latest', 999)
        self.addCleanup(cache.delete, 'indoor_temp_latest')
        data = self.client.get('/dataajax/', {'history': '1', 'date': '2021-06-17'}).json()
        indoor = data['indoor_temp']
        self.assertEqual(indoor['latest'], indoor['daily_trend'][-1][1])
        self.assertEqual(indoor['daily_min'], 19.722)
        self.assertEqual(indoor['daily_max'], 20.0)
        self.assertEqual(data, self.client.get('/dataajax/', {'history': '1', 'timestamp': 1623906568}).json())
        self.assertEqual(self.client.get('/dataajax/', {'history': '1', 'date': '2021-06-18'}).json(), {})

    def test_invalid_query(self):
        for params in (
            {'date': '2021-02-29'}, {'date': '2021-2-03'}, {'timestamp': 'NaN'},
            {'timestamp': '2147483648'}, {'dashboard': 'other'}, {'history': '2'},
            {'date': '2021-06-17', 'timestamp': '1623906568'}, {'dashboard': ['weather', 'solar']},
        ):
            with self.subTest(params=params):
                self.assertEqual(self.client.get('/dataajax/', params).status_code, 400)
