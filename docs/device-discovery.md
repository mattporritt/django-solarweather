# Device integration notes

These notes separate what the labels and manuals establish from what needs a live sample. The project can start without either device. The Docker solar profile still expects Fronius hardware.

## Ecowitt WS2910 and WS69

The WS69 outdoor array reports to the WS2910 console. Configure the **console** to send data. The [WS2910 manual, sections 6 and 7](https://oss.ecowitt.net/uploads/20250408/WS2910%20PA0902776H10.pdf) documents a custom server option. Prefer that over DNS changes. The [console specification](https://shop.ecowitt.com/products/ws2910_c) suggests one-minute uploads. Measure the actual interval on the installed firmware.

### Physical trial results

On 29 December 2026 the physical WS2910 sent six form-encoded HTTP POSTs to `/ecowitt` on the standalone probe at revision `75b9782`. This proved local delivery. Django, Docker and PostgreSQL were outside the trial.

| Run | Observation times (UTC) | Inter-arrival times (s) | HTTP responses |
| --- | --- | --- | --- |
| Normal | 01:10:23, 01:11:23, 01:12:22 | 59.42, 59.43 | 200, 200, 200 |
| Retry | 01:13:19, 01:14:19, 01:15:18 | 59.40, 59.37 | 503, 200, 200 |

The probe accepted `application/x-www-form-urlencoded` and returned `success` on 200 or `retry trial` on 503. Both subsequent observations were newer. No replay appeared in 118.77 seconds. Later retry behaviour is unknown. The operator confirmed the initial outdoor temperature (31.8 °C), outdoor humidity (36%) and indoor temperature (25.2 °C).

All six samples reported a 60-second interval and the same 22 retained keys. Expected units from field names and values are °F, % humidity, inHg, degrees, mph, W/m², UV index, inches per hour and inches for rain counters. The dry trial did not establish wet-weather rate or reset behaviour.

Use the six sanitised rows in [#5](https://github.com/mattporritt/django-solarweather/issues/5) for [#31](https://github.com/mattporritt/django-solarweather/issues/31) storage and [#12](https://github.com/mattporritt/django-solarweather/issues/12) replay. No partial sample was observed. Label any simulated partial or reset cases explicitly. Firmware, available settings and restoration of the previous destination still need confirmation. Verify the application separately in [#32](https://github.com/mattporritt/django-solarweather/issues/32).

### Repeat the local trial for [#5](https://github.com/mattporritt/django-solarweather/issues/5)

Use the [temporary receiver](../tools/ecowitt_probe.py) on the host, independently of Django and Docker. It accepts form-encoded HTTP POSTs at `/ecowitt` from one IPv4 address. It prints selected numeric observations and the UTC timestamp without saving requests. Unknown fields, station identifiers and passkeys are excluded. The probe runs independently of the legacy GET handler and writes no observations to PostgreSQL.

1. Record the installed console firmware version, available upload protocols and available interval settings. Save the current custom destination and enable state privately so you can restore them. Keep photos, identifiers and credentials out of GitHub. If a custom service is already active, schedule the trial so a temporary interruption is acceptable.
2. Choose a host on the same trusted network. Limit access to the console. Run the following with the host and station addresses from your local network. A source address check is no substitute for network access control. Do not expose this HTTP service to the internet.

   ```sh
   python3 tools/ecowitt_probe.py --bind "$HOST_LAN_IP" --station "$CONSOLE_LAN_IP" --port 8765
   ```

3. In the Ecowitt app, open the console's **Others → DIY Upload Servers → Customized** settings, or use **Weather Services** in its web interface. Select the Ecowitt format. Enter the receiving host address, port `8765` and path `/ecowitt`. If the app inserts the first slash, enter `ecowitt`. Try 60 seconds. See the [custom upload instructions](https://www.home-assistant.io/integrations/ecowitt/#configuration) for variations between interfaces.
4. In the first run, the receiver responds to valid uploads with HTTP 200 and the text `success`. Compare the three samples with simultaneous console readings. Use `interval_seconds` for measured arrival cadence and compare the reported `dateutc` with the console time converted to UTC. Record the units, including Fahrenheit, inHg, mph, inches and W/m² where the values and field names support them. Record which indoor channels, absolute and relative pressure, rain rate and totals, UV and solar radiation are present. Preserve absent keys and measured zeroes in the examples. Keep rain rate and running totals separate.
5. After establishing normal delivery, repeat the receiver command with `--reject-first` while the console still points at the trial destination. It returns HTTP 503 with the text `retry trial` once for the first valid upload, then HTTP 200 for the next two. Compare the `dateutc` on the 503 row with those on later rows to see whether the rejected observation reappears. Each `interval_seconds` measures the time since the preceding valid upload. To estimate the replay delay, add those intervals from the row after the 503 through the matching replay row, inclusive. For example, if a newer observation arrives after 0.12 seconds and the replay follows 0.30 seconds later, the delay from rejection is about 0.42 seconds. A newer observation establishes that reporting resumed. If the rejected timestamp is missing or no repeat is seen, record that limit and the length of the observation window.
6. Each run ends after three valid uploads or a five-minute wait. Stop the receiver and restore the previous custom destination and enable state immediately after the trial, including after a timeout. Verify normal reporting resumes. If no uploads arrive, check firmware, protocol, local routing, path and receiver addresses before evaluating a fallback.

Keep any local trial output in `_smoke_test/issue-5/`. Review it before sharing. For #5, report the installed firmware, protocol and interval choices, measured cadence, successful request method/path/content type, receiver response, retry result and restoration outcome. Attach reviewed normal and partial field examples with timestamps, field names, units and zeroes intact. Use an observed partial sample if one occurs. Record it as pending if every observed upload is complete. Keep addresses, passkeys, IDs and raw requests private.

For a local check with synthetic data, run `python3 -m unittest discover -s tools`. To exercise the command itself, run `python3 tools/ecowitt_probe.py` without arguments and use a second terminal on the same host.

```sh
for value in 68 69 70; do
  curl -fsS --data "tempf=$value&humidity=45&uv=0" http://127.0.0.1:8765/ecowitt
done
```

To check replay timing, start a new receiver with `--reject-first` and send these synthetic uploads in order. The response codes are 503, 200 and 200. The final row repeats the rejected timestamp. Add the second and third rows' `interval_seconds` to estimate the delay.

```sh
for observation in '00:10:00' '00:11:00' '00:10:00'; do
  curl -sS -o /dev/null -w '%{http_code}\n' \
    --data-urlencode "dateutc=2026-12-28 $observation" --data 'tempf=68.0' \
    http://127.0.0.1:8765/ecowitt
  sleep 1
done
```

**Fallback if customised upload is unavailable.** Ecowitt lists the GW1100 as a supported device for its [local HTTP polling integration](https://github.com/Ecowitt/ha-ecowitt-iot#usage), and the [WS69 manual](https://oss.ecowitt.net/uploads/20250409/WS69250403.pdf#page=15) lists that gateway as a compatible receiver. Evaluate a region-matched GW1100 with the WS69 and read it over the LAN. This adds a gateway and a poller or bridge, and the gateway's indoor and pressure readings describe its own location. Check field coverage, sample timing and firmware compatibility before choosing it. Ecowitt lists the WS2910 for push uploads in its compatibility matrix.

## Solis and grid measurements

| Component | Evidence from the photos | Remaining checks |
| --- | --- | --- |
| Solis 4G Series inverter | Front panel identifies the product family. | Confirm exact model, rated output, phase arrangement and firmware from the external rating plate or owner records. |
| EN2-8M Wi-Fi logger | Printed marking and serial correspond to the reported access point. | Confirm logger firmware and supported read interface. The access point alone does not establish protocol compatibility. |
| Landis+Gyr E350, type U3400 | Utility meter with import and export totals on its display legend. | Establish an authorised, machine-readable grid source. No evidence yet that the inverter sees meter readings. |

### Read-only decision for [#6](https://github.com/mattporritt/django-solarweather/issues/6)

1. **Generation first.** Confirm device details in the owner's monitoring account or installer documentation. Seek the read-only telemetry interface and matching register or field documentation. A [community compatibility report](https://github.com/jmccrohan/pysolarmanv5/issues/11) describes an EN2-8M Wi-Fi logger with Solarman V5. That makes a local reader worth evaluating. Support on this firmware remains unverified. Do not use the Fronius URLs or assume their polling interval is suitable.
2. **Cloud fallback.** If the plant is registered with SolisCloud, the [Solis API access process](https://solis-service.solisinverters.com/en/support/solutions/articles/44002212561) is an alternative for eligible end users. Check the actual update interval, available channels, rate limits, permission requirements and behaviour without internet before choosing it.
3. **Grid data separately.** Determine whether an existing meter or current sensor already supplies signed grid power to the inverter. Otherwise check eligibility for a [distributor-supported Zigbee Smart Energy device](https://powercor.com.au/news-and-media/blog/connecting-an-in-home-usage-device) or use authorised interval exports for reconciliation. Confirm the actual device exposes the required channels before choosing a bridge. An interval energy total cannot substitute for an instantaneous power measurement.
4. **Acceptance.** Compare simultaneous daytime and overnight observations with the display or trusted report. Distinguish AC W, accumulated Wh, direction of flow, missing channels and idle equipment. Reconcile one complete local day with coverage and an agreed tolerance. Record a sanitised fixture and the chosen interface before enabling [#19](https://github.com/mattporritt/django-solarweather/issues/19).

**Decision pending.** Keep the new solar adapter disabled until read access is confirmed. If only production is available, show production alone. Leave imported, exported and household power unavailable until the relevant flows and their timing are known. No changes to the electrical installation, meter, logger or network are required for the software baseline.
