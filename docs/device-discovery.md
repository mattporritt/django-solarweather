# Device integration notes

These notes separate what the labels and manuals establish from what needs a live sample. The project can start without either device. The Docker solar profile still expects Fronius hardware.

## Ecowitt WS2910 and WS69

The WS69 outdoor array reports to the WS2910 console. Configure the **console** to send data. The [WS2910 manual, sections 6 and 7](https://oss.ecowitt.net/uploads/20250408/WS2910%20PA0902776H10.pdf) documents a custom server option. Prefer that over DNS changes. The [console specification](https://shop.ecowitt.com/products/ws2910_c) suggests one-minute uploads. Measure the actual interval on the installed firmware.

### Short local trial for [#5](https://github.com/mattporritt/django-solarweather/issues/5)

Use the [temporary receiver](../tools/ecowitt_probe.py) on the host, independently of Django and Docker. It accepts form-encoded HTTP POSTs at `/ecowitt` from one IPv4 address. It prints selected numeric observations and the UTC timestamp without saving requests. Unknown fields, station identifiers and passkeys are excluded. This is a hypothesis to test on the console. It is **not** a production ingestion endpoint.

1. Note firmware, available protocol options and the existing custom destination privately. Keep photos, identifiers and credentials out of GitHub. If a custom service is already active, schedule the trial so a temporary interruption is acceptable.
2. Choose a host on the same trusted network. Limit access to the console. Run the following with the host and station addresses from your local network. A source address check is no substitute for network access control. Do not expose this HTTP service to the internet.

   ```sh
   python3 tools/ecowitt_probe.py --bind "$HOST_LAN_IP" --station "$CONSOLE_LAN_IP" --port 8765
   ```

3. In the Ecowitt app, open the console's **Others → DIY Upload Servers → Customized** settings, or use **Weather Services** in its web interface. Select the Ecowitt format. Enter the receiving host address, port `8765` and path `/ecowitt`. If the app inserts the first slash, enter `ecowitt`. Try 60 seconds. See the [custom upload instructions](https://www.home-assistant.io/integrations/ecowitt/#configuration) for variations between interfaces.
4. Compare the three reported samples with the console. Check the UTC timestamp, received intervals, indoor and outdoor temperature, wind, pressure, UV, radiation and rainfall units. Check that zeroes survive and absent fields stay absent. The receiver sends HTTP 200 with `success`. Record whether the console repeats the same observation. Do not infer a rain rate from a running total.
5. The receiver exits after three accepted uploads or five minutes. Restore the previous custom server setting immediately after the trial. Verify normal reporting resumes. If no uploads arrive, check the firmware, selected protocol, local routing, path and receiver addresses before proposing a fallback. Avoid logging raw requests.

For a local check with synthetic data, run `python3 -m unittest discover -s tools`. To exercise the command itself, run `python3 tools/ecowitt_probe.py` without arguments and use a second terminal on the same host.

```sh
for value in 68 69 70; do
  curl -fsS --data "tempf=$value&humidity=45&uv=0" http://127.0.0.1:8765/ecowitt
done
```

**Decision pending.** Save reviewed, sanitised normal and partial samples and confirm acknowledgement behaviour before implementing [#12](https://github.com/mattporritt/django-solarweather/issues/12). The legacy GET handler at `/weatherstation/` assumes the older station's fields. It cannot receive this trial.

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
