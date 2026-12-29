# Running multiple Docker web applications on one host

Use a dedicated hostname for SolarWeather. Templates and JavaScript use root-relative paths, so a subdirectory such as `/solarweather/` would require application changes. The host's existing reverse proxy owns ports 80 and 443 and routes by hostname. SolarWeather does not install a second proxy.

**Scope.** This guide describes local routing on a trusted network. The application has no built-in viewer authentication and the legacy station handler writes through a GET request. Keep remote access disabled until [#25](https://github.com/mattporritt/django-solarweather/issues/25) has a tested authentication and routing design.

## Choose one upstream

| Existing reverse proxy | SolarWeather configuration | Example upstream |
| --- | --- | --- |
| Process on the host | Default [Compose file](../compose.yaml), publish only to loopback on an unused port | `http://127.0.0.1:18080` |
| Container in a different Compose project | Add [the proxy override](../compose.proxy.yaml) and a dedicated proxy network, publish no host port | `http://solarweather-web:8000` |

Start with [the Docker guide](docker.md) for prerequisites and secrets. Set a unique, stable Compose project name **before first startup**. In an existing installation use the original name to retain the original volumes. The examples assume a project called `solarweather`. Use the actual local hostname in place of `weather.example.test`.

In the SolarWeather `.env` set

```dotenv
COMPOSE_PROJECT_NAME=solarweather
DJANGO_ALLOWED_HOSTS=localhost,127.0.0.1,weather.example.test
```

Keep the host header from the incoming request. The container health check needs `127.0.0.1`. Leave the database, cache, migrations, scheduler and `/source-health/` private. Choose limits after measuring available CPU, memory and disk I/O during busy periods. Schedule backfills and benchmarks away from peak activity. [#22](https://github.com/mattporritt/django-solarweather/issues/22) covers the deployment trial.

### Option A. Host reverse proxy

Add `WEB_BIND=127.0.0.1` and `WEB_PORT=18080` to the SolarWeather `.env` after confirming the port is free. Use the normal `docker compose up -d --build --wait` command. Route the dedicated hostname to the loopback upstream. Check the local origin before changing the proxy.

```sh
curl -fsS -H 'Host: weather.example.test' http://127.0.0.1:18080/healthz/
```

An ordinary bridge-networked proxy container has its own loopback. Use option B for that arrangement. See [Docker port publishing](https://docs.docker.com/engine/network/port-publishing/) for host binding behaviour.

### Option B. Container reverse proxy

Use a recent Compose plugin with support for [`!reset`](https://docs.docker.com/reference/compose-file/merge/). Add the following to the SolarWeather `.env` to select both files consistently on Linux. Alternatively pass both `-f` arguments to every Compose command.

```dotenv
COMPOSE_FILE=compose.yaml:compose.proxy.yaml
SOLARWEATHER_PROXY_NETWORK=solarweather-ingress
```

Create an [external Docker network](https://docs.docker.com/compose/how-tos/networking/) once for this app and the shared proxy. If it exists already, verify its membership before reuse. The proxy should have a separate network for each unrelated app.

```sh
docker network create solarweather-ingress
docker compose config --quiet
docker compose up -d --build --wait
docker compose ps -a
docker port "$(docker compose ps -q web)"
```

The last command should print no port bindings. The application remains reachable on container port 8000. A published port indicates the override was not applied. Do not route traffic until this is corrected.

In the **proxy project's** Compose file, add the network to the proxy service while preserving its existing networks. The following is a fragment to merge into that project.

```yaml
services:
  proxy:
    networks:
      - default
      - solarweather_ingress

networks:
  solarweather_ingress:
    external: true
    name: solarweather-ingress
```

Route to `http://solarweather-web:8000`. The alias is the SolarWeather Compose project name followed by `-web`. Avoid routing to a generic `web` alias shared by several stacks. Point only the SolarWeather virtual host at this upstream. Keep the proxy's other virtual hosts unchanged. Account for changing container addresses when the web service is recreated.

## Verify and roll back

1. Confirm the proxy resolves the intended alias and the private network contains only the web service and proxy. In option A, verify the binding remains loopback-only. Verify PostgreSQL has no published port in either mode.
2. Use the trusted local hostname to check both dashboards, history, chart assets and `/dataajax/`. Confirm another app still serves its own hostname. Keep `/healthz/` available for internal checks only. Deny `/weatherstation/` and `/ecowitt` on the browser listener. On a separate LAN-only listener, allow the station's source address and forward just its configured upload method and path. For Ecowitt, forward `POST /ecowitt` with a 4 KiB body limit. Restrict the listener at the network boundary as well. Avoid logging query strings and request bodies on upload routes.
3. Check log rotation, disk usage, latency and collection lag with other applications active. The Actions Compose job verifies the upstream from a disposable container. It does not configure or test a production reverse proxy.
4. To revert, remove the SolarWeather virtual host and detach only its dedicated proxy network from the proxy. Restore the previous SolarWeather `.env` and Compose file selection, retaining its project name. Reapply the previous Compose configuration and check health and observation counts. Leave data volumes, other apps, their networks and the shared proxy intact.

## Future remote access

A DNS entry alone does not grant secure remote access. [Issue #25](https://github.com/mattporritt/django-solarweather/issues/25) compares an authenticated outbound tunnel with other options, including a private VPN. An ordinary browser without client software is the preferred experience. Require identity checks and HTTPS before allowing access to the dashboards or JSON. Keep local collection independent of the internet. No domain, tunnel provider or public route is configured by these files.
