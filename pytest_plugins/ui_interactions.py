"""Opt-in collection of Selenium UI interactions.

Set ``ROBOTTELO_UI_INTERACTIONS=1`` to write one JSONL artifact per xdist worker
under ``settings.ui.screenshots_path``.
"""

from contextvars import ContextVar
from datetime import UTC, datetime
import json
import logging
import os
from pathlib import Path
import re
from threading import Lock

import pytest

from robottelo.config import settings

LOGGER = logging.getLogger(__name__)

_CURRENT_TEST = ContextVar('robottelo_ui_interaction_test', default=None)
_TOKENS = pytest.StashKey()


def _enabled():
    return os.environ.get('ROBOTTELO_UI_INTERACTIONS', '').strip().lower() in {
        '1',
        'true',
        'yes',
        'on',
    }


def pytest_configure(config):
    """Open a per-worker interaction artifact when collection is enabled."""
    if not _enabled():
        return

    if (
        config.pluginmanager.hasplugin('xdist')
        and not hasattr(config, 'workerinput')
        and getattr(config.option, 'numprocesses', 0) not in (None, 0, '0')
    ):
        # Only workers execute tests under xdist; avoid an empty controller artifact.
        return

    try:
        from airgun.interaction_recorder import set_interaction_recorder
    except ImportError as error:
        raise pytest.UsageError(
            'ROBOTTELO_UI_INTERACTIONS requires the Airgun interaction recorder branch'
        ) from error

    worker_id = os.environ.get('PYTEST_XDIST_WORKER', 'master')
    workerinput = getattr(config, 'workerinput', {})
    run_id = (
        workerinput.get('testrunuid')
        or os.environ.get('PYTEST_XDIST_TESTRUNUID')
        or datetime.now(UTC).strftime('%Y%m%dT%H%M%S%fZ')
    )
    run_id = re.sub(r'[^A-Za-z0-9_.-]', '_', run_id)
    output_dir = Path(settings.ui.screenshots_path).expanduser()
    output_dir.mkdir(parents=True, exist_ok=True)
    output_path = output_dir / f'ui-interactions-{run_id}-{worker_id}.jsonl'
    output = output_path.open('w', encoding='utf-8', buffering=1)
    lock = Lock()

    def record(event):
        entry = {
            **event,
            'test_nodeid': _CURRENT_TEST.get(),
            'worker_id': worker_id,
        }
        try:
            with lock:
                output.write(json.dumps(entry, sort_keys=True) + '\n')
                output.flush()
        except Exception:
            LOGGER.exception('Unable to write UI interaction artifact %s', output_path)

    config._robottelo_ui_interaction_recorder = set_interaction_recorder
    config._robottelo_ui_interaction_callback = record
    config._robottelo_ui_interaction_output = output
    LOGGER.info('Recording UI interactions to %s', output_path)


@pytest.hookimpl(tryfirst=True)
def pytest_runtest_setup(item):
    """Associate browser events during setup and the test with its pytest node ID."""
    recorder = getattr(item.config, '_robottelo_ui_interaction_recorder', None)
    if recorder is None:
        return

    from airgun.interaction_recorder import set_interaction_recorder

    test_token = _CURRENT_TEST.set(item.nodeid)
    recorder_token = set_interaction_recorder(item.config._robottelo_ui_interaction_callback)
    item.stash[_TOKENS] = (test_token, recorder_token)


@pytest.hookimpl(trylast=True)
def pytest_runtest_teardown(item):
    """Restore the previous recording context after UI session finalizers run."""
    tokens = item.stash.get(_TOKENS, None)
    if tokens is None:
        return

    from airgun.interaction_recorder import reset_interaction_recorder

    test_token, recorder_token = tokens
    reset_interaction_recorder(recorder_token)
    _CURRENT_TEST.reset(test_token)


def pytest_sessionfinish(session, exitstatus):
    """Close the worker JSONL file after all tests have finalized their sessions."""
    output = getattr(session.config, '_robottelo_ui_interaction_output', None)
    if output is not None:
        output.close()
