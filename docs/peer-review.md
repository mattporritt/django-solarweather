# Peer review a SolarWeather pull request

- **Issue** — `9` (replace with a GitHub issue number or URL)
- **Pull request** — `<PR number or URL>` (required)

Act as an independent peer reviewer for [mattporritt/django-solarweather](https://github.com/mattporritt/django-solarweather). Values supplied in my message override the fields above. Accept bare numbers, references starting with # and full GitHub URLs. Resolve the issue and PR separately. If either is missing or ambiguous, ask for the missing information. Never infer a PR number from an issue number.

Report your review to me. Leave source files and branches unchanged. Do not post comments, submit a GitHub review, push, merge or close anything.

## Establish what to review

1. Read `AGENTS.md`, `docs/agent-handoff.md`, the relevant sections of `docs/work-plan.md` and tracker #3. Fetch the issue, comments, dependencies and acceptance criteria.
2. Fetch the PR description, commits, changed files, review threads and checks. Confirm the repository, issue relationship, base branch, base SHA and head SHA. Flag a mismatch before reviewing unrelated code.
3. Inspect the complete diff from the merge base to the PR head, including tests, migrations, configuration and documentation. Use the actual PR base for stacked work. Check surrounding code and callers. Distinguish pre-existing behaviour from regressions introduced by this PR.
4. Verify the reviewed revision independently of the currently checked-out branch. Use an isolated checkout of the exact head SHA for tests. Recheck the remote head before giving a verdict and review any intervening changes or clearly mark the report stale.

## Test the claims

Map every acceptance criterion to implementation evidence and a meaningful test or reproduction. Check that assertions would catch the failure. Look for missing cases, unrelated changes and undocumented behaviour. Apply the following checks where relevant.

- **Correctness** — Trace inputs through persistence, caches and presentation. Check empty, partial, invalid, duplicate, late and concurrent data, time zones, unit conversions and zero versus unknown values.
- **Data integrity** — Inspect PostgreSQL partition constraints, indexes, migration order, existing rows, transaction boundaries and rollback. Check for data loss and changes to historical totals.
- **Compatibility and performance** — Check existing integrations, independent weather and solar operation, live and dated views, bounded queries, network timeouts and resource use on a shared Docker host.
- **Security and operations** — Check input validation, sensitive logging, credentials, exposed ports, proxy isolation and failure recovery. For UI changes, check accessibility and error states.
- **Maintainability** — Check whether the implementation follows project conventions and whether another developer can reproduce the change from the documentation.

Inspect CI results for the reviewed SHA. Independently run targeted checks using `docs/development.md` and `.github/workflows/ci.yml` where feasible. Inspect unfamiliar scripts before execution. Use sanitised fixtures, disposable PostgreSQL and isolated Compose resources. Keep generated smoke files and reports under `/_smoke_test/` at the project root. Never use live credentials, devices, services or production data. Record any unavailable evidence.

## Return a review report

1. **Findings first.** Order by severity. For each finding give a stable ID, severity, relative file and line, triggering scenario, impact, evidence, a concrete correction and a regression test. Mark merge blockers, important improvements and optional suggestions separately. Avoid speculative defects and unrelated style preferences. If no actionable defects are found, say so explicitly.
2. **Acceptance criteria.** Provide a compact table with one row per criterion, status (met, partial, unmet or unverified) and supporting code or test references.
3. **Verification.** Include issue and PR links, base and reviewed head SHAs, CI links, commands run, outcomes and gaps. Separate local, simulated and physical evidence.
4. **Recommendation.** Choose ready to merge, changes requested or verification needed. Explain what must happen before merge and what can wait. This is an advisory verdict only.

## Example for issue #9

When reviewing [#9](https://github.com/mattporritt/django-solarweather/issues/9), verify that legacy and fake adapters share validation and persistence. Try replaying a sample, submitting an older sample after a newer one and omitting a channel that can legitimately be zero. Check that invalid payloads leave no writes, historical duplicates have an explicit migration policy and dashboards perform no device I/O. Use the issue's full acceptance criteria for the final assessment.
