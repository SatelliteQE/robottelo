"""Test for Insights stats overview endpoint.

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
def test_insights_stats_overview_one_system(
    rhcloud_manifest_org, module_target_sat_insights, rhel_insights_vm
):
    """Check that stats overview reflects one important recommendation after a host reports a vulnerability.

    :id: d2d8e5bc-2d9b-4ad9-9e06-9039d75d07cd

    :steps:
        1. Register a content host with insights
        2. Create an SSH config vulnerability on the host
        3. Run insights-client to upload data
        4. Send GET request to /insights_cloud/api/insights/v1/stats/overview

    :expectedresults: The response returns 200 with important equal to 1.
    """
    create_insights_recommendation(rhel_insights_vm)

    sat, org = module_target_sat_insights, rhcloud_manifest_org
    overview = sat.api.InsightsStatsOverview(organization=org)

    def _check_systems():
        result = overview.read()
        assert result.pathways == 0
        assert result.incidents == 0
        assert result.critical == 0
        return result.important == 1

    wait_for(_check_systems, timeout=120, delay=10, handle_exception=True)


@pytest.mark.no_containers
@pytest.mark.rhel_ver_match(f'^{settings.content_host.default_rhel_version}$')
@pytest.mark.parametrize(
    'module_target_sat_insights',
    [False],
    ids=['local'],
    indirect=True,
)
def test_insights_stats_overview_after_ack(
    rhcloud_manifest_org, module_target_sat_insights, rhel_insights_vm
):
    """Check that stats overview reflects zero important after acking the rule.

    :id: 5bd5c862-0d56-4198-8252-8fbe13deb380

    :steps:
        1. Register a content host with insights
        2. Create an SSH config vulnerability and run insights-client
        3. Poll stats/overview until important == 1
        4. Send POST to /insights_cloud/api/insights/v1/ack/ to ack the rule
        5. Send GET to /insights_cloud/api/insights/v1/stats/overview
        6. Send DELETE to /insights_cloud/api/insights/v1/ack/{RULE_ID}/ to remove the ack
        7. Send GET to /insights_cloud/api/insights/v1/stats/overview

    :expectedresults: After acking, important drops to 0. After removing the ack,
        important returns to 1.
    """
    create_insights_recommendation(rhel_insights_vm)

    sat, org = module_target_sat_insights, rhcloud_manifest_org
    overview = sat.api.InsightsStatsOverview(organization=org)

    def _check_important():
        return overview.read().important == 1

    wait_for(_check_important, timeout=120, delay=10, handle_exception=True)

    ack = sat.api.InsightsAck(
        organization=org,
        rule_id=OPENSSH_RECOMMENDATION_RULE_ID,
        justification='ack for overview test',
    )
    response = ack.create_raw()
    assert response.status_code == 200

    assert overview.read().important == 0

    ack.delete()

    assert overview.read().important == 1
