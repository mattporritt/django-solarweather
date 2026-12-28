"""Exercise the temporary receiver over loopback, without a physical console."""

import io
import json
import unittest
from contextlib import redirect_stderr, redirect_stdout
from http.client import HTTPConnection
from threading import Thread

from tools.ecowitt_probe import LIMIT, Probe


class ProbeTest(unittest.TestCase):
    def post_many(self, bodies, *, path="/ecowitt", content_type="application/x-www-form-urlencoded",
                  reject_first=False):
        with Probe(("127.0.0.1", 0), "127.0.0.1", reject_first=reject_first) as server:
            server.timeout = 3

            def handle_requests():
                for _ in bodies:
                    server.handle_request()

            thread = Thread(target=handle_requests)
            output = io.StringIO()
            results = []
            with redirect_stdout(output), redirect_stderr(output):
                thread.start()
                try:
                    for body in bodies:
                        client = HTTPConnection(*server.server_address, timeout=3)
                        try:
                            client.request("POST", path, body, {"Content-Type": content_type})
                            response = client.getresponse()
                            results.append((response.status, response.read()))
                        finally:
                            client.close()
                finally:
                    thread.join()
            return results, output.getvalue()

    def post(self, body, **kwargs):
        (result,), output = self.post_many([body], **kwargs)
        return result, output

    def test_only_measurements_and_timestamp_are_printed(self):
        result, output = self.post(
            "PASSKEY=secret&stationtype=private&dateutc=2026-12-28+00%3A10%3A00&tempf=68.0&uv=0"
        )
        self.assertEqual(result, (200, b"success"))
        self.assertEqual(json.loads(output), {
            "interval_seconds": None,
            "response_status": 200,
            "fields": {"dateutc": "2026-12-28 00:10:00", "tempf": "68.0", "uv": "0"},
        })

    def test_retry_trial_rejects_only_first_valid_upload(self):
        sample = "dateutc=2026-12-28+00%3A10%3A00&tempf=68.0&uv=0"
        partial = "dateutc=2026-12-28+00%3A11%3A00&tempf=68.0"
        responses, output = self.post_many(
            ["PASSKEY=secret", sample, sample, partial], reject_first=True,
        )
        self.assertEqual(responses[0][0], 400)
        self.assertEqual(responses[1:], [(503, b"retry trial"), (200, b"success"), (200, b"success")])
        first, retry, later = map(json.loads, output.splitlines())
        self.assertEqual([entry["response_status"] for entry in (first, retry, later)], [503, 200, 200])
        self.assertIsNone(first["interval_seconds"])
        self.assertGreaterEqual(retry["interval_seconds"], 0)
        self.assertEqual(retry["fields"], first["fields"])
        self.assertEqual(retry["fields"]["uv"], "0")
        self.assertNotIn("uv", later["fields"])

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
