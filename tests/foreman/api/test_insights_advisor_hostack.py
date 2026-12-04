"""Test for Insights hostack endpoint.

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
def test_insights_create_hostack_not_existing_rule(
    rhcloud_manifest_org, module_target_sat_insights, rhel_insights_vm
):
    """Check that creating a hostack with a non-existing rule returns 400.

    :id: acdee8d1-90c0-499e-baab-705e14412bde

    :steps:
        1. Register a content host with insights
        2. Send POST to /insights_cloud/api/insights/v1/hostack/ with a fake rule

    :expectedresults: The response returns 400.
    """
    sat, org = module_target_sat_insights, rhcloud_manifest_org
    insights_uuid = rhel_insights_vm.get_insights_id()

    response = sat.api.InsightsHostAck(
        organization=org,
        rule='xxx',
        system_uuid=insights_uuid,
        justification='justification',
    ).create_raw()

    assert response.status_code == 400


@pytest.mark.no_containers
@pytest.mark.rhel_ver_match(f'^{settings.content_host.default_rhel_version}$')
@pytest.mark.parametrize(
    'module_target_sat_insights',
    [False],
    ids=['local'],
    indirect=True,
)
def test_insights_create_hostack(
    rhcloud_manifest_org, module_target_sat_insights, rhel_insights_vm
):
    """Check full CRUD lifecycle of a hostack: create, list, read, update, and delete.

    :id: 3ecfefa3-69e6-4d0b-a3fe-ba3a707b2c51

    :steps:
        1. Register a content host with insights
        2. Create an SSH config vulnerability and run insights-client
        3. Wait for the host to appear in rule/{RULE_ID}/systems
        4. Create a hostack via InsightsHostAck entity
        5. List hostacks and verify the new entry
        6. Verify the host is no longer in rule systems (acked)
        7. Verify rule shows hosts_acked_count > 0
        8. Read the hostack and verify fields
        9. Update the justification
        10. Read and verify updated justification
        11. Delete the hostack
        12. Verify rule shows hosts_acked_count == 0
        13. Verify the host reappears in rule systems

    :expectedresults: The hostack is created, listed, read, updated, and deleted successfully.
        The acked host is removed from the rule systems list, hosts_acked_count reflects
        the hostack lifecycle, and the host reappears after deletion.
    """
    create_insights_recommendation(rhel_insights_vm)
    insights_uuid = rhel_insights_vm.get_insights_id()

    sat, org = module_target_sat_insights, rhcloud_manifest_org
    rule = sat.api.InsightsRule(organization=org, id=OPENSSH_RECOMMENDATION_RULE_ID)

    wait_for(
        lambda: insights_uuid in rule.systems()['host_ids'],
        timeout=120,
        delay=10,
        handle_exception=True,
    )

    justification = 'first justification'

    hostack = sat.api.InsightsHostAck(
        organization=org,
        rule=OPENSSH_RECOMMENDATION_RULE_ID,
        system_uuid=insights_uuid,
        justification=justification,
    ).create()

    assert hostack.rule == OPENSSH_RECOMMENDATION_RULE_ID
    assert hostack.system_uuid == insights_uuid
    assert hostack.justification == justification

    results = sat.api.InsightsHostAck(organization=org).search_json()
    assert results['meta']['count'] == 1
    assert results['data'][0]['id'] == hostack.id
    assert results['data'][0]['rule'] == OPENSSH_RECOMMENDATION_RULE_ID
    assert results['data'][0]['justification'] == justification

    assert insights_uuid not in rule.systems()['host_ids']
    assert rule.read().hosts_acked_count > 0

    hostack_read = hostack.read()
    assert hostack_read.id == hostack.id
    assert hostack_read.rule == OPENSSH_RECOMMENDATION_RULE_ID
    assert hostack_read.justification == justification

    new_justification = 'new justification'
    hostack.justification = new_justification
    hostack.update(['justification'])

    assert hostack.read().justification == new_justification

    hostack.delete()

    assert rule.read().hosts_acked_count == 0
    assert insights_uuid in rule.systems()['host_ids']


@pytest.mark.no_containers
@pytest.mark.rhel_ver_match(f'^{settings.content_host.default_rhel_version}$')
@pytest.mark.parametrize(
    'module_target_sat_insights',
    [False],
    ids=['local'],
    indirect=True,
)
def test_insights_hostack_multi_host(
    rhcloud_manifest_org, module_target_sat_insights, rhel_insights_vms
):
    """Check that acking one host does not affect another host reporting the same rule.

    :id: dca5020d-e757-4fce-91e4-4a60df909bbe

    :steps:
        1. Register two content hosts with insights
        2. Create the SSH config vulnerability on both hosts and run insights-client
        3. Wait for both hosts to appear in rule/{RULE_ID}/systems
        4. Create a hostack for host A only
        5. Verify host A is removed from rule/{RULE_ID}/systems
        6. Verify host B remains in rule/{RULE_ID}/systems
        7. Verify hosts_acked_count == 1
        8. Delete the hostack

    :expectedresults: Only the acked host is removed from the rule systems list.
        The other host remains unaffected.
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

    hostack = sat.api.InsightsHostAck(
        organization=org,
        rule=OPENSSH_RECOMMENDATION_RULE_ID,
        system_uuid=insights_uuids[0],
        justification='multi-host test',
    ).create()

    host_ids = rule.systems()['host_ids']
    assert insights_uuids[0] not in host_ids
    assert insights_uuids[1] in host_ids
    assert rule.read().hosts_acked_count == 1

    hostack.delete()

    assert rule.read().hosts_acked_count == 0
    host_ids = rule.systems()['host_ids']
    assert insights_uuids[0] in host_ids
    assert insights_uuids[1] in host_ids
