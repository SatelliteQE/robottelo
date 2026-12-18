"""Tests for RH Cloud - IOP

:Requirement: RHCloud

:CaseAutomation: Automated

:CaseComponent: Insights-Advisor

:Team: Proton

:CaseImportance: High

"""

from datetime import UTC, datetime, timedelta

import pytest
from selenium.common.exceptions import NoSuchElementException
from wait_for import wait_for

from pytest_fixtures.component.rh_cloud import sync_rhel_content, trigger_cve_sync
from robottelo.config import settings
from robottelo.constants import DEFAULT_LOC, OPENSSH_RECOMMENDATION, VULNERABLE_PACKAGES
from robottelo.enums import NetworkType
from robottelo.utils.datafactory import gen_string
from robottelo.utils.io import get_report_data
from tests.foreman.api.test_rhcloud_inventory import common_assertion
from tests.foreman.ui.test_rhcloud_insights import (
    create_insights_vulnerability as create_insights_recommendation,
)


@pytest.fixture(scope='module')
def setup_content_for_iop(module_target_sat_insights, rhcloud_manifest_org, seed_mock_csaf_data):
    """Fixture to sync RHEL content repos and trigger the CVE data sync."""
    sync_rhel_content(
        module_target_sat_insights,
        rhcloud_manifest_org,
        (settings.content_host.default_rhel_version,),
    )
    trigger_cve_sync(module_target_sat_insights, best_effort=True)


def create_rbac_user(
    target_sat,
    organization,
    location,
    rhcloud_role_name=None,
    additional_permissions=None,
):
    """Helper function to create a user with specified RBAC roles and permissions.

    Args:
        target_sat: Target Satellite instance
        organization: Organization to assign to the user
        location: Location to assign to the user
        rhcloud_role_name (str, optional): Built-in ForemanRhCloud role name to search for
            (e.g., "ForemanRhCloud Read Only", "ForemanRhCloud"). If None, no built-in role is used.
        additional_permissions (dict, optional): Additional permissions to create in a new role.
            Format: {'Resource': ['permission1', 'permission2'], ...}

    Returns:
        tuple: (user, user_password)
    """
    user_password = gen_string('alpha')
    roles = []

    # Add built-in ForemanRhCloud role if specified
    if rhcloud_role_name:
        rhcloud_role = target_sat.api.Role().search(
            query={'search': f'name="{rhcloud_role_name}"'}
        )[0]
        roles.append(rhcloud_role)

    # Create additional role with specified permissions if provided
    if additional_permissions:
        additional_role = target_sat.api.Role(organization=[organization]).create()
        target_sat.api_factory.create_role_permissions(additional_role, additional_permissions)
        roles.append(additional_role)

    # Create user with specified roles
    user = target_sat.api.User(
        role=roles,
        admin=False,
        password=user_password,
        organization=[organization],
        location=[location],
    ).create()

    # Set default organization and location after creation to avoid validation order issues
    user.default_organization = organization
    user.default_location = location
    user.update(['default_organization', 'default_location'])

    return user, user_password


def create_pathways_recommendation(host):
    """Create conditions that cause advisor recommendations to be grouped into a pathway.

    Enabling 'PermitEmptyPasswords' in sshd_config and restarting sshd triggers advisor
    recommendations that roll up into an IoP pathway once the data is uploaded to Insights.
    """
    # Back up sshd_config and enable PermitEmptyPasswords to trigger the advisor rule.
    host.run('cp /etc/ssh/sshd_config /etc/ssh/sshd_config.qebak')
    host.run("sed -i 's/^#*PermitEmptyPasswords.*/PermitEmptyPasswords yes/' /etc/ssh/sshd_config")
    host.run(
        "grep -q '^PermitEmptyPasswords' /etc/ssh/sshd_config "
        "|| echo 'PermitEmptyPasswords yes' >> /etc/ssh/sshd_config"
    )
    result = host.run('systemctl restart sshd')
    assert result.status == 0

    # Upload insights data to Satellite
    result = host.run('insights-client')
    assert result.status == 0


@pytest.mark.e2e
@pytest.mark.network_sensitive
@pytest.mark.pit_server
@pytest.mark.pit_client
@pytest.mark.no_containers
@pytest.mark.rhel_ver_match(r'^(?!7).*')
@pytest.mark.parametrize('module_target_sat_insights', [False], ids=['local'], indirect=True)
def test_iop_recommendations_e2e(
    rhel_insights_vm,
    rhcloud_manifest_org,
    module_target_sat_insights,
):
    """Set up Satellite with iop enabled, create conditions to cause advisor recommendation,
    and apply remediation.

    :id: 84bb1530-acdc-418c-8577-57fcfec138c6

    :steps:
        1. Set up Satellite with iop enabled.
        2. In Satellite UI, go to Red Hat Lightspeed > Recommendations.
        3. Run remediation for "OpenSSH config permissions" recommendation against host.
        4. Verify that the remediation job completed successfully.
        5. Search for previously remediated issue.
        6. Unregister host from insights

    :expectedresults:
        1. Red Hat Lightspeed recommendation related to "OpenSSH config permissions" issue is listed
            for misconfigured machine.
        2. Remediation job finished successfully.
        3. Red Hat Lightspeed recommendation related to "OpenSSH config permissions" issue is not listed.
        4. Host was successfully unregistered from insights

    :CaseImportance: Critical

    :Verifies: SAT-32566

    :parametrized: yes

    :CaseAutomation: Automated
    """
    org_name = rhcloud_manifest_org.name

    # Prepare misconfigured machine and upload data to Insights
    create_insights_recommendation(rhel_insights_vm)

    with module_target_sat_insights.ui_session() as session:
        session.organization.select(org_name=org_name)

        # Verify that we can see the rule hit via insights-client
        result = rhel_insights_vm.execute('insights-client --diagnosis')
        assert result.status == 0
        assert 'OPENSSH_HARDENING_CONFIG_PERMS' in result.stdout

        # Search for the recommendation.
        result = session.recommendationstab.search(OPENSSH_RECOMMENDATION)
        assert result[0]['Name'] == OPENSSH_RECOMMENDATION

        # Remediate the Affected System.
        result = session.recommendationstab.remediate_affected_system(
            OPENSSH_RECOMMENDATION, rhel_insights_vm.hostname
        )

        # Verify that the job Succeeded
        assert result['status']['Succeeded'] != 0
        assert result['overall_status']['is_success']

        # Verify that the Satellite is not affected by SAT-35946
        result = module_target_sat_insights.execute(
            'grep "502 Bad Gateway" /var/log/foreman/production.log'
        )
        assert result.status != 0

        # Verify that the recommendation is not listed anymore.
        assert (
            'No recommendations None of your connected systems are affected by enabled recommendations'
            in session.recommendationstab.search(OPENSSH_RECOMMENDATION)[0]['Name']
        )

        # Verify that unregistering host succeeded
        result = rhel_insights_vm.execute('insights-client --unregister')
        assert 'Successfully unregistered from the Red Hat Insights Service' in result.stdout
        result = rhel_insights_vm.execute('insights-client --status')
        assert 'System is NOT registered locally' in result.stdout


@pytest.mark.no_containers
@pytest.mark.rhel_ver_match('10')
@pytest.mark.parametrize('module_target_sat_insights', [False], ids=['local'], indirect=True)
@pytest.mark.usefixtures('setting_update')
@pytest.mark.parametrize(
    'setting_update',
    ['subscription_connection_enabled=false'],
    indirect=True,
)
def test_iop_rhcloud_inventory_e2e(
    module_target_sat_insights,
    rhcloud_manifest_org,
    rhel_insights_vm,
    tmp_path,
):
    """Generate inventory report and verify its basic properties. Since this is an on-prem scenario,
    set subscription_connection_enabled to false.

    :id: 7041b3d2-c639-4ae1-97db-94a735bf8c49

    :parametrized: yes

    :customerscenario: true

    :expectedresults:

        1. Report can be generated.
        2. Report can be downloaded.
        3. Report has non-zero size.
        4. Report can be extracted.
        5. JSON files inside report can be parsed.
        6. metadata.json lists all and only slice JSON files in tar.
        7. Host counts in metadata matches host counts in slices.
        8. Assert hostname, IP address, and installed packages are present in the report.

    :CaseImportance: Critical

    :BZ: 1807829

    :Verifies: SAT-44052
    """
    org = rhcloud_manifest_org
    host = rhel_insights_vm
    satellite = module_target_sat_insights

    with satellite.ui_session() as session:
        session.organization.select(org_name=org.name)
        session.location.select(loc_name=DEFAULT_LOC)
        timestamp = (datetime.now(UTC) - timedelta(minutes=2)).strftime('%Y-%m-%d %H:%M')
        session.iopcloudinventory.generate_report_only(org.name)
        wait_for(
            lambda: (
                satellite.api.ForemanTask()
                .search(
                    query={
                        'search': f'label = ForemanInventoryUpload::Async::HostInventoryReportJob '
                        f'and started_at >= "{timestamp}"'
                    }
                )[0]
                .result
                == 'success'
            ),
            timeout=400,
            delay=15,
            silent_failure=True,
            handle_exception=True,
        )
        # Download through the API regardless of where Satellite stores the report.
        report_path = tmp_path / f'report_for_{org.id}.tar.xz'
        satellite.api.Organization(id=org.id).rh_cloud_download_report(destination=report_path)
        inventory_data = session.iopcloudinventory.read(org.name)
        assert inventory_data['task_status'] == 'Completed'

    # Verify that the generated archive is valid
    common_assertion(report_path)

    # Get report data for assertion
    host_json_data = get_report_data(report_path)['hosts'][0]

    # Verify that hostname in report matches hostname of host object
    assert host.hostname == host_json_data['fqdn']

    # Verify that ip_addresses are present report
    is_ipv6 = satellite.network_type == NetworkType.IPV6
    key = 'ipv6_addresses' if is_ipv6 else 'ipv4_addresses'
    ip_address = host_json_data['system_profile']['network_interfaces'][0][key]
    assert host.ip_addr in ip_address

    # Verify that packages are included in report
    assert 'installed_packages' in host_json_data['system_profile']
    assert len(host_json_data['system_profile']['installed_packages']) > 1


@pytest.mark.e2e
@pytest.mark.no_containers
@pytest.mark.rhel_ver_match(r'^(?!7).*')
@pytest.mark.parametrize('module_target_sat_insights', [False], ids=['local'], indirect=True)
def test_iop_recommendations_remediate_multiple_hosts(
    rhel_insights_vms,
    rhcloud_manifest_org,
    module_target_sat_insights,
):
    """Set up Satellite with iop enabled, register multiple hosts, create conditions that violate
    advisor rules on both hosts, and bulk apply remediation.

    :id: 5b29a791-b42a-4ab9-b632-cab919d06daa

    :steps:
        1. Set up Satellite with iop enabled and register multiple hosts.
        2. In Satellite UI, go to Red Hat Lightspeed > Recommendations.
        3. Run remediation for "OpenSSH config permissions" recommendation against multiple hosts.
        4. Verify that the remediation job completed successfully.
        5. Search for previously remediated issue.

    :expectedresults:
        1. Red Hat Lightspeed recommendation related to "OpenSSH config permissions" issue is listed
            for misconfigured machines.
        2. Remediation job finished successfully.
        3. Red Hat Lightspeed recommendation related to "OpenSSH config permissions" issue is not listed.

    :CaseImportance: Critical

    :Verifies: SAT-32566

    :parametrized: yes

    :CaseAutomation: Automated
    """
    org_name = rhcloud_manifest_org.name
    hostnames = [host.hostname for host in rhel_insights_vms]

    # Prepare misconfigured machines and upload data to Insights
    for vm in rhel_insights_vms:
        create_insights_recommendation(vm)

    with module_target_sat_insights.ui_session() as session:
        session.organization.select(org_name=org_name)

        # Search for the recommendations
        result = session.recommendationstab.search(OPENSSH_RECOMMENDATION)

        assert result[0]['Name'] == OPENSSH_RECOMMENDATION
        assert result[0]['Systems'] == '2'

        # Bulk remediate the Affected System.
        result = session.recommendationstab.bulk_remediate_affected_systems(OPENSSH_RECOMMENDATION)

        # Verify that the job Succeeded
        assert result['status']['Succeeded'] != 0
        assert result['overall_status']['is_success']
        assert len(result['hosts']) == len(rhel_insights_vms)

        # Verify that the expected hostnames are in results
        expected = {h.strip().lower() for h in hostnames}
        found = {r['Name'].strip().lower() for r in result['hosts']}
        missing = expected - found
        assert not missing, f"Missing hosts in results: {sorted(missing)}"

        # Verify that the recommendation is not listed anymore.
        assert (
            'No recommendations None of your connected systems are affected by enabled recommendations'
            in session.recommendationstab.search(OPENSSH_RECOMMENDATION)[0]['Name']
        )


@pytest.mark.e2e
@pytest.mark.pit_server
@pytest.mark.pit_client
@pytest.mark.no_containers
@pytest.mark.rhel_ver_match(r'^(?!7).*')
@pytest.mark.parametrize('module_target_sat_insights', [False], ids=['local'], indirect=True)
def test_iop_recommendations_host_details_e2e(
    rhel_insights_vm,
    rhcloud_manifest_org,
    module_target_sat_insights,
):
    """Set up Satellite with iop enabled, create condition on the host that violates advisor rules,
    see the recommendation on the host details page, and apply the remediation.

    :id: 282a7ef0-33a4-4dd4-8712-064a30cb54c6

    :steps:
        1. Set up Satellite with iop enabled.
        2. In Satellite UI, go to All Hosts > Hostname > Recommendations.
        3. Run remediation for "OpenSSH config permissions" recommendation against host.
        4. Verify that the remediation job completed successfully.
        5. Search for previously remediated issue.

    :expectedresults:
        1. Host recommendation related to "OpenSSH config permissions" issue is listed
            for misconfigured machine.
        2. Remediation job finished successfully.
        3. Host recommendation related to "OpenSSH config permissions" issue is not listed.

    :CaseImportance: Critical

    :Verifies: SAT-32566

    :parametrized: yes

    :CaseAutomation: Automated
    """
    org_name = rhcloud_manifest_org.name

    # Prepare misconfigured machine and upload data to Insights
    create_insights_recommendation(rhel_insights_vm)

    with module_target_sat_insights.ui_session() as session:
        session.organization.select(org_name=org_name)

        # Verify that we can see the rule hit via insights-client
        result = rhel_insights_vm.execute('insights-client --diagnosis')
        assert result.status == 0
        assert 'OPENSSH_HARDENING_CONFIG_PERMS' in result.stdout

        # Verify that searching by recommendations count is not available in IoP mode SAT-46497
        result = session.host_new.search_autocomplete('insights_recommendations_count >= 1')
        assert "Searching by recommendations count is not available in IoP mode" in result[0]

        result = session.host_new.get_recommendations(rhel_insights_vm.hostname)
        assert any(row.get('Description') == OPENSSH_RECOMMENDATION for row in result), (
            f"No row found with Recommendation == {OPENSSH_RECOMMENDATION}"
        )
        # Remediate the Affected System.
        result = session.host_new.remediate_host_recommendation(
            rhel_insights_vm.hostname,
            OPENSSH_RECOMMENDATION,
        )
        # Verify that the job Succeeded
        assert result['status']['Succeeded'] != 0
        assert result['overall_status']['is_success']

        # Verify that the recommendation is not listed anymore.
        result = session.host_new.get_recommendations(rhel_insights_vm.hostname)
        assert not any(row.get('Description') == OPENSSH_RECOMMENDATION for row in result), (
            f"Recommendation found: {OPENSSH_RECOMMENDATION}"
        )


@pytest.mark.e2e
@pytest.mark.no_containers
@pytest.mark.rhel_ver_match(r'^(?!7).*')
@pytest.mark.parametrize('module_target_sat_insights', [False], ids=['local'], indirect=True)
def test_iop_pathways_remediation_e2e(
    rhel_insights_vm,
    rhcloud_manifest_org,
    module_target_sat_insights,
):
    """Set up Satellite with iop enabled, create conditions that cause advisor recommendations
    to be grouped into a pathway, then remediate an affected system from the pathway's Systems tab.

    :id: 9a2e31cb-dd64-41e9-8751-82d518dddae5

    :steps:
        1. Set up Satellite with iop enabled and register a host.
        2. Create conditions that violate advisor rules and get grouped into a pathway.
        3. In Satellite UI, go to Red Hat Lightspeed > Recommendations > Pathways tab.
        4. Open a pathway's details page by clicking its name.
        5. Switch to the Systems tab and verify the affected host is listed.
        6. Remediate the affected host and verify the remediation job completes successfully.

    :expectedresults:
        1. At least one pathway is listed on the Pathways tab.
        2. The affected host is listed on the pathway's Systems tab.
        3. The remediation job finished successfully.

    :parametrized: yes
    """
    org_name = rhcloud_manifest_org.name

    # Prepare misconfigured machine so its recommendations are grouped into a pathway.
    create_pathways_recommendation(rhel_insights_vm)

    with module_target_sat_insights.ui_session() as session:
        session.organization.select(org_name=org_name)

        # Find the pathway that actually contains our host. Fixtures here are module-scoped,
        # so earlier tests seed other pathways; relying on ordering (pathways[0]) is fragile.
        pathways = session.pathways.read(widget_names='table')['table']
        assert pathways, 'No pathways were listed on the Pathways tab'

        pathway_name = None
        for pathway in pathways:
            systems = session.pathways.read_systems(pathway['Name'])
            if any(row['Name'] == rhel_insights_vm.hostname for row in systems):
                pathway_name = pathway['Name']
                break
        assert pathway_name, f'No pathway contains {rhel_insights_vm.hostname}'

        # Remediate the affected system from the pathway's Systems tab.
        result = session.pathways.remediate_system_via_pathways(
            pathway_name, rhel_insights_vm.hostname
        )

        # Verify that the remediation job Succeeded.
        assert result['status']['Succeeded'] != 0
        assert result['overall_status']['is_success']


@pytest.mark.parametrize("module_target_sat_insights", [False], ids=["local"], indirect=True)
def test_iop_negative_rhcloud_inventory_upload_not_displayed(module_target_sat_insights):
    """Verify that the 'Red Hat Lightspeed > Inventory Upload' navigation item is not available
    when the Satellite is configured to use IoP.

    :id: 84023ae9-7bc4-4332-9aaf-749d6c48c2d2

    :steps:
        1. Configure Satellite with IOP
        2. Check that 'Inventory Upload' is not visible under 'Red Hat Lightspeed'.

    :expectedresults:
        1. "Inventory Upload" is not visible under "Red Hat Lightspeed".
    """
    with module_target_sat_insights.ui_session() as session:
        view = session.dashboard.navigate_to(session.dashboard, 'All')
        with pytest.raises(Exception, match='not found in navigation tree'):
            view.menu.select('Red Hat Lightspeed', 'Inventory Upload')


@pytest.mark.e2e
@pytest.mark.no_containers
@pytest.mark.rhel_ver_match(r'^(?!7).*')
@pytest.mark.parametrize('module_target_sat_insights', [False], ids=['local'], indirect=True)
def test_iop_recommendations_remediation_type_and_status(
    rhel_insights_vm,
    rhcloud_manifest_org,
    module_target_sat_insights,
):
    """Set up Satellite with iop enabled, verify recommendations remediation type,
    disable the recommendation, check status, then re-enable the recommendation.

    :id: 62834698-b4b8-4218-855c-2b2aa584b364

    :steps:
        1. Set up Satellite with iop enabled.
        2. In Satellite UI, go to Red Hat Lightspeed > Recommendations.
        3. Search for "OpenSSH config permissions" recommendation.
        4. Verify the recommendation's remediation type is "Playbook".
        5. Disable recommendation.
        6. Verify recommendation is disabled.
        7. Re-enable recommendation.
        8. Verify recommendation is enabled.

    :expectedresults:
        1. Red Hat Lightspeed recommendation related to "OpenSSH config permissions" issue is listed
            for misconfigured machine.
        2. The recommendation has remediation type "Playbook".
        3. Recommendation can be disabled and re-enabled.

    :Verifies: SAT-32566, SAT-38139

    :parametrized: yes

    :CaseAutomation: Automated
    """
    org_name = rhcloud_manifest_org.name

    # Verify insights-client package is installed
    assert rhel_insights_vm.execute('insights-client --version').status == 0

    # Prepare misconfigured machine and upload data to Insights
    create_insights_recommendation(rhel_insights_vm)

    with module_target_sat_insights.ui_session() as session:
        session.organization.select(org_name=org_name)

        # Verify that we can see the rule hit via insights-client
        result = rhel_insights_vm.execute('insights-client --diagnosis')
        assert result.status == 0
        assert 'OPENSSH_HARDENING_CONFIG_PERMS' in result.stdout

        # Search for the recommendation and assert its remediation type
        result = session.recommendationstab.search(OPENSSH_RECOMMENDATION)
        assert result[0]['Name'] == OPENSSH_RECOMMENDATION
        assert result[0]['Remediation type'] == 'Playbook'

        # Disable recommendation
        session.recommendationstab.disable_recommendation(
            recommendation_name=OPENSSH_RECOMMENDATION
        )
        # Verify that the disabled recommendation is filtered
        result = session.recommendationstab.apply_filter("Status", "Disabled")
        assert 'Decreased security: OpenSSH config permissions' in result[0]['Name']

        session.recommendationstab.enable_recommendation(
            recommendation_name='Decreased security: OpenSSH config permissions'
        )
        # Verify that recommendation is enabled
        session.recommendationstab.apply_filter("Status", "Enabled")
        result = session.recommendationstab.apply_filter(
            "Name", OPENSSH_RECOMMENDATION, is_search=True
        )
        assert 'Decreased security: OpenSSH config permissions' in result[0]['Name']


@pytest.mark.no_containers
@pytest.mark.rhel_ver_list([settings.content_host.default_rhel_version])
@pytest.mark.parametrize('module_target_sat_insights', [False], ids=['local'], indirect=True)
def test_iop_insights_rbac_view_only_permissions(
    test_name,
    vulnerable_rhel_host,
    rhcloud_manifest_org,
    module_target_sat_insights,
    setup_content_for_iop,
    default_location,
):
    """Verify that a user with view-only permissions can access Insights Recommendations
    and Vulnerabilities but cannot perform edit actions.

    :id: a1b2c3d4-e5f6-4a5b-8c9d-0e1f2a3b4c5d

    :steps:
        1. Create a role with only view permissions (view_advisor, view_vulnerability).
        2. Create a test user with the role and log in.
        3. Navigate to Red Hat Lightspeed → Recommendations.
        4. Verify page loads and displays recommendations.
        5. Verify edit actions (enable/disable) are hidden for recommendations.
        6. Navigate to Red Hat Lightspeed → Vulnerabilities.
        7. Verify page loads and vulnerabilities are accessible.
        8. Verify edit actions are hidden for vulnerabilities.

    :expectedresults:
        1. User can view the Recommendations page.
        2. Recommendations are displayed.
        3. Edit actions are not available for recommendations.
        4. User can view the Vulnerabilities page.
        5. Edit actions are not available for vulnerabilities.

    :parametrized: yes
    """
    CVE_ID = VULNERABLE_PACKAGES[vulnerable_rhel_host.os_version.major]['cves'][0]
    org_name = rhcloud_manifest_org.name

    # Create user with view-only permissions
    user, user_password = create_rbac_user(
        target_sat=module_target_sat_insights,
        organization=rhcloud_manifest_org,
        location=default_location,
        rhcloud_role_name='ForemanRhCloud Read Only',
        additional_permissions={
            'Organization': ['view_organizations'],
            'Location': ['view_locations'],
            'Host': ['view_hosts'],
        },
    )

    # Prepare misconfigured machine and upload data to Insights
    create_insights_recommendation(vulnerable_rhel_host)

    # Log in as the view-only user
    with module_target_sat_insights.ui_session(test_name, user.login, user_password) as session:
        session.organization.select(org_name=org_name)

        # Verify that we can see the rule hit via insights-client
        result = vulnerable_rhel_host.execute('insights-client --diagnosis')
        assert result.status == 0
        assert 'OPENSSH_HARDENING_CONFIG_PERMS' in result.stdout
        result = session.recommendationstab.search(OPENSSH_RECOMMENDATION)
        assert result[0]['Name'] == OPENSSH_RECOMMENDATION
        # Verify edit actions are hidden (disable/enable action should not be available) in the UI
        with pytest.raises(NoSuchElementException):
            # Disable recommendation
            session.recommendationstab.disable_recommendation(
                recommendation_name=OPENSSH_RECOMMENDATION
            )
        vulnerabilities = session.cloudvulnerability.read_cve(CVE_ID)
        assert vulnerabilities is not None, f'CVE {CVE_ID} not found in vulnerabilities table'
        # Test Vulnerability without edit permissions
        with pytest.raises(NoSuchElementException):
            session.cloudvulnerability.edit_vulnerabilities(CVE_ID)


@pytest.mark.no_containers
@pytest.mark.rhel_ver_list([settings.content_host.default_rhel_version])
@pytest.mark.parametrize('module_target_sat_insights', [False], ids=['local'], indirect=True)
def test_iop_insights_rbac_edit_permissions(
    test_name,
    vulnerable_rhel_host,
    rhcloud_manifest_org,
    module_target_sat_insights,
    setup_content_for_iop,
    default_location,
):
    """Verify that a user with edit permissions can access Insights Recommendations
    and Vulnerabilities and perform remediation actions.

    :id: b2c3d4e5-f6a7-4b5c-9d0e-1f2a3b4c5d6e

    :steps:
        1. Create a role with both view and edit permissions (view_advisor, edit_advisor,
           view_vulnerability, edit_vulnerability).
        2. Create a test user with the role and log in.
        3. Navigate to Red Hat Lightspeed → Recommendations.
        4. Verify page loads and displays recommendations.
        5. Verify all edit actions (remediation) are enabled and functional for recommendations.
        6. Navigate to Red Hat Lightspeed → Vulnerabilities.
        7. Verify page loads and displays vulnerabilities.
        8. Verify all edit actions (remediation) are enabled for vulnerabilities.

    :expectedresults:
        1. User can view the Recommendations page.
        2. Recommendations are displayed.
        3. User can successfully remediate recommendations.
        4. User can view the Vulnerabilities page.
        5. User can access remediation actions for vulnerabilities.

    :parametrized: yes
    """
    CVE_ID = VULNERABLE_PACKAGES[vulnerable_rhel_host.os_version.major]['cves'][0]
    org_name = rhcloud_manifest_org.name

    # Create user with edit permissions
    user, user_password = create_rbac_user(
        target_sat=module_target_sat_insights,
        organization=rhcloud_manifest_org,
        location=default_location,
        rhcloud_role_name='ForemanRhCloud',
        additional_permissions={
            'Organization': ['view_organizations'],
            'Location': ['view_locations'],
            'Host': ['view_hosts'],
        },
    )

    # Prepare misconfigured machine and upload data to Insights
    create_insights_recommendation(vulnerable_rhel_host)

    # Log in as the user with edit permissions
    with module_target_sat_insights.ui_session(test_name, user.login, user_password) as session:
        session.organization.select(org_name=org_name)

        # Verify that we can see the rule hit via insights-client
        result = vulnerable_rhel_host.execute('insights-client --diagnosis')
        assert result.status == 0
        assert 'OPENSSH_HARDENING_CONFIG_PERMS' in result.stdout
        # Disable recommendation
        session.recommendationstab.disable_recommendation(
            recommendation_name=OPENSSH_RECOMMENDATION
        )
        # Verify that the disabled recommendation is filtered
        result = session.recommendationstab.apply_filter("Status", "Disabled")
        assert 'No recommendations' not in result[0]['Name']
        assert 'Decreased security: OpenSSH config permissions' in [
            recommendation['Name'] for recommendation in result
        ]

        # Test Vulnerability with edit permissions
        session.cloudvulnerability.edit_vulnerabilities(CVE_ID)
        vulnerabilities = session.cloudvulnerability.read_cve(CVE_ID)
        # Find the edited CVE in the list of vulnerabilities
        assert vulnerabilities['Status'] == 'In review'


@pytest.mark.rhel_ver_list([settings.content_host.default_rhel_version])
@pytest.mark.parametrize('module_target_sat_insights', [False], ids=['local'], indirect=True)
def test_iop_insights_rbac_no_permissions(
    test_name,
    rhel_insights_vm,
    rhcloud_manifest_org,
    module_target_sat_insights,
    default_location,
):
    """Verify that a user with no advisor or vulnerability permissions cannot access
    Insights Recommendations or Vulnerabilities.

    :id: e5f6a7b8-c9d0-4e5f-2a3b-4c5d6e7f8a9b

    :steps:
        1. Create a role with no advisor or vulnerability permissions.
        2. Create a test user with the role and log in.
        3. Attempt to navigate to Red Hat Lightspeed → Recommendations.
        4. Verify access is denied or page is not accessible.
        5. Attempt to navigate to Red Hat Lightspeed → Vulnerabilities.
        6. Verify access is denied or page is not accessible.

    :expectedresults:
        1. User cannot access the Recommendations page.
        2. User cannot access the Vulnerabilities page.
        3. Navigation items may be hidden or access is denied with permission error.

    :parametrized: yes

    """
    # Create user with no advisor or vulnerability permissions
    user, user_password = create_rbac_user(
        target_sat=module_target_sat_insights,
        organization=rhcloud_manifest_org,
        location=default_location,
        rhcloud_role_name=None,
        additional_permissions={
            'Organization': ['view_organizations'],
            'Location': ['view_locations'],
            'Host': ['view_hosts'],
            None: ['generate_foreman_rh_cloud', 'view_foreman_rh_cloud'],
            'InsightsHit': ['view_insights_hits'],
        },
    )

    # Prepare misconfigured machine and upload data to Insights
    create_insights_recommendation(rhel_insights_vm)

    # Log in as the user with no insights permissions
    # User is already in their default organization, no need to select
    with module_target_sat_insights.ui_session(test_name, user.login, user_password) as session:
        # Attempt to access Recommendations - should fail or be inaccessible
        permission = session.recommendationstab.read_no_authorized_message()
        assert permission == "You do not have access to Advisor"
        permission = session.cloudvulnerability.read_no_authorized_message()
        assert permission == "You do not have access to Vulnerability"
