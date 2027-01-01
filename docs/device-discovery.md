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

### Read-only interface comparison for [#6](https://github.com/mattporritt/django-solarweather/issues/6)

| Route | Support and access | Cadence and outage behaviour |
| --- | --- | --- |
| **Installed EN2-8M via Solarman V5** | A community report identifies an EN2-8M running firmware `MW_08_512_0501_1.82` with a Solis RHI-5K-48ES-5G. The client documentation describes local TCP with encapsulated Modbus RTU and requires the logger address and logger serial. The report concerns a different inverter. The physical trial below confirms local generation reads on the installed 4G model and logger firmware. [Community report](https://github.com/jmccrohan/pysolarmanv5/issues/11), [client reference](https://pysolarmanv5.readthedocs.io/en/stable/api_reference.html), [protocol notes](https://pysolarmanv5.readthedocs.io/en/latest/solarmanv5_protocol.html) | The documented transport is local. Minimum supported interval, connection limits, coexistence with the current collector and behaviour at night or during an internet outage remain unknown for this unit. |
| **Vendor-documented Modbus TCP or RS-485 RTU** | Solis documents Modbus TCP on the S2-WL-ST and publishes inverter register tables. Confirm applicability to the exact inverter and firmware. Evaluate RTU only through an already installed, authorised reader whose owner can confirm bus ownership. Limit the trial to documented telemetry registers and use the specified read function, `0x03` or `0x04`. [S2-WL-ST procedure](https://solis-service.solisinverters.com/en/support/solutions/articles/44002530087-solis-s2-wl-st-modbus-tcp-communication), [Solis register tables](https://solis-service.solisinverters.com/en/support/solutions/articles/44002663852-how-to-obtain-the-modus-table-for-grid-and-hybrid-inverters), [Modbus function definitions](https://www.modbus.org/introduction-to-modbus) | These are local paths. Solis says enabling TCP on its S2-WL-ST disconnects that logger from SolisCloud. That procedure cannot be applied within this trial. Confirm the minimum interval, concurrency and stale or unavailable behaviour on any interface already enabled. |
| **SolisCloud Data Access API** | Fallback if the plant is already registered and Solis approves the owner's account. Confirm account eligibility and the applicable API version and quotas through Solis. Use only Data Access queries such as `inverterDetail` and `inverterDay` after approval. Compare the documented AC generation and energy fields with the installed device. [End-user access request](https://solis-service.solisinverters.com/en/support/solutions/articles/44002212561), [current Data Access reference](https://developer.soliscloud.com/guide/data-access-user.html), [v2.0 PDF](https://oss.soliscloud.com/templet/SolisCloud%20Platform%20API%20Document%20V2.0.pdf#page=12) | Solis describes five-minute uploads as snapshots. The current Data Access guide lists 10 requests per second, while the linked v2.0 PDF lists two per second for `inverterDetail`. Confirm the account's limits and poll no faster than the observed source update cadence. Fresh telemetry depends on the site uploading and the client reaching SolisCloud. Check provider timestamps for stale data and verify any backfill before relying on it. [SolisCloud snapshots](https://solis-service.solisinverters.com/en/support/solutions/articles/44002686962-why-is-data-in-soliscloud-not-shown-as-expected-) |
| **Existing authorised grid bridge** | Ask the owner or installer whether a linked meter, current sensor or bridge already exposes site power. Record the bridge model, documented read interface, read permission and measurement point. No such link is established by the E350 display. For eligible CitiPower or Powercor customers, a distributor-approved Zigbee Smart Energy device is a possible separate route. Pairing new equipment is outside this trial. [Distributor eligibility and connection process](https://www.powercor.com.au/news-and-media/blog/connecting-an-in-home-usage-device) | Verify the existing bridge's update interval, limits, timestamp semantics and whether it works on the LAN during internet loss. Check whether it provides directional instantaneous W and separate import and export counters. Use authorised interval energy exports for reconciliation if available. |

### Operator verification

Perform the trial with the plant owner's permission on the existing monitoring setup. Keep the trial to display pages, published telemetry queries and already authorised interfaces. If the next step requires a configuration change, new pairing, wiring, an additional RTU master or device control, record the prerequisite and stop that route.

1. **Identify the equipment.** Record the exact inverter model and phase count from the external nameplate or installer record. Read the inverter firmware versions (including HMI/DSP or main/slave where shown) and logger firmware from an existing status screen or owner portal. Confirm the E350 type and any actual grid or battery link from owner or installer records. For each fact record its source and leave unavailable fields marked unknown.
2. **Choose one route.** Start with an already enabled, documented local read path. For Modbus, get the exact document revision, unit ID, address convention, approved register range, register widths, byte and word order, signedness and scale before reading. For Solarman V5, use the existing owner-known address and serial. With a documented candidate map, use one read of the model and DSP version to confirm the route against the front panel before reading generation. If no local path qualifies, use the approved cloud Data Access route or a confirmed existing bridge. Log the client version, permissions, configured interval, expected source refresh interval, timeout and any retry limit. Start with a single read while the inverter is producing. Confirm it returns plausible AC generation and the existing monitor still receives updates before repeating.
3. **Compare measurements.** Capture at least three fresh observations while generating and repeat after sunset. Record the source update time, read time and simultaneous display time in UTC with the site timezone noted. Record the timestamp origin and precision. If the source supplies no timestamp, label the read time as a proxy. With delayed cloud data, compare against a trusted reading at the source timestamp or leave display agreement unresolved. Record original units, scaling and converted W or Wh (1 kW = 1,000 W and 1 kWh = 1,000 Wh). Agree on tolerance using display resolution, measurement timing and units before comparing. Record the measured update interval and compare a complete local day's generation counter or report with the trusted daily value, including coverage, gaps and resets.
4. **Verify direction and missing values.** Compare naturally occurring import and export with an independent directional meter indication when available. Document the raw sign and the normalized convention. SolarWeather uses positive grid W for import and negative grid W for export. Keep import and export energy as separate nonnegative Wh counters. If a battery is present, record whether each observed raw sign means charge or discharge and identify the measurement point. Publish household consumption only when the required time-aligned flows and meter boundaries support it. Record unsupported, unverified and stale readings as unavailable. Enter zero only for a fresh, verified measurement.
5. **Observe failures and finish.** Record any naturally occurring outage or night-time shutdown, the last fresh timestamp, stale responses or timeouts and the first fresh sample after recovery. Compare observations for any backfill. If a failure does not occur, leave physical outage behaviour unverified. Stop the reader, close trial sessions and confirm existing monitoring still updates. This trial has no database migration or configuration rollback.

Keep captures under `_smoke_test/issue-6/` and review them before sharing. Publish only the model and firmware, interface and document versions, timing, channels, values, units, evidence and verdict. Use source aliases and remove serial numbers, plant and meter IDs, addresses, account details, credentials and raw payloads.

#### Example evidence rows

These invented rows illustrate the evidence format. Use observed values and record the display timestamp and comparison tolerance in the real trial. Empty fields represent unavailable measurements. The outage row has a read time but no new observation.

| Case | Read time UTC | Observation time UTC | AC W | Display AC W | Daily generation Wh | Grid W | Import Wh | Export Wh | Battery W |
| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Generating | 2026-12-28T01:00:01Z | 2026-12-28T01:00:00Z | 2240 | 2240 | 5200 | | | | |
| Fresh zero | 2026-12-28T12:00:01Z | 2026-12-28T12:00:00Z | 0 | 0 | 18500 | | | | |
| Unavailable | 2026-12-28T12:05:01Z | | | | | | | | |

### Physical Solis trial

On 1 January 2027, the nameplate and display confirmed a single-phase 3 kW Solis-1P3K-4G, model code `A8` and software version `140016` (HMI `14`, DSP `16`). The communications address was `01`. The installed Wi-Fi logger was an EN2-8M running `MW_08_0501_1.44`. Its HTTP Status page showed a dash for AC power and displayed 2,597 kWh under Yield today. Use the verified Modbus daily generation reading for this installation. The logger accepted a local Solarman V5 connection on TCP 8899. [Solis firmware guide](https://usservice.solisinverters.com/support/solutions/articles/73000558553-how-to-determine-the-firmware-version-of-your-solis-inverter), [Solarman V5 client reference](https://pysolarmanv5.readthedocs.io/en/stable/api_reference.html)

The trial used `pysolarmanv5==3.0.6`, a four-second socket timeout and no automatic reconnect. Each request used Modbus function `0x04` and closed the connection after reading. The identity query at zero-based address 2999 returned `0x00A8` and `0x0016`, matching the display's model and DSP codes. Confirm register mappings against the installed model before reusing them. [Legacy Solis Grid-Connected Inverter Modbus documentation, section 5.2](https://solis-service.solisinverters.com/es/support/solutions/articles/44002663852-tabla-de-modbus-no-nda)

For generation, the client read 11 input registers starting at zero-based address 3004. The block starts with signed 32-bit AC watts and unsigned 32-bit DC watts. Lifetime generation is unsigned 32-bit whole kWh at 3008. Daily generation is unsigned 16-bit tenths of a kWh at 3014. Multi-register readings use the high word first. The fixture below retains the read time in UTC as a proxy because that block carries no observation timestamp.

| Read time (UTC) | AC W | DC W | Daily generation Wh | Lifetime register as Wh (unverified scale) | Display evidence |
| --- | ---: | ---: | ---: | ---: | --- |
| 2027-01-01T00:49:54Z | 1343 | 1378 | 3800 | 25970000 | LAN sample only |
| 2027-01-01T00:54:23Z | 845 | 867 | 3800 | 25970000 | Operator confirmed AC power and daily generation matched |

The second sample was taken at 11:54:23 AEDT. The operator did not supply a separate display timestamp. The logger's web page remained reachable and continued to report its remote server as connected after the first generation read. The trial used the existing LAN configuration and changed no device settings.

### Discovery decision

**Verified route for generation-only telemetry.** The installed EN2-8M forwards read-only generation queries. Use this route when scoping [#19](https://github.com/mattporritt/django-solarweather/issues/19). The daylight comparison confirms AC watts and daily energy. DC power and the lifetime register still need an independent display comparison. The lifetime column uses the legacy document's scale and remains provisional. Usable cadence, overnight and offline behaviour, recovery, full-day reconciliation and grid or battery readings remain open. Continue to treat grid, battery and household flows as unavailable until independently verified. Keep [#6](https://github.com/mattporritt/django-solarweather/issues/6) open for the remaining physical checks.
