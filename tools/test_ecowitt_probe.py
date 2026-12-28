"""Exercise the temporary receiver over loopback, without a physical console."""

import io
import json
import unittest
from contextlib import redirect_stderr, redirect_stdout
from http.client import HTTPConnection
from threading import Thread

from tools.ecowitt_probe import LIMIT, Probe


class ProbeTest(unittest.TestCase):
    def post(self, body, path="/ecowitt", content_type="application/x-www-form-urlencoded"):
        with Probe(("127.0.0.1", 0), "127.0.0.1") as server:
            server.timeout = 3
            thread = Thread(target=server.handle_request)
            client = HTTPConnection(*server.server_address, timeout=3)
            output = io.StringIO()
            with redirect_stdout(output), redirect_stderr(output):
                thread.start()
                try:
                    client.request("POST", path, body, {"Content-Type": content_type})
                    response = client.getresponse()
                    result = response.status, response.read()
                finally:
                    client.close()
                    thread.join()
            return result, output.getvalue()

    def test_only_measurements_and_timestamp_are_printed(self):
        result, output = self.post(
            "PASSKEY=secret&stationtype=private&dateutc=2026-12-28+00%3A10%3A00&tempf=68.0&uv=0"
        )
        self.assertEqual(result, (200, b"success"))
        self.assertEqual(json.loads(output), {
            "interval_seconds": None,
            "fields": {"dateutc": "2026-12-28 00:10:00", "tempf": "68.0", "uv": "0"},
        })

    def test_rejects_bad_uploads_without_logging_them(self):
        for code, kwargs in [
            (404, {"path": "/ecowitt?PASSKEY=secret", "body": "tempf=1"}),
            (415, {"content_type": "application/json", "body": "{}"}),
            (413, {"body": "x" * (LIMIT + 1)}),
            (400, {"body": "tempf=secret"}),
            (400, {"body": "tempf=60&tempf=99"}),
            (400, {"body": "PASSKEY=secret&interval=60"}),
        ]:
            with self.subTest(code=code):
                (status, _), output = self.post(**kwargs)
                self.assertEqual(status, code)
                self.assertEqual(output, "")
