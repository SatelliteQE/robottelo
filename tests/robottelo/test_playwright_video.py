from types import SimpleNamespace

import airgun
from box import Box
import pytest

import robottelo.config as robottelo_config


@pytest.fixture(scope='session')
def session_target_sat():
    """Keep unit tests independent of an external Satellite instance."""
    pass


def _settings(ui):
    return SimpleNamespace(
        robottelo=SimpleNamespace(tmp_dir='/tmp/robottelo-test'),
        server=Box(
            hostname='satellite.example.test',
            admin_username='admin',
            admin_password='not-a-real-password',
        ),
        ui=SimpleNamespace(**ui),
    )


def test_configure_airgun_passes_playwright_video_settings(monkeypatch, tmp_path):
    configured = {}
    monkeypatch.setattr(robottelo_config, 'settings', _settings({
        'webdriver': 'chromium',
        'screenshots_path': str(tmp_path / 'screenshots'),
        'headless': True,
        'slow_mo': 0,
        'record_video': True,
        'videos_path': str(tmp_path / 'videos'),
    }))
    monkeypatch.setattr(airgun.settings, 'configure', configured.update)

    robottelo_config.configure_airgun()

    playwright_settings = configured['playwright']
    assert playwright_settings['record_video'] is True
    assert playwright_settings['videos_path'] == str(tmp_path / 'videos')


def test_configure_airgun_defaults_video_settings(monkeypatch, tmp_path):
    configured = {}
    monkeypatch.setattr(robottelo_config, 'settings', _settings({
        'webdriver': 'chromium',
        'screenshots_path': str(tmp_path / 'screenshots'),
        'headless': True,
        'slow_mo': 0,
    }))
    monkeypatch.setattr(airgun.settings, 'configure', configured.update)

    robottelo_config.configure_airgun()

    playwright_settings = configured['playwright']
    assert playwright_settings['record_video'] is False
    assert playwright_settings['videos_path'] == 'videos/'


def test_legacy_video_cleanup_plugin_is_not_registered(pytestconfig):
    assert pytestconfig.pluginmanager.get_plugin('pytest_plugins.video_cleanup') is None
