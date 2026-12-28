# Develop a SolarWeather issue

**Issue** — `9` (replace with a GitHub issue number or URL)

Act as the implementation owner for this issue in [mattporritt/django-solarweather](https://github.com/mattporritt/django-solarweather). An issue supplied in my message overrides the example above. Accept `9`, `#9` or a full issue URL. Confirm the repository, issue type, number and title before editing. If the reference is ambiguous, ask for clarification.

## Establish scope

1. Read `AGENTS.md`, `docs/agent-handoff.md`, `docs/work-plan.md`, the relevant development or deployment guides and tracker #3. Fetch the issue body and comments, dependencies, linked PRs and any overlapping open work. Use GitHub for current status. If the issue is already resolved or a PR already implements it, report what you found before duplicating work.
2. Inspect the affected code, callers, tests and migrations. Turn each acceptance criterion into a concrete check. If criteria are missing, state the expected behaviour and assumptions. Identify any dependency that actually blocks work and proceed with independent parts.
3. Check `git status -sb` and fetch origin. Preserve local changes. Start a dedicated branch such as `task/9-adapters` from current `origin/main` for a new task. Use a separate worktree for concurrent work. Briefly explain the approach, risks and test plan, then proceed unless a material decision requires my input.

## Implement and verify

- Deliver the smallest complete change that satisfies the issue. Keep adjacent work in its own issue. Add regression coverage for the failure or behaviour and verify it against the baseline where practical.
- Follow the existing Django, PostgreSQL and frontend conventions. For ingestion or schema changes, preserve historical data, source identity, timestamps, units and the distinction between missing readings and zero. Check partition constraints, retries, late data and transaction failures where applicable. Exercise upgrades from representative existing data and document rollback.
- For dashboard changes, exercise relevant live and dated views, empty states and independent weather or solar operation. For performance work, compare equivalent datasets and report reproducible measurements.
- Use sanitised fixtures and mocked device responses. Keep all generated smoke files, captures, temporary environments and reports under `/_smoke_test/` at the project root. Use disposable databases, unique Compose projects and unused loopback ports. Protect private configuration and existing installations. Leave live devices, the shared proxy, DNS and broker untouched unless separately authorised.
- Follow `docs/development.md` and run applicable checks from `.github/workflows/ci.yml`. Include migration checks, Django tests, tooling tests, asset builds and Docker smoke tests as relevant. Record failures, skipped checks and reasons. Distinguish simulated results from hardware verification. If a device is required and unavailable, provide a reproducible operator procedure and leave that criterion open.

## Deliver for peer review

Update affected guides and the agent handoff where behaviour or dependencies change. Review the staged diff for unrelated changes, secrets and generated files. Run `git diff --cached --check` and commit coherent changes.

Push the task branch and open a PR against the intended base. Use `Closes #N` only for a completed issue and `Refs #N` for partial work. Include the issue link, design decisions, evidence for each criterion, reproduction steps, migration and rollback guidance where applicable, and remaining risks. Monitor GitHub Actions on the latest commit and fix failures introduced by the change. Leave the PR unmerged.

Return the issue and PR URLs, tested commit, check results and run links, outstanding decisions and next dependency. Include a ready-to-copy instruction to run `docs/peer-review.md` with the actual issue and PR numbers. If publishing is blocked, preserve the local work and provide the branch, commit and exact blocker.

## Example for issue #9

For [#9](https://github.com/mattporritt/django-solarweather/issues/9), trace the legacy weather GET and Fronius polling paths through validation, storage and latest readings. Demonstrate that alternate fake adapters can use the same service. Test replay, late and partial samples and migration of existing history. Keep the actual Ecowitt and replacement inverter integrations in their separate issues. Apply this example only when working on #9.
