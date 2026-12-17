import sys
from types import SimpleNamespace

import pytest

from pytest_plugins.requirements.req_updater import ReqUpdater, UsageError


@pytest.fixture(scope='session')
def session_target_sat():
    """Keep unit tests independent of an external Satellite instance."""
    pass


def test_uv_package_manager_uses_executable_from_path(monkeypatch):
    uv_path = '/opt/uv/bin/uv'
    commands = []

    def run(command, **_kwargs):
        commands.append(command)
        return SimpleNamespace(returncode=int(command[0] != uv_path))

    monkeypatch.setattr('pytest_plugins.requirements.req_updater.shutil.which', lambda name: uv_path)
    monkeypatch.setattr('pytest_plugins.requirements.req_updater.subprocess.run', run)

    assert ReqUpdater().packagae_manager == f'{uv_path} pip'
    assert commands == [[sys.executable, '-m', 'pip', '--version'], [uv_path, '--version']]


def test_package_manager_errors_when_pip_and_uv_are_unavailable(monkeypatch):
    monkeypatch.setattr(
        'pytest_plugins.requirements.req_updater.subprocess.run',
        lambda *_args, **_kwargs: SimpleNamespace(returncode=1),
    )
    monkeypatch.setattr('pytest_plugins.requirements.req_updater.shutil.which', lambda _name: None)

    with pytest.raises(UsageError, match='package manager is not identifiable'):
        _ = ReqUpdater().packagae_manager
