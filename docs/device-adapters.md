# Device adapters and observation storage

SolarWeather has two independent adapter slots, one for weather and one for solar. Each has a Python adapter path and a stable local source alias. These settings work in Django and in the Docker Compose services.

| Setting | Default |
| --- | --- |
| `WEATHER_ADAPTER` | `weather.adapters.LegacyWeatherAdapter` |
| `WEATHER_SOURCE_ID` | `legacy-weather` |
| `ECOWITT_PASSKEY` | Empty. Set to the console's private `PASSKEY` when using `weather.adapters.EcowittWeatherAdapter`. |
| `SOLAR_ADAPTER` | Fronius when `SOLAR_API` is set. Empty otherwise. |
| `SOLAR_SOURCE_ID` | `legacy-fronius` |
| `SOLAR_API` | Empty. For Fronius, set a hostname, IPv4 address or bracketed IPv6 address with an optional port. |
| `SOLIS_LOGGER_ADDRESS` | Empty. For Solis, set the logger hostname, IPv4 address or bracketed IPv6 address with an optional port. The default port is TCP 8899. |
| `SOLIS_LOGGER_SERIAL` | Empty. For Solis, set the private decimal serial of the logger. |
| `POLL_SECONDS` | Positive integer seconds between scheduled solar polls. Defaults to 60 for Solis and 20 for other solar adapters. Set the same value for web and collection processes so reports use the collection cadence. |
| `POLL_TIMEOUT_SECONDS` | 20 seconds for the complete solar collection job |

An empty adapter path disables collection and the dashboard for that slot. See the [installation modes](docker.md#choose-an-installation-mode). The source alias selects the readings used in the live dashboard, history and date selector. Keep the legacy aliases for existing devices, or set a new alias when equipment or site changes. To view the old source again, run with its alias. Each alias must be 1–64 letters, digits, dots, underscores or hyphens, starting with a letter or digit. Use an installation label and keep device identifiers and credentials out of it.

## Adapter contract

Implement a no-argument class with `domain`, `transport` and `channels` attributes. The transport is `push` or `pull`. Declare at least one channel on the class using the field names and canonical units in [the observation service](../system/observations.py). Implement `read(payload)` for push or `read()` for pull and return a `Sample` with a timezone-aware, whole-second observation time and a mapping of available values. Validate device-specific settings in the adapter constructor. `manage.py check` validates the channel mapping and runs the constructor for each enabled source. Keep network calls in `read`. Use `collect(domain, transport, payload)` from the receiver or scheduled command. The shared service records the server receipt time and derives the local date using `TIME_ZONE`. PostgreSQL's existing signed 32-bit epoch column limits new samples to 1970-01-01 through 2038-01-19 03:14:07 UTC.

Unknown measurements are SQL `NULL` and JSON `null`. A reported zero is stored as zero. Quality is `complete` if all declared channels are present and `partial` if only some are present. The service rejects empty samples, undeclared channels, inconsistent units, non-finite numbers and values outside the channel bounds before writing. A generation-only adapter can declare only generation. Household consumption is derived only when both grid and inverter power are available. Positive grid power means import. Instantaneous power is W and the existing energy totals are Wh. Energy integration skips intervals with a missing endpoint. Totals represent the intervals with available measurements. Legacy station rain uses the protocol's `rainin` amount in mm alongside separate daily, weekly and monthly counters in mm.

The legacy `GET /weatherstation/updateweatherstation.php` returns `200 success` for an accepted or replayed message, 400 for an invalid observation and 404 if the push adapter is disabled. It rejects NUL characters in `softwaretype` and `action` before accessing the database. The legacy route accepts the existing station query format, so keep it private as described in the [shared-host guide](shared-host.md). It takes the timestamp from `dateutc` and converts units before storage.

The live weather report queries the selected source for daily, monthly and yearly extrema, one aggregate query per period. Solar weekly totals run from Sunday midnight to the following Sunday midnight in `TIME_ZONE`. A committed observation invalidates the totals for its source and affected periods. The live and dated solar surplus card shows an em dash when generation and consumption cover different intervals or share no measured interval. Each energy total still shows the available measurements for its channel.

Run `python manage.py queryinverter` once to poll the active solar adapter. Fronius uses the timestamps in the device response headers and combines the meter and inverter snapshots when their timestamps are within 10 seconds. The newer timestamp identifies the combined sample. If they are further apart, the newer usable snapshot supplies the observation. Each endpoint gets at most two attempts with 1-second connect and 2-second read timeouts. A missing or nonresponding endpoint can still leave a usable sample from the other endpoint. Missing overnight inverter fields remain unknown. An invalid response fails the command before storage, as does a poll with no usable measurements.

## Solis generation via Solarman V5

The [physical trial](device-discovery.md#physical-solis-trial) verified daytime AC generation and daily energy on a Solis-1P3K-4G with an EN2-8M logger. Opt in with `SOLAR_ADAPTER=solar.adapters.SolisAdapter` and set `SOLAR_SOURCE_ID` to a distinct local alias, such as `roof-solis`. Keep the logger address and serial in private configuration. The serial identifies the logger in the Solarman frame. This local transport uses no separate username or password. Use the [Compose setup and trial procedure](docker.md#poll-solis-generation-on-a-private-lan) for operator checks.

Each poll opens one connection and issues Modbus function `0x04` at unit ID 1 for the 11 input registers starting at zero-based address 3004. The adapter closes the connection after the read. It uses a four-second socket timeout without automatic reconnect or in-poll retries. The [shared scheduler](docker.md#hand-over-scheduled-collection) bounds the whole job and uses jittered backoff after failure.

| Register | Application measurement |
| --- | --- |
| 3004–3005 | Signed 32-bit AC power in W, high word first. Negative power leaves generation unknown and allows the daily energy reading to be stored as a partial observation. |
| 3014 | Unsigned 16-bit daily generation in tenths of a kWh. Multiply by 100 to store whole Wh in `inverter_daily_energy_wh`. |

A complete block with zero AC watts records zero generation. A timeout or disconnected logger records a collection failure and leaves the last observation available with its original timestamp. A malformed or truncated response fails before storage. The reply must match the requested Modbus unit, function and byte count and pass the checksum checks. The block contains no device timestamp, so the collector uses its UTC read time rounded down to the second. Same-second replays follow the usual first-write-wins rule. A responding logger that repeats the same register values can look fresh because the source provides no independent timestamp.

The adapter declares only generation channels. Grid import/export, household use, battery flows, DC power and lifetime energy remain unavailable. The daily counter is stored for reconciliation. The dashboard reports integrated AC power and measured coverage from the [energy calculation](#solar-energy-and-coverage). It continues to omit the grid and household usage views for this source.

## WS2910 storage mapping

The [six reviewed #5 observations](https://github.com/mattporritt/django-solarweather/issues/5) are the reference for this mapping. The operator confirmed indoor and outdoor temperatures and outdoor humidity. The other units below are inferred from the field names and observed values. Confirm the pressure, wind, light and rain units against the console during [#32](https://github.com/mattporritt/django-solarweather/issues/32). The dry trial could only verify that reported zeroes and nonzero cumulative amounts are present. Confirm rate and counter behaviour during rain and across resets.

| Upload key | Input and conversion | Weather storage |
| --- | --- | --- |
| `dateutc` | UTC calendar time to an aware UTC datetime and integer Unix seconds | `date_utc`, `time_stamp`. Derive `time_year`, `time_month`, `time_day` in configured `TIME_ZONE`. |
| `tempinf` | °F to °C, subtract 32 then multiply by 5/9 | `indoor_temp` |
| `humidityin` | % as reported | `indoor_humidity` |
| `baromrelin` | inHg to hPa, multiply by 33.86389 | `pressure` (relative) |
| `baromabsin` | inHg to hPa, multiply by 33.86389 | `absolute_pressure` |
| `tempf` | °F to °C, subtract 32 then multiply by 5/9 | `outdoor_temp` |
| `humidity` | % as reported | `outdoor_humidity` |
| `winddir` | Degrees as reported | `wind_direction` |
| `windspeedmph` | mph to km/h, multiply by 1.60934 | `wind_speed` |
| `windgustmph` | mph to km/h, multiply by 1.60934 | `wind_gust` (current) |
| `maxdailygust` | mph to km/h, multiply by 1.60934 | `daily_max_gust` (console's daily maximum) |
| `solarradiation` | W/m² as reported | `solar_radiation` |
| `uv` | Integer UV index as reported | `uv_index` |
| `rainratein` | in/h to mm/h, multiply by 25.4 | `rain_rate` |
| `eventrainin` | in to mm, multiply by 25.4 | `event_rain` |
| `hourlyrainin` | in to mm, multiply by 25.4 | `hourly_rain` |
| `dailyrainin` | in to mm, multiply by 25.4 | `daily_rain` |
| `weeklyrainin` | in to mm, multiply by 25.4 | `weekly_rain` |
| `monthlyrainin` | in to mm, multiply by 25.4 | `monthly_rain` |
| `yearlyrainin` | in to mm, multiply by 25.4 | `yearly_rain` |
| `totalrainin` | in to mm, multiply by 25.4 | `total_rain` |
| `interval` | Positive integer seconds reported by the console | `upload_interval_seconds` |
| Configured source alias | Local `WEATHER_SOURCE_ID` | `source_id` |
| Server receipt time | Timezone-aware server timestamp | `received_at` |

Conversions round to three decimal places using the existing unit helpers. The reported interval is optional metadata. Collection cadence and receipt time remain independent of it. Omitted channels are unknown and explicit zeroes are stored. Each rain counter is a snapshot of the console's own window or counter state. A decrease, including a reset to zero, is stored as reported. Reports can show the snapshot and its extrema. Summing snapshots or combining the overlapping counters would double-count rainfall. The console's daily maximum gust is likewise stored separately from the current gust and from SolarWeather's computed daily extrema.

The legacy `rain` field stores the existing `rainin` amount in mm. The application does not record a reliable measurement window for historical values. The live card uses **Rate mm/h** for adapters declaring `rain_rate` and **Legacy amount mm** otherwise. The dated card uses the selected day's final observation. It displays a reported rate, including zero, or falls back to an available legacy amount. When both values are unknown, it shows an em dash with the configured adapter's label. The live and dated weather JSON include independent measurement keys. Ecowitt uploads leave legacy `rain` unknown.

For [#12](https://github.com/mattporritt/django-solarweather/issues/12), use `weather.ecowitt.normalize` on decoded form strings and declare `weather.ecowitt.CHANNELS` on the receiver's adapter. The shared ingestion service validates and stores the resulting sample. The mapping only reads the reviewed keys. HTTP routing, credential handling, durable acknowledgement and receiver replay belong to #12.

Migration `weather.0005_ecowitt_observations` adds seven nullable columns to the partitioned weather table. Existing rows keep their IDs, units, aliases and timestamps. The added columns start as NULL. Schedule the DDL during a collector pause and back up first. To roll back just this change, stop collectors and web workers, back up the upgraded database, run `python manage.py migrate weather 0004`, and deploy the prior revision. Reversal drops the seven new columns and their values. Rows and shared measurements remain. Export or retain a backup of the expanded data before reversing once Ecowitt observations are in use.

Run `python manage.py test weather.test.test_ecowitt --noinput` against disposable PostgreSQL. The suite compares existing rows through upgrade and reversal, replays all six sanitised observations at the storage boundary, and exercises synthetic partial, reset, duplicate and late observations. The HTTP replay and physical trial are tracked separately.

## Upgrade, replay and rollback

Stop collectors before upgrading and take a verified PostgreSQL backup. Run `python manage.py migrate --noinput` before restarting the web and collection processes. The migrations add metadata and allow missing values on the existing partitioned tables. They preserve row IDs, measurements, both timestamp representations and historical period fields. Existing rows get the two default legacy aliases, quality `legacy` and unknown receipt times. The migrations take locks while altering the tables and building partition indexes. Rehearse on a restored copy to determine the maintenance window.

New observations are unique per domain, source alias and UTC second. The first valid write wins, including when simultaneous deliveries conflict. The legacy archive can contain multiple different rows in the same second. All remain visible in historical reports. A replay at an existing legacy source/second is acknowledged without adding a row. Resend accepted payloads unchanged. If historical collisions require reconciliation, review those raw measurements before modifying them. Late samples affect their own periods and only advance the latest reading if their observation time is newer. Latest readings are read from committed rows, so a cache clear or restart does not require contacting a device.

To reverse before accepting partial samples, stop collectors and web workers, take another backup, then run `python manage.py migrate weather 0003` and `python manage.py migrate solar 0005` before deploying the previous application revision. The old schema requires all legacy fields, and PostgreSQL will reject reversal for a table with new nulls in those fields. Reversal also drops source and receipt metadata. Once new sources or partial rows are in use, restore the verified pre-upgrade backup into a separate database and reconcile observations from the upgraded database before switching. Preserve the upgraded volume until reconciliation is complete.

The [WS2910 trial](device-discovery.md#physical-trial-results) supplied six filtered samples in [#5](https://github.com/mattporritt/django-solarweather/issues/5). Map the retained fields in [#31](https://github.com/mattporritt/django-solarweather/issues/31) before merging [#12](https://github.com/mattporritt/django-solarweather/issues/12). Keep rain rate separate from cumulative counters and current gust separate from daily maximum gust. Validate the physical application path in [#32](https://github.com/mattporritt/django-solarweather/issues/32).

For simulated verification run `python manage.py test system.test.test_observations solar.test.test_solardata weather.test --noinput`. To rehearse an upgrade, load `weatherdata` and `solardata` with pre-upgrade code into disposable PostgreSQL, run the new migrations, and compare raw row counts, timestamps and measurements with the baseline. The suites use synthetic uploads and mocked inverter responses. Ecowitt and replacement inverter integration remain tracked in [#12](https://github.com/mattporritt/django-solarweather/issues/12) and [#19](https://github.com/mattporritt/django-solarweather/issues/19).

## Solar energy and coverage

Solar reports integrate the mean of two adjacent power readings in W over the elapsed UTC hours. For example, a linear change from 0 to 1,000 W over an hour gives 500 Wh in either direction. The old calculation added the change in power to the mean. This exaggerated rises and could count falling generation as negative energy. Summing rectangles and triangles for the 207 intervals in the September 2021 fixture gives 14,529,022.5 watt-seconds over 4,140 seconds, or 4,035.8396 Wh instead of 4,020.6515 Wh.

Reports allow up to three poll intervals between readings (60 seconds by default), capped at one hour. This tolerates two missed polls. A larger gap or a missing endpoint leaves the interval unmeasured for that channel. Nothing is extrapolated before the first or after the last sample. Ties in legacy data use the lowest row ID for integration. Raw observations, peaks and trend points are unchanged.

Periods include their local start and exclude the next start. A valid interval spanning midnight uses the interpolated power at midnight to split the energy between dates. An observation outside the period can supply an endpoint but does not enter that period's chart. The same rule applies at week, month and year changes.

Both dashboards return `energy_coverage` for `day`, `week` and `month`. Each contains the actual `period_seconds` in the site timezone and the number of measured seconds for `inverter_ac_power` and `power_consumption`. Partial coverage includes a period still in progress. A channel with no valid interval shows an em dash. A measured zero stays zero.

The new cache version and gap limit separate these totals from earlier calculations. Restart web workers with the same poll interval as the collector. Totals rebuild on demand without a migration or a rewrite of the observations. To revert the calculation, restore the previous code and clear the application cache.

## Latest readings and reporting cache

Live JSON exposes the configured alias in `observation.source_id` and the observation instant in `observation.timestamp` as UTC epoch seconds. The solar dashboard reports weather light readings separately in `weather_observation` when weather is enabled. A valid partial reading can be the latest observation, with missing channels returned as null.

Weather extrema and solar peaks come from PostgreSQL. Cached solar energy totals are scoped by source alias, reporting period and its local start date, timezone, metrics and cache schema version. Solar reports select observations by timestamp in the web process's timezone. Each new solar reading revises the day, week, month and year keys for the UTC date and its adjacent dates in the same transaction as the reading. This covers period boundaries if the collector and web process use different timezones. Readers see the new revisions after commit, including when the collector uses a different timezone or cache directory. A rollback or replay leaves the revisions unchanged. If cache reads or writes fail, the dashboard calculates totals from PostgreSQL.

Set the same site `TIME_ZONE` for web and collection, including processes launched separately. Collection retains local date fields alongside the observation timestamp. The shared site timezone aligns reporting boundaries with monthly partitions.

On upgrade, apply `system.0001_solar_period_revision` with `python manage.py migrate --noinput` before restarting all web and collection processes. The migration adds a small revision table and leaves existing observations intact. Periods with existing data populate the cache on demand. To roll back, stop web and collection, deploy the previous release and clear its application cache before resuming. If you need to remove the revision table, run `python manage.py migrate system zero` with the newer code still present and the processes stopped. Removing the table discards only revision metadata. Clear the cache after an out-of-band fixture load, restore or SQL edit of observations, since these operations bypass ingestion.
