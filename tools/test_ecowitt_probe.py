"""Exercise the temporary receiver over loopback, without a physical console."""

import io
import json
import subprocess
import sys
import unittest
from contextlib import redirect_stderr, redirect_stdout
from http.client import HTTPConnection
from pathlib import Path
from select import select
from threading import Thread

from tools.ecowitt_probe import LIMIT, Probe


FORM = "application/x-www-form-urlencoded"


def post_upload(address, body, path="/ecowitt", content_type=FORM):
    client = HTTPConnection(*address, timeout=3)
    try:
        client.request("POST", path, body, {"Content-Type": content_type})
        response = client.getresponse()
        return response.status, response.read()
    finally:
        client.close()


class ProbeTest(unittest.TestCase):
    def post_many(self, bodies, *, path="/ecowitt", content_type=FORM, reject_first=False):
        with Probe(("127.0.0.1", 0), "127.0.0.1", reject_first=reject_first) as server:
            server.timeout = 3

            def handle_requests():
                for _ in bodies:
                    server.handle_request()

            thread = Thread(target=handle_requests)
            output = io.StringIO()
            with redirect_stdout(output), redirect_stderr(output):
                thread.start()
                try:
                    results = [
                        post_upload(server.server_address, body, path, content_type)
                        for body in bodies
                    ]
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

    def test_cli_reject_first_and_exit_after_three_valid_uploads(self):
        script = Path(__file__).with_name("ecowitt_probe.py")
        command = [sys.executable, str(script), "--port", "0", "--reject-first"]
        with subprocess.Popen(
            command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        ) as process:
            try:
                ready, _, _ = select([process.stderr], [], [], 5)
                self.assertTrue(ready, "Probe did not announce its port")
                announcement = process.stderr.readline().strip()
                self.assertRegex(announcement, r"^Listening on port [0-9]+$")
                address = ("127.0.0.1", int(announcement.rsplit(" ", 1)[1]))
                rejected = "dateutc=2026-12-28+00%3A10%3A00&tempf=68.0"
                newer = "dateutc=2026-12-28+00%3A11%3A00&tempf=69.0"
                statuses = [
                    post_upload(address, body)[0]
                    for body in ("tempf=invalid", rejected, newer, rejected)
                ]
                self.assertEqual(statuses, [400, 503, 200, 200])
                stdout, stderr = process.communicate(timeout=5)
                self.assertEqual(process.returncode, 0, stderr)
            finally:
                if process.poll() is None:
                    process.kill()

        first, second, replay = map(json.loads, stdout.splitlines())
        self.assertEqual([row["response_status"] for row in (first, second, replay)], statuses[1:])
        self.assertEqual(first["fields"]["dateutc"], "2026-12-28 00:10:00")
        self.assertEqual(second["fields"]["dateutc"], "2026-12-28 00:11:00")
        self.assertEqual(replay["fields"], first["fields"])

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
