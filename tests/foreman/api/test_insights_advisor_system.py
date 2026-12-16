"""Test for Insights system endpoint.

:Requirement: RHCloud

:CaseAutomation: Automated

:CaseComponent: Insights-Advisor

:team: Proton

:CaseImportance: High

"""

import pytest
from wait_for import wait_for

from robottelo.config import settings
from robottelo.constants import OPENSSH_RECOMMENDATION_RULE_ID
from tests.foreman.ui.test_rhcloud_insights import (
    create_insights_vulnerability as create_insights_recommendation,
)


@pytest.mark.no_containers
@pytest.mark.rhel_ver_match(f'^{settings.content_host.default_rhel_version}$')
@pytest.mark.parametrize(
    'module_target_sat_insights',
    [False],
    ids=['local'],
    indirect=True,
)
def test_insights_systems(rhcloud_manifest_org, module_target_sat_insights, rhel_insights_vm):
    """Check that a registered host with insights appears in the systems endpoint.

    :id: 8afdc95b-4891-4d0b-b71a-66146ddc31cf

    :steps:
        1. Register a content host to Satellite with setup_insights enabled
        2. Poll InsightsSystem listing until the host appears

    :expectedresults: The registered host appears in the Insights systems endpoint.
    """
    sat, org = module_target_sat_insights, rhcloud_manifest_org
    insights_uuid = rhel_insights_vm.get_insights_id()

    def _check_systems():
        results = sat.api.InsightsSystem(organization=org).search_json()
        return results['meta']['count'] > 0 and results['data'][0]['system_uuid'] == insights_uuid

    wait_for(_check_systems, timeout=120, delay=10, handle_exception=True)


@pytest.mark.no_containers
@pytest.mark.rhel_ver_match(f'^{settings.content_host.default_rhel_version}$')
@pytest.mark.parametrize(
    'module_target_sat_insights',
    [False],
    ids=['local'],
    indirect=True,
)
def test_insights_system_existing_with_rule(
    rhcloud_manifest_org, module_target_sat_insights, rhel_insights_vm
):
    """Check that reports appear for a host with a known vulnerability.

    :id: baa4c870-a832-4778-897a-5f10f7ae32f5

    :steps:
        1. Register a content host with insights
        2. Create an SSH config vulnerability on the host
        3. Run insights-client to upload data
        4. Poll InsightsSystem.reports() until non-empty

    :expectedresults: The reports endpoint returns a non-empty list for the host.
    """
    create_insights_recommendation(rhel_insights_vm)
    insights_uuid = rhel_insights_vm.get_insights_id()

    sat, org = module_target_sat_insights, rhcloud_manifest_org
    system = sat.api.InsightsSystem(organization=org, id=insights_uuid)

    def _check_reports():
        reports = system.reports()
        return reports and OPENSSH_RECOMMENDATION_RULE_ID in str(reports)

    wait_for(_check_reports, timeout=120, delay=10, handle_exception=True)
