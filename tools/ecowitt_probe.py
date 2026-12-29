"""Short-lived WS2910 upload check. Run on the receiving host, outside Django."""

import argparse
import json
import re
import sys
from datetime import datetime
from http.server import BaseHTTPRequestHandler
from ipaddress import IPv4Address
from socketserver import TCPServer
from time import monotonic
from urllib.parse import parse_qsl


PATH = "/ecowitt"
LIMIT = 16 * 1024
# Unknown keys and values can both contain device identifiers. Only display
# recognised numeric observations and a parsed UTC timestamp.
MEASUREMENTS = frozenset("""
    tempinf humidityin baromrelin baromabsin tempf humidity winddir
    windspeedmph windgustmph maxdailygust solarradiation uv rainratein
    eventrainin hourlyrainin dailyrainin weeklyrainin monthlyrainin
    yearlyrainin totalrainin interval
""".split())


def observations(body):
    fields = parse_qsl(body.decode("ascii"), strict_parsing=True, max_num_fields=128)
    result = {}
    for key, value in fields:
        if key in result:
            raise ValueError("duplicate field")
        if key == "dateutc":
            result[key] = datetime.strptime(value, "%Y-%m-%d %H:%M:%S").isoformat(sep=" ")
        elif key in MEASUREMENTS:
            if not re.fullmatch(r"-?[0-9]{1,8}(?:[.][0-9]{1,8})?", value):
                raise ValueError("invalid measurement")
            result[key] = value
    if not (result.keys() & (MEASUREMENTS - {"interval"})):
        raise ValueError("no recognised measurements")
    return result


class Receiver(BaseHTTPRequestHandler):
    timeout = 5

    def log_message(self, *args):
        # BaseHTTPRequestHandler logs the request line including query strings.
        pass

    def do_POST(self):
        if self.path != PATH:
            return self.send_error(404)
        if self.headers.get_content_type() != "application/x-www-form-urlencoded":
            return self.send_error(415)
        if "Transfer-Encoding" in self.headers or len(self.headers.get_all("Content-Length", [])) != 1:
            return self.send_error(400)
        try:
            size = int(self.headers["Content-Length"])
            if not 0 < size <= LIMIT:
                return self.send_error(413)
            body = self.rfile.read(size)
            if len(body) != size:
                return self.send_error(400)
            sample = observations(body)
        except ValueError:
            return self.send_error(400)

        status = self.server.record(sample)
        self.send_response(status)
        self.send_header("Content-Type", "text/plain")
        self.end_headers()
        self.wfile.write(b"success" if status == 200 else b"retry trial")


class Probe(TCPServer):
    # No hostname lookup is needed for a receiver bound to an explicit address.
    allow_reuse_address = True

    def __init__(self, address, station, *, reject_first=False):
        self.station = station
        self.reject_first = reject_first
        self.count = 0
        self.previous = None
        super().__init__(address, Receiver)

    def verify_request(self, request, client_address):
        return client_address[0] == self.station

    def record(self, sample):
        now = monotonic()
        elapsed = None if self.previous is None else round(now - self.previous, 2)
        status = 503 if self.reject_first and self.count == 0 else 200
        print(json.dumps({
            "interval_seconds": elapsed,
            "response_status": status,
            "fields": sample,
        }), flush=True)
        self.previous = now
        self.count += 1
        return status


def local_address(value):
    address = IPv4Address(value)
    if not address.is_private or address.is_unspecified or address.is_reserved:
        raise argparse.ArgumentTypeError("Use a specific local address")
    return str(address)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bind", type=local_address, default="127.0.0.1")
    parser.add_argument("--station", type=local_address, default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument(
        "--reject-first", action="store_true",
        help="reply to the first valid upload with HTTP 503 to observe console retries",
    )
    args = parser.parse_args()
    if IPv4Address(args.bind).is_loopback != IPv4Address(args.station).is_loopback:
        parser.error("For a LAN test supply both --bind and --station")
    with Probe((args.bind, args.port), args.station, reject_first=args.reject_first) as server:
        if args.port == 0:
            print(f"Listening on port {server.server_address[1]}", file=sys.stderr, flush=True)
        server.timeout = 1
        deadline = monotonic() + 300
        while server.count < 3 and monotonic() < deadline:
            server.handle_request()
        if server.count < 3:
            raise SystemExit(f"Timed out after {server.count} valid uploads")


if __name__ == "__main__":
    main()
