"""Test for Insights rule endpoint.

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
def test_insights_rule_reporting_rule(
    rhcloud_manifest_org, module_target_sat_insights, rhel_insights_vm
):
    """Check that a host reporting a known vulnerability appears in rule endpoints.

    :id: 0d0f5439-c375-4799-ae72-202f8fa6267d

    :steps:
        1. Register a content host with insights
        2. Create an SSH config vulnerability on the host
        3. Run insights-client to upload data
        4. Verify the host has reports via system/{uuid}/reports
        5. Verify the rule systems_detail shows the affected host
        6. Verify the rule systems endpoint contains the host UUID

    :expectedresults: The host appears in reports, systems_detail, and systems endpoints.
    """
    create_insights_recommendation(rhel_insights_vm)
    insights_uuid = rhel_insights_vm.get_insights_id()

    sat, org = module_target_sat_insights, rhcloud_manifest_org
    system = sat.api.InsightsSystem(organization=org, id=insights_uuid)
    rule = sat.api.InsightsRule(organization=org, id=OPENSSH_RECOMMENDATION_RULE_ID)

    def _check_reports():
        reports = system.reports()
        return len(reports) > 0

    wait_for(_check_reports, timeout=120, delay=10, handle_exception=True)

    detail = rule.systems_detail()
    assert detail['meta']['count'] == 1
    assert detail['data'][0]['system_uuid'] == insights_uuid

    assert insights_uuid in rule.systems()['host_ids']


@pytest.mark.no_containers
@pytest.mark.rhel_ver_match(f'^{settings.content_host.default_rhel_version}$')
@pytest.mark.parametrize(
    'module_target_sat_insights',
    [False],
    ids=['local'],
    indirect=True,
)
def test_insights_ack_hosts(rhcloud_manifest_org, module_target_sat_insights, rhel_insights_vm):
    """Check that hosts can be acked for a specific rule via the ack_hosts endpoint.

    :id: 7ce03f45-d8a0-40c5-98f9-4077b3451698

    :steps:
        1. Register a content host with insights
        2. Create an SSH config vulnerability on the host
        3. Run insights-client to upload data
        4. Ack the rule for the host via InsightsRule.ack_hosts()
        5. Verify the hostack appears in InsightsHostAck listing

    :expectedresults: The ack_hosts POST returns count > 0 and empty host_ids.
    """
    create_insights_recommendation(rhel_insights_vm)
    insights_uuid = rhel_insights_vm.get_insights_id()

    sat, org = module_target_sat_insights, rhcloud_manifest_org
    justification = 'first justification'

    rule = sat.api.InsightsRule(organization=org, id=OPENSSH_RECOMMENDATION_RULE_ID)
    result = rule.ack_hosts(systems=[insights_uuid], justification=justification)

    assert result['count'] > 0
    assert result['host_ids'] == []

    results = sat.api.InsightsHostAck(organization=org).search_json()

    assert results['meta']['count'] == 1
    assert results['data'][0]['rule'] == OPENSSH_RECOMMENDATION_RULE_ID
    assert results['data'][0]['system_uuid'] == insights_uuid
    assert results['data'][0]['justification'] == justification


@pytest.mark.no_containers
@pytest.mark.rhel_ver_match(f'^{settings.content_host.default_rhel_version}$')
@pytest.mark.parametrize(
    'module_target_sat_insights',
    [False],
    ids=['local'],
    indirect=True,
)
def test_insights_rule_ack_hides_all_hosts(
    rhcloud_manifest_org, module_target_sat_insights, rhel_insights_vms
):
    """Check that a rule-level ack hides all hosts from the rule systems endpoint.

    :id: 2dc0626b-0c3a-412b-8c01-be7694965d81

    :steps:
        1. Register two content hosts with insights
        2. Create the SSH config vulnerability on both hosts and run insights-client
        3. Wait for both hosts to appear in rule/{RULE_ID}/systems
        4. Send POST to /insights_cloud/api/insights/v1/ack/ to ack the rule
        5. Verify rule/{RULE_ID}/systems returns no host_ids
        6. Send DELETE to /insights_cloud/api/insights/v1/ack/{RULE_ID}/ to remove the ack
        7. Verify both hosts reappear in rule/{RULE_ID}/systems

    :expectedresults: A rule-level ack hides all hosts, not just one. After removing
        the ack, all hosts reappear.
    """
    insights_uuids = []
    for host in rhel_insights_vms:
        create_insights_recommendation(host)
        insights_uuids.append(host.get_insights_id())

    sat, org = module_target_sat_insights, rhcloud_manifest_org
    rule = sat.api.InsightsRule(organization=org, id=OPENSSH_RECOMMENDATION_RULE_ID)

    wait_for(
        lambda: all(uid in rule.systems()['host_ids'] for uid in insights_uuids),
        timeout=120,
        delay=10,
        handle_exception=True,
    )

    ack = sat.api.InsightsAck(
        organization=org,
        rule_id=OPENSSH_RECOMMENDATION_RULE_ID,
        justification='rule ack hides all hosts',
    )
    response = ack.create_raw()
    assert response.status_code == 200

    host_ids = rule.systems()['host_ids']
    assert insights_uuids[0] not in host_ids
    assert insights_uuids[1] not in host_ids

    ack.delete()

    host_ids = rule.systems()['host_ids']
    assert insights_uuids[0] in host_ids
    assert insights_uuids[1] in host_ids
