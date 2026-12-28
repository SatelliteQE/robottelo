"""Temporary workaround: skip UI tests while widgetastic does not support PF6 components.

Once widgetastic is supported, remove this plugin and its entry in ``conftest.py``.
"""

from importlib.metadata import PackageNotFoundError, version

from packaging.version import Version
import pytest

from robottelo.logging import collection_logger as logger

SKIP_REASON = 'Temporarily skipped because widgetastic needs upgrade to support PF6.'
UI_TEST_PREFIXES = (
    'tests/foreman/ui/',
    'tests/foreman/virtwho/ui/',
)


def _is_ui_test(nodeid):
    return nodeid.startswith(UI_TEST_PREFIXES)


def _pf6_supported():
    try:
        return Version(version("widgetastic.patternfly5")) >= Version("26.0.0")
    except PackageNotFoundError:
        return False


@pytest.hookimpl(trylast=True)
def pytest_collection_modifyitems(items):
    return  # don't skip tests in the meantime
    """Skip collected UI tests while widgetastic is not upgraded."""
    ui_items = [item for item in items if _is_ui_test(item.nodeid)]
    if not ui_items or _pf6_supported():
        return

    skip_ui = pytest.mark.skip(reason=SKIP_REASON)
    for item in ui_items:
        item.add_marker(skip_ui)
    logger.info(f'Widgetastic is not upgraded; skipping {len(ui_items)} UI tests')
