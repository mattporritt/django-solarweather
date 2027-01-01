from datetime import datetime, timedelta, timezone
from io import StringIO
import json
from pathlib import Path
from queue import Empty
from struct import pack
from unittest.mock import patch

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import SimpleTestCase, TestCase, override_settings
from pysolarmanv5 import NoSocketAvailableError, PySolarmanV5, V5FrameError
from umodbus.client.serial.redundancy_check import get_crc

from solar.adapters import SOLARMAN_LOGGER, SolisAdapter
from solar.models import SolarData
from system.collection_jobs import job_for
from system.observations import AdapterUnavailable, InvalidObservation


REGISTER_FIXTURES = json.loads(Path(__file__).with_name('fixtures').joinpath('solis_registers.json').read_text())
DAYTIME = datetime(2027, 1, 1, 1, tzinfo=timezone.utc)
NIGHT = datetime(2027, 1, 1, 14, tzinfo=timezone.utc)
SOLIS_SETTINGS = {
    'SOLAR_ADAPTER': 'solar.adapters.SolisAdapter',
    'SOLAR_SOURCE_ID': 'solis-fixture',
    'SOLIS_LOGGER_ADDRESS': 'logger.invalid',
    'SOLIS_LOGGER_SERIAL': '12345',
    'SOLAR_POLL_SECONDS': 60,
}


@override_settings(**SOLIS_SETTINGS)
class SolisAdapterTests(SimpleTestCase):
    @patch('solar.adapters._SolisClient', autospec=True)
    def test_validate_configuration_without_connecting(self, connect):
        call_command('check', stdout=StringIO())
        for settings, message in (
            ({'SOLIS_LOGGER_ADDRESS': ''}, 'SOLIS_LOGGER_ADDRESS'),
            ({'SOLIS_LOGGER_ADDRESS': 'http://logger.invalid'}, 'SOLIS_LOGGER_ADDRESS'),
            ({'SOLIS_LOGGER_ADDRESS': 'logger.invalid:65536'}, 'SOLIS_LOGGER_ADDRESS'),
            ({'SOLIS_LOGGER_SERIAL': '123abcd'}, 'SOLIS_LOGGER_SERIAL'),
            ({'SOLIS_LOGGER_SERIAL': '4294967296'}, 'SOLIS_LOGGER_SERIAL'),
            ({'SOLIS_LOGGER_SERIAL': '0'}, 'SOLIS_LOGGER_SERIAL'),
            ({'SOLAR_SOURCE_ID': 'legacy-fronius'}, 'SOLAR_SOURCE_ID'),
        ):
            with self.subTest(setting=next(iter(settings))), self.settings(**settings):
                with self.assertRaisesMessage(CommandError, message):
                    call_command('check', stdout=StringIO())
        connect.assert_not_called()

    @override_settings(SOLIS_LOGGER_ADDRESS='[::1]:18899')
    @patch('solar.adapters._SolisClient', autospec=True)
    def test_read_uses_only_the_verified_input_register_block(self, connect):
        client = connect.return_value
        client.read_input_registers.return_value = REGISTER_FIXTURES['daytime']
        with patch('solar.adapters.now', return_value=DAYTIME.replace(microsecond=123456)):
            sample = SolisAdapter().read()
        connect.assert_called_once_with(
            '::1', 12345, port=18899, mb_slave_id=1, socket_timeout=4,
            auto_reconnect=False, logger=SOLARMAN_LOGGER,
        )
        self.assertEqual([call[0] for call in client.method_calls], ['read_input_registers', 'disconnect'])
        client.read_input_registers.assert_called_once_with(register_addr=3004, quantity=11)
        self.assertEqual(sample.observed_at, DAYTIME)
        self.assertEqual(sample.measurements, {'inverter_ac_power': 1343, 'inverter_daily_energy_wh': 3800})

    @patch('solar.adapters._SolisClient', autospec=True)
    def test_read_errors_disconnect_without_retrying(self, connect):
        client = connect.return_value
        for error, expected in (
            (Empty(), AdapterUnavailable),
            (NoSocketAvailableError(), AdapterUnavailable),
            (TimeoutError(), AdapterUnavailable),
            (V5FrameError(), InvalidObservation),
        ):
            with self.subTest(error=type(error)), self.assertRaises(expected):
                client.reset_mock()
                client.read_input_registers.side_effect = error
                SolisAdapter().read()
            client.read_input_registers.assert_called_once()
            client.disconnect.assert_called_once()

    @patch('solar.adapters._SolisClient', side_effect=NoSocketAvailableError)
    def test_connection_failure(self, connect):
        with self.assertRaisesMessage(AdapterUnavailable, 'no generation reading'):
            SolisAdapter().read()
        connect.assert_called_once()

    @patch('solar.adapters._SolisClient', autospec=True)
    def test_rejects_invalid_register_words(self, connect):
        client = connect.return_value
        for word in (-1, 65536, True):
            with self.subTest(word=word):
                client.read_input_registers.return_value = [*REGISTER_FIXTURES['daytime'][:-1], word]
                with self.assertRaisesMessage(InvalidObservation, 'Malformed Solis generation register block'):
                    SolisAdapter().read()


@override_settings(**SOLIS_SETTINGS, TIME_ZONE='Australia/Melbourne')
class SolisCollectionTests(TestCase):
    def test_validates_the_rtu_reply_before_storing(self):
        data = pack('>11H', *REGISTER_FIXTURES['daytime'])

        def frame(payload):
            return payload + get_crc(payload)

        valid_response = frame(bytes((1, 4, 22)) + data)
        malformed = (
            ('unit', frame(bytes((2, 4, 22)) + data)),
            ('function', frame(bytes((1, 3, 22)) + data)),
            ('byte count', frame(bytes((1, 4, 0)) + data)),
            ('CRC', valid_response[:-1] + bytes((valid_response[-1] ^ 1,))),
        )
        with patch.object(PySolarmanV5, '_socket_setup'), patch.object(PySolarmanV5, 'disconnect'), \
                patch.object(PySolarmanV5, '_send_receive_modbus_frame') as receive:
            for mismatch, response in malformed:
                with self.subTest(mismatch=mismatch):
                    receive.return_value = response
                    with self.assertRaisesMessage(CommandError, 'Malformed Solis generation response'):
                        call_command('queryinverter', stdout=StringIO())
                    self.assertFalse(SolarData.objects.exists())
                    status = self.client.get('/source-health/').json()['sources']['solar']
                    self.assertEqual(status['error'], 'invalid_reading')

            # A correctly framed Modbus exception still reports an unavailable reading.
            receive.return_value = frame(bytes((1, 0x84, 0x0b)))
            with self.assertRaisesMessage(CommandError, 'no generation reading'):
                call_command('queryinverter', stdout=StringIO())
            self.assertFalse(SolarData.objects.exists())

            receive.return_value = valid_response
            call_command('queryinverter', stdout=StringIO())

        observation = SolarData.objects.get()
        self.assertEqual(observation.inverter_ac_power, 1343)
        self.assertEqual(observation.inverter_daily_energy_wh, 3800)

    def assert_collection_and_dashboard_behavior(self, combined):
        def poll(time, fixture):
            read_registers.side_effect = None
            read_registers.return_value = REGISTER_FIXTURES[fixture]
            with patch('solar.adapters.now', return_value=time):
                output = StringIO()
                call_command('queryinverter', stdout=output)
            return output.getvalue()

        def live(time):
            with patch('system.freshness.now', return_value=time):
                response = self.client.get('/dataajax/', {'dashboard': 'solar'})
            self.assertEqual(response.status_code, 200)
            return response.json()

        self.assertEqual(job_for('solar').cadence, 60)
        if combined:
            self.assertEqual(self.client.get('/weatherstation/updateweatherstation.php', {
                'dateutc': NIGHT.strftime('%Y-%m-%d %H:%M:%S'), 'tempf': '50', 'solarradiation': '0',
            }).status_code, 200)

        with patch('solar.adapters._SolisClient', autospec=True) as connect:
            read_registers = connect.return_value.read_input_registers
            self.assertIn('Successfully processed data', poll(DAYTIME, 'daytime'))
            self.assertIn('Observation already stored', poll(DAYTIME, 'duplicate'))
            daytime = SolarData.objects.get()
            self.assertEqual(daytime.source_id, 'solis-fixture')
            self.assertEqual(daytime.quality, 'complete')
            self.assertEqual(daytime.inverter_ac_power, 1343)
            self.assertEqual(daytime.inverter_daily_energy_wh, 3800)
            self.assertIsNone(daytime.grid_power_usage_real)
            self.assertIsNone(daytime.power_consumption)

            # A shortened physical block is invalid. A valid block with
            # negative signed AC can still supply the daily counter.
            with self.assertRaisesMessage(CommandError, 'Malformed Solis generation register block'):
                poll(DAYTIME + timedelta(minutes=1), 'truncated')
            self.assertEqual(SolarData.objects.count(), 1)
            poll(DAYTIME + timedelta(minutes=2), 'negative_ac')
            partial = SolarData.objects.latest('time_stamp')
            self.assertEqual(partial.quality, 'partial')
            self.assertEqual(partial.inverter_daily_energy_wh, 3800)
            self.assertIsNone(partial.inverter_ac_power)
            self.assertIsNone(live(DAYTIME + timedelta(minutes=2))['inverter_ac_power']['latest'])

            poll(NIGHT, 'night')
            night = SolarData.objects.latest('time_stamp')
            self.assertEqual(night.quality, 'complete')
            self.assertEqual(night.inverter_daily_energy_wh, 0)
            self.assertEqual(night.inverter_ac_power, 0)
            self.assertEqual(live(NIGHT)['inverter_ac_power']['latest'], 0)
            self.assertFalse(live(NIGHT)['observation']['stale'])

            read_registers.side_effect = Empty
            with self.assertRaisesMessage(CommandError, 'no generation reading'):
                call_command('queryinverter', stdout=StringIO())
            outage = NIGHT + timedelta(minutes=6)
            self.assertEqual(SolarData.objects.count(), 3)
            with patch('system.collection_status.now', return_value=outage):
                status = self.client.get('/source-health/').json()['sources']['solar']
            self.assertEqual(status['cadence_seconds'], 60)
            self.assertEqual(status['error'], 'device_unavailable')
            self.assertEqual(status['duplicates'], 1)
            self.assertTrue(status['stale'])
            stale = live(outage)
            self.assertTrue(stale['observation']['stale'])
            self.assertEqual(stale['observation']['timestamp'], int(NIGHT.timestamp()))
            self.assertEqual(stale['inverter_ac_power']['latest'], 0)

            poll(outage, 'night')
            self.assertFalse(live(outage)['observation']['stale'])
            self.assertEqual(SolarData.objects.count(), 4)
            self.assertEqual(connect.call_count, 7)

        root = self.client.get('/')
        self.assertTemplateUsed(root, 'system/index.html' if combined else 'system/solar.html')
        solar = self.client.get('/solar/')
        self.assertNotContains(solar, 'current-usage-now')
        self.assertNotContains(solar, 'dashboard-energy-balance-card')
        if combined:
            self.assertContains(solar, 'dashboard-light-card')
            self.assertEqual(self.client.get('/dataajax/').json()['outdoor_temp']['latest'], 10)
        else:
            self.assertNotContains(solar, 'dashboard-light-card')

        for date, watts in (('2027-01-01', 1343), ('2027-01-02', 0)):
            with self.subTest(date=date):
                dated = self.client.get('/dataajax/', {'dashboard': 'solar', 'history': 1, 'date': date}).json()
                self.assertEqual(dated['inverter_ac_power']['daily_max'], watts)
                self.assertIsNone(dated['grid_power_usage_real']['daily_max'])
                self.assertIsNone(dated['power_consumption']['day'])
                self.assertIsNone(dated['inverter_ac_power']['day'])  # No pair of samples within the integration gap.

    @override_settings(WEATHER_ADAPTER='')
    def test_solar_only(self):
        self.assert_collection_and_dashboard_behavior(combined=False)

    @override_settings(WEATHER_ADAPTER='weather.adapters.LegacyWeatherAdapter')
    def test_combined(self):
        self.assert_collection_and_dashboard_behavior(combined=True)
