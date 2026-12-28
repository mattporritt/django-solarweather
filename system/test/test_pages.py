"""Production template and WhiteNoise integration checks."""
from unittest.mock import patch

from django.contrib.staticfiles.storage import staticfiles_storage
from django.db import OperationalError
from django.test import TestCase


class DashboardPageTests(TestCase):
    fixtures = ['weatherdata.json', 'solardata.json']

    def test_dashboards_load_collected_assets(self):
        pages = {
            '/': 'dashboard',
            '/history/': 'dashboard',
            '/solar/': 'solar-dashboard',
            '/solar/history/': 'solar-history',
        }
        assets = ['css/main.min.css', 'js/chart.js/dist/chart.esm.js', 'js/bootstrap/bootstrap.bundle.min.js']
        for path, module in pages.items():
            with self.subTest(path=path):
                page = self.client.get(path)
                for asset in [*assets, f'js/dashboard/{module}.js']:
                    url = staticfiles_storage.url(asset)
                    self.assertContains(page, url)
                    response = self.client.get(url)
                    self.assertEqual(response.status_code, 200, url)
                    self.assertTrue(b''.join(response.streaming_content))


class HealthTests(TestCase):
    def test_database_available(self):
        response = self.client.get('/healthz/')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {'status': 'ok'})

    def test_database_unavailable(self):
        with patch('solarweather.views.connection.cursor', side_effect=OperationalError('connection details')):
            response = self.client.get('/healthz/')
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json(), {'status': 'unavailable'})
