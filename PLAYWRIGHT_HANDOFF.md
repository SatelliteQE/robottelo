# Playwright migration handoff

## Status

This is **work in progress**, not a merge-ready migration. Ankit and others are taking over the remaining work. The purpose of these branches is to preserve the current work and make it available for continued development, not to assert that the UI suite is safe or complete.

The planned handoff branches are:

- [Airgun: `playwright-migration-handoff`](https://github.com/zjhuntin/airgun/tree/playwright-migration-handoff)
- [Robottelo: `playwright-migration-handoff`](https://github.com/zjhuntin/robottelo/tree/playwright-migration-handoff)

Use the branches after they are pushed. The local migration histories were rebased and differ from the previously published migration branches. Before the latest rebase, the local Airgun tip was `f003efa2290f2cd18661b1703f2db920fd2a9c71` and the local Robottelo tip was `8571705708316d3d885e95e8c133aa8ad6b2ab69`. The isolated handoff branches were rebased onto Airgun upstream `6e217e4af5d37ed02f9d843afc39dc01476c5a2c` and Robottelo upstream `7c5dc465652203f7905f52586e5d97523aa205ef`. The resulting rebased tips before final WIP commits are Airgun `e778a9fbedb1106c82791339699104692119b1c6` and Robottelo `4b99ae7c8af4c77d420cd13dcf8b2033fd05b79b`. Do not overwrite the existing published branches without agreement.

## Safety warnings

**Do not use the current migration for consequential UI actions against a shared Satellite.**

- Widgetastic table rows are position-based. If a table reorders between lookup and click, a host or OS action can target a different row, even after an exact-name lookup. This has been reproduced locally.
- The generic navigation readiness check can return an edit view for the wrong entity. Domain, user, and activation-key checks were tightened, but other destinations, including OS editing, still need an identity audit.
- Native dialog handling is deliberately incomplete. Unarmed native dialogs are dismissed, so existing `handle_alert()` and `click(handle_alert=True)` callers may fail. The new pre-trigger API requires an exact expected message before accepting a native confirmation or prompt; the modified host/OS delete methods do not yet supply verified Satellite messages. Matching text alone does not prove which action opened a dialog. Delayed dialogs may also escape timely error reporting.
- PatternFly DOM confirmations and native dialogs are different paths. Test both before relying on delete or cancellation behavior.

## What changed in the stabilization pass

The Airgun handoff includes changes to:

- Remove direct runtime Selenium imports and the subscription Selenium refresh call, including two Selenium exception imports reintroduced by upstream during the latest rebase.
- Stop logging the session cookie and improve cleanup after partial browser startup and remote video errors.
- Add targeted identity checks for domain, user, and activation-key edit navigation.
- Introduce pre-trigger native-dialog handling and forward cancellation in selected host and OS delete paths. The warnings above still apply.
- Improve subscription-header access and edit-field validation polling for Playwright.
- Add eight focused regression-test files. Several row-selection tests use mocks and do **not** fix or cover the reproduced reorder hazard.

The untracked `Jenkinsfile.playwright` and `.containerignore` candidates were deliberately excluded from the handoff. The existing migration status documents contain historical, inconsistent results; do not use them as current validation evidence.

Robottelo's `requirements.txt` points to upstream Airgun `master`, and `Dockerfile.playwright` points to the older `playwright-migration` fork branch—not the handoff branch. Neither automatically installs the Airgun handoff revision. For paired testing, explicitly install the intended Airgun checkout or revision and verify the imported module path. Update and pin these references when preparing reproducible CI.

## Validation recorded

After the latest rebase, the focused Airgun suite passed **51 tests** in a Selenium-free environment with Python 3.12.7, Playwright 1.65.3, widgetastic.core 2.1.1, widgetastic.patternfly5 26.7.21.0, and wait-for 2.0. This included synthetic local Chromium dialog tests. Ruff passed on the changed and new Airgun Python files, and `git diff --check` passed before handoff.

After the rebase, four focused Robottelo unit tests for Airgun video configuration and the requirements updater also passed using synthetic settings, disabled project conftests/plugins, and an isolated network namespace. That environment contained Selenium. A separate static check confirmed that root `conftest.py` does not list the legacy video cleanup plugin; runtime plugin registration was not tested.

No live Satellite, full-suite, container, or Jenkins validation was performed for this stabilization pass. These focused results do not establish merge readiness. Do not assume previously used VMs, credentials, or browser caches are available.

### Selenium-free coverage and gaps

The 51 passing tests cover all 10 Python test files currently present in the rebased Airgun's `tests/` directory. This is the entire current Airgun test inventory, not the full Satellite UI test suite. Some tests use mocks, and the existing generic navigation test accepts a mismatched entity name; a pass does not establish safe navigation.

The following have **not** been run without Selenium:

- The Robottelo test suite, including UI tests for activation keys, users, operating systems, hosts, organizations, provisioning templates, and job templates. No live Satellite UI tests were run during this stabilization pass.
- The two previously exercised Robottelo offline test files, `tests/robottelo/test_playwright_video.py` and `tests/robottelo/test_req_updater.py`, in a Selenium-free environment. Four selected unit tests passed after the rebase using a synthetic configuration and an existing environment containing Selenium; project conftests and plugins were disabled. The full plugin-registration test was not run in that isolated setup, and no private settings were copied.
- Robottelo collection and execution with Selenium absent. At least one tracked UI test, `tests/foreman/ui/test_rhcloud_insights_vulnerability.py`, still directly imports a Selenium exception; its collection will require migration or another explicit compatibility decision.
- Full-stack container and Jenkins runs, representative popup/download/video and browser lifecycle scenarios, and tests across the declared dependency and browser version ranges. The focused local dialog tests use a synthetic Chromium page, not Satellite.

### Reproduce the focused Airgun tests

A new virtual environment was created with these dependencies using an existing offline package cache. The focused suite passed there before and after the rebase using an existing Chromium cache. Browser download and installation on a clean machine were not verified. This recipe needs `uv`, Python 3.12, package access, and a supported Chromium runtime with the required system libraries. Playwright's browser installation may require additional system setup.

From an Airgun checkout of the handoff branch:

```bash
uv venv --python 3.12 .venv-handoff
uv pip install --python .venv-handoff/bin/python -e . \
  'playwright==1.65.3' 'widgetastic.core==2.1.1' \
  'widgetastic.patternfly5==26.7.21.0' 'wait-for==2.0' \
  'pytest==9.2.0' 'pytest-mock==3.17.0' 'ruff==0.15.21'
uv run --no-project --python .venv-handoff/bin/python python -m playwright install chromium
```

Confirm Selenium is absent, then run the focused selection:

```bash
uv run --no-project --python .venv-handoff/bin/python python -c \
  "import importlib.util; assert importlib.util.find_spec('selenium') is None"
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=. \
  uv run --no-project --python .venv-handoff/bin/python python -m pytest \
  -q -p no:cacheprovider \
  tests/test_navigation.py tests/test_widgets.py \
  tests/test_session_safety.py tests/test_selenium_free.py \
  tests/test_subscription_playwright.py tests/test_entity_navigation_safety.py \
  tests/test_validation_safety.py tests/test_job_invocation_safety.py \
  tests/test_native_dialog_safety.py tests/test_delete_alert_safety.py
```

Check the output for skipped browser tests as well as failures. These tests do not require Satellite. If `PLAYWRIGHT_BROWSERS_PATH` is set, install and run against the same browser path.

To repeat the stabilization-file lint and check uncommitted whitespace:

```bash
.venv-handoff/bin/ruff check \
  airgun/browser.py airgun/session.py airgun/widgets.py \
  airgun/entities/activationkey.py airgun/entities/domain.py \
  airgun/entities/host.py airgun/entities/host_new.py airgun/entities/os.py \
  airgun/entities/subscription.py airgun/entities/user.py \
  airgun/views/all_hosts.py airgun/views/host.py \
  airgun/views/job_invocation.py airgun/views/subscription.py airgun/views/task.py \
  tests/test_delete_alert_safety.py tests/test_entity_navigation_safety.py \
  tests/test_job_invocation_safety.py tests/test_native_dialog_safety.py \
  tests/test_selenium_free.py tests/test_session_safety.py \
  tests/test_subscription_playwright.py tests/test_validation_safety.py
git diff --check
```

`git diff --check` checks the current working tree, not committed history. For the handoff commit, compare against its parent or inspect it with `git show --check`.

## Suggested next steps

1. Replace positional row actions with identity-bound locators and add tests that reorder results between lookup and click.
2. Complete native-dialog handling and migrate callers. Verify action/dialog association, cancellation, prompts, asynchronous errors, and real Satellite messages; do not rely on message text alone.
3. Audit entity-specific navigation and ensure edit/update operations cannot reuse the wrong entity. Address OS editing and other destinations beyond the targeted checks.
4. Expand browser lifecycle, popup, download, video, widget, and real UI coverage. Investigate the ACE editor/form synchronization risk and the earlier organization-navigation failure.
5. Review the rebase conflict resolutions and reconcile any further upstream changes while preserving the original migration history. Define and test a reproducible Python, Playwright, browser, and Widgetastic stack.
6. Repair and validate Robottelo integration, including the `uv` requirements-updater fallback and configuration mapping. Create a reproducible container and CI job with pinned revisions, correct pytest failure propagation, and artifact retention.
7. With authorization, run representative Satellite smoke and destructive-flow tests, followed by the remaining UI test waves. Refresh migration documentation and prepare separate upstream PRs when the work and evidence are ready.

The related epic is [SAT-46590](https://redhat.atlassian.net/browse/SAT-46590); the assessment spike is [SAT-54524](https://redhat.atlassian.net/browse/SAT-54524). Jira status and assignments should be rechecked when work resumes.

## Main remaining hurdles

- **Safe and compatible interactions:** Fix positional row retargeting, complete entity-aware navigation, and migrate native-dialog handling and callers without accepting the wrong action. These are prerequisites for trustworthy destructive UI testing.
- **Broad UI verification:** Run the Robottelo Selenium-free suite and authorized Satellite tests, including the complex-view waves. Diagnose the ACE editor/form synchronization risk and earlier organization-navigation failure. The current unit tests do not establish live behavior or suite parity.
- **Integration and CI:** Resolve remaining Selenium assumptions and the requirements-updater issue, verify configuration and artifacts, and build a pinned, reproducible Airgun/Robottelo container and Jenkins pipeline that propagates failures.
- **Upstream and delivery:** Review the rebased histories and conflict resolutions, reconcile any further upstream changes, agree on supported dependency versions and ownership, update the migration documentation, and prepare and validate the separate upstream changes. The handoff branches are a starting point, not the final upstream PRs.
