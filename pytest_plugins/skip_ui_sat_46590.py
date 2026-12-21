"""Temporary workaround: skip UI tests while SAT-46590 is open. PF5 to PF6 migration work.

Once SAT-46590 is fixed, remove this plugin and its entry in ``conftest.py``.
"""

import pytest

from robottelo.logging import collection_logger as logger
from robottelo.utils.issue_handlers import is_open
from robottelo.utils.issue_handlers.jira import try_from_cache

# Once SAT-46590 is fixed, remove this plugin.
UI_ISSUE = 'SAT-46590'
SKIP_REASON = f'Temporarily skipped because of {UI_ISSUE}, PF5 to PF6 migration work.'
UI_TEST_PREFIXES = (
    'tests/foreman/ui/',
    'tests/foreman/virtwho/ui/',
)


def _is_ui_test(nodeid):
    return nodeid.startswith(UI_TEST_PREFIXES)


def _ui_issue_is_open():
    """Return True only when Jira reports SAT-46590 as open."""
    issue = try_from_cache(UI_ISSUE)
    if issue.get('error'):
        logger.warning(f'Unable to check {UI_ISSUE} ({issue["error"]}); collecting UI tests')
        return False
    return is_open(UI_ISSUE)


@pytest.hookimpl(trylast=True)
def pytest_collection_modifyitems(items):
    """Skip collected UI tests when SAT-46590 is open."""
    ui_items = [item for item in items if _is_ui_test(item.nodeid)]
    if not ui_items or not _ui_issue_is_open():
        return

    skip_ui = pytest.mark.skip(reason=SKIP_REASON)
    for item in ui_items:
        item.add_marker(skip_ui)
    logger.info(f'{UI_ISSUE} is open; skipping {len(ui_items)} UI tests')
