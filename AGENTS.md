# Working on SolarWeather

Start with [the agent handoff](docs/agent-handoff.md) and the [GitHub tracker](https://github.com/mattporritt/django-solarweather/issues/3). Read the target issue, its acceptance criteria and any open PRs first. Use the current checkout and GitHub for status. Prior chat, private photos and access to physical devices are unnecessary for the software tasks.

## Workspace

- Put all generated smoke test files, temporary test environments, captures and benchmark output in `/_smoke_test/` at the project root. Use a task-specific subdirectory. Keep permanent regression tests in their existing test suites.
- Use a separate branch and, for concurrent work, a separate worktree or clone per task. Use distinct Compose project names and loopback ports. Never reuse a running installation's volumes or database for tests.
- Keep `.env`, `solarweather/settings_local.py`, device IDs, network addresses, raw uploads and database dumps private. Only commit sanitised examples. Check the staged diff before publishing.
- Keep the shared host's reverse proxy, other applications and local broker independent. A local task does not require changing routes, DNS, live device settings or the production database.

## Development

- Follow [development setup](docs/development.md) for Python, Node and PostgreSQL. The application uses partitioned PostgreSQL tables. Keep generated bundles out of Git and edit `solarweather/staticfiles/jssrc/` and `solarweather/staticfiles/scss/` directly.
- Check schema changes against existing migrations and a disposable PostgreSQL database. Keep observed timestamps, units and source identities intact. Unknown observations must remain distinguishable from zero.
- Exercise both live and dated views where relevant. Use fixtures for integrations. Report simulated, emulated and physical-device results separately.
- Run the relevant checks from [CI](.github/workflows/ci.yml). Include the issue, test commands and outcomes, limitations, migration or rollback implications and next dependency in your handoff. Update the guide that describes any changed behaviour.
