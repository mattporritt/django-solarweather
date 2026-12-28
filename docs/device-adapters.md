# Device adapters and observation storage

SolarWeather has two independent adapter slots, one for weather and one for solar. Each has a Python adapter path and a stable local source alias. These settings work in Django and in the Docker Compose services.

| Setting | Default |
| --- | --- |
| `WEATHER_ADAPTER` | `weather.adapters.LegacyWeatherAdapter` |
| `WEATHER_SOURCE_ID` | `legacy-weather` |
| `SOLAR_ADAPTER` | `solar.adapters.FroniusAdapter` |
| `SOLAR_SOURCE_ID` | `legacy-fronius` |
| `SOLAR_API` | Empty. Set the host and optional port for Fronius. |
| `POLL_SECONDS` | 20 seconds between scheduled solar polls in Compose |

Leave an adapter path empty to disable collection for that slot. The source alias independently selects the readings used in the live dashboard, history and date selector. Keep the legacy aliases for existing devices, or set a new alias when equipment or site changes. To view the old source again, run with its alias. Each alias must be 1–64 letters, digits, dots, underscores or hyphens, starting with a letter or digit. Use an installation label and keep device identifiers and credentials out of it.

## Adapter contract

Implement a no-argument class with `domain`, `transport` and `channels` attributes. The transport is `push` or `pull`; the channel mapping uses the field names and canonical units in [the observation service](../system/observations.py). Implement `read(payload)` for push or `read()` for pull and return a `Sample` with a timezone-aware, whole-second observation time and a mapping of available values. Read device-specific settings in the adapter and use `collect(domain, transport, payload)` from the receiver or scheduled command. The shared service records the server receipt time and derives the local date using `TIME_ZONE`. PostgreSQL's existing signed 32-bit epoch column limits new samples to 1970-01-01 through 2038-01-19 03:14:07 UTC.

Unknown measurements are SQL `NULL` and JSON `null`. A reported zero is stored as zero. Quality is `complete` if all declared channels are present and `partial` if only some are present. The service rejects empty samples, undeclared channels, inconsistent units, non-finite numbers and values outside the channel bounds before writing. A generation-only adapter can declare only generation. Household consumption is derived only when both grid and inverter power are available. Positive grid power means import. Instantaneous power is W and the existing energy totals are Wh. Energy integration skips intervals with a missing endpoint. Totals represent the intervals with available measurements. Legacy station rain uses the protocol's `rainin` amount in mm alongside separate daily, weekly and monthly counters in mm.

The legacy `GET /weatherstation/updateweatherstation.php` returns `200 success` for an accepted or replayed message, 400 for an invalid observation and 404 if the push adapter is disabled. It rejects NUL characters in `softwaretype` and `action` before accessing the database. The legacy route accepts the existing station query format, so keep it private as described in the [shared-host guide](shared-host.md). It takes the timestamp from `dateutc` and converts units before storage.

The live weather report queries the selected source for daily, monthly and yearly extrema, one aggregate query per period. Solar weekly totals run from Sunday midnight to the following Sunday midnight in `TIME_ZONE`. A committed observation invalidates the totals for its source and affected periods. The live and dated solar surplus card shows an em dash when generation and consumption cover different intervals or share no measured interval. Each energy total still shows the available measurements for its channel.

Run `python manage.py queryinverter` once to poll the active solar adapter. Fronius uses the timestamps in the device response headers and combines the meter and inverter snapshots when their timestamps are within 10 seconds. The newer timestamp identifies the combined sample. If they are further apart, the newer usable snapshot supplies the observation. Each endpoint gets at most two attempts with 1-second connect and 2-second read timeouts. A missing or nonresponding endpoint can still leave a usable sample from the other endpoint. Missing overnight inverter fields remain unknown. An invalid response fails the command before storage, as does a poll with no usable measurements.

## Upgrade, replay and rollback

Stop collectors before upgrading and take a verified PostgreSQL backup. Run `python manage.py migrate --noinput` before restarting the web and collection processes. The migrations add metadata and allow missing values on the existing partitioned tables. They preserve row IDs, measurements, both timestamp representations and historical period fields. Existing rows get the two default legacy aliases, quality `legacy` and unknown receipt times. The migrations take locks while altering the tables and building partition indexes. Rehearse on a restored copy to determine the maintenance window.

New observations are unique per domain, source alias and UTC second. The first valid write wins, including when simultaneous deliveries conflict. The legacy archive can contain multiple different rows in the same second. All remain visible in historical reports. A replay at an existing legacy source/second is acknowledged without adding a row. Resend accepted payloads unchanged. If historical collisions require reconciliation, review those raw measurements before modifying them. Late samples affect their own periods and only advance the latest reading if their observation time is newer. Latest readings are read from committed rows, so a cache clear or restart does not require contacting a device.

To reverse before accepting partial samples, stop collectors and web workers, take another backup, then run `python manage.py migrate weather 0003` and `python manage.py migrate solar 0005` before deploying the previous application revision. The old schema requires all legacy fields, and PostgreSQL will reject reversal for a table with new nulls in those fields. Reversal also drops source and receipt metadata. Once new sources or partial rows are in use, restore the verified pre-upgrade backup into a separate database and reconcile observations from the upgraded database before switching. Preserve the upgraded volume until reconciliation is complete.

For simulated verification run `python manage.py test system.test.test_observations solar.test.test_solardata weather.test --noinput`. To rehearse an upgrade, load `weatherdata` and `solardata` with pre-upgrade code into disposable PostgreSQL, run the new migrations, and compare raw row counts, timestamps and measurements with the baseline. The suites use synthetic uploads and mocked inverter responses. Ecowitt and replacement inverter integration remain tracked in [#12](https://github.com/mattporritt/django-solarweather/issues/12) and [#19](https://github.com/mattporritt/django-solarweather/issues/19).
