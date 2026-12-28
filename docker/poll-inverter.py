"""Run the legacy Fronius command on one clock, independently of web workers."""
import os
import subprocess
import sys
import time


def main():
    adapter = os.environ.get("SOLAR_ADAPTER", "solar.adapters.FroniusAdapter")
    if not adapter:
        sys.exit("Set SOLAR_ADAPTER before enabling the solar profile.")
    if adapter == "solar.adapters.FroniusAdapter" and not os.environ.get("SOLAR_API"):
        sys.exit("Set SOLAR_API before enabling the solar profile.")
    interval = int(os.environ.get("POLL_SECONDS", "20"))
    if interval <= 0:
        sys.exit("POLL_SECONDS must be positive.")

    while True:
        started = time.monotonic()
        try:
            subprocess.run(
                [sys.executable, "manage.py", "queryinverter"],
                check=True,
                timeout=interval,
            )
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as error:
            print(f"Inverter poll failed: {error}", file=sys.stderr)
        time.sleep(max(0, interval - (time.monotonic() - started)))


if __name__ == "__main__":
    main()
