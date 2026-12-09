"""Test module for verifying Documentation links

:Requirement: Branding

:CaseAutomation: Automated

:CaseComponent: Branding

:Team: Dragonfly

:CaseImportance: High

"""

import pytest

from robottelo.config import settings

pages = [
    'about',
    'ldapauthentication',
    'cloudinventory',
    'ansibleroles',
    'operatingsystem',
    'host',
    'configreport',
    'jobinvocation',
    'audit',
    'factvalue',
]

exceptions = {
    'about': [
        'https://access.redhat.com/',
        'https://www.redhat.com/en/blog/channel/red-hat-satellite',
    ],
    'cloudinventory': ['https://www.redhat.com/en/topics/management/data-application-security'],
}


@pytest.fixture(scope='module')
def session(module_target_sat):
    """Helper function to create a session for testing documentation links."""
    with module_target_sat.ui_session() as session:
        yield session


@pytest.fixture(scope='module')
def custom_docs_url_setting(request, module_target_sat):
    """Optionally set a custom satellite_documentation_url Satellite setting.

    When parametrized with ``True``, reads the custom URL from
    ``robottelo.custom_docs_url`` in robottelo.yaml, applies it to
    the Satellite setting, and reverts the setting to its original value after
    all tests in the module finish.

    When parametrized with ``False`` the setting is left unchanged (default).
    """
    if not request.param:
        yield None
        return
    if not settings.robottelo.custom_docs_url:
        pytest.skip('robottelo.custom_docs_url is not set in robottelo.yaml')
    setting_obj = module_target_sat.api.Setting().search(
        query={'search': 'name=satellite_documentation_url'}
    )[0]
    original_value = setting_obj.value or ''
    setting_obj.value = settings.robottelo.custom_docs_url
    setting_obj.update({'value'})
    yield settings.robottelo.custom_docs_url
    setting_obj.value = original_value
    setting_obj.update({'value'})


@pytest.mark.e2e
def test_positive_upgrade_links(target_sat):
    """Verify that Satellite Upgrade links are present and working.

    :id: 1535c21d-2b75-450d-af63-55d268f8479e

    :Steps:

        1. Gather documentation links present on Administer -> Satellite Upgrade page
        2. Verify the links are working (returns 200).

    :expectedresults: All the Upgrade links present on Satellite are working

    :Verifies: SAT-20700, SAT-35235
    """
    with target_sat.ui_session() as session:
        links = session.upgrade.documentation_links()
        assert (
            'https://access.redhat.com/login?redirectTo=https%3A%2F%2Faccess.redhat.com%2Flabs%2Fsatelliteupgradehelper%2F'
            in links
        )
        assert (
            'https://access.redhat.com/products/red-hat-satellite#get-support' in links
            or 'https://access.redhat.com/products/red-hat-satellite/#get-support' in links
        )
