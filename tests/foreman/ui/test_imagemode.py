"""UI tests for Image Mode Hosts

:Requirement: ImageMode

:CaseAutomation: Automated

:CaseComponent: ImageMode

:Team: Artemis

:CaseImportance: High
"""

import json
import time

from fauxfactory import gen_alpha, gen_string
import pytest
from wait_for import wait_for

from robottelo.config import settings
from robottelo.constants import (
    BOOTABLE_REPO,
    DEFAULT_LOC,
    DUMMY_BOOTC_FACTS,
    OSCAP_PERIOD,
    OSCAP_PROFILE,
    OSCAP_WEEKDAY,
)
from tests.foreman.api.test_host import _create_transient_packages
from tests.foreman.longrun.test_oscap import (
    fetch_scap_and_profile_id,
    find_content_to_update,
    update_scap_content,
)


@pytest.fixture
def rex_fallback_proxy_enabled(target_sat):
    """Ensure the Satellite can run remote execution jobs even when the host is
    not associated with an REX-enabled proxy (common for broker-provisioned
    bootc hosts), by enabling remote_execution_fallback_proxy."""
    default = target_sat.update_setting('remote_execution_fallback_proxy', True)
    yield
    if default is not None:
        target_sat.update_setting('remote_execution_fallback_proxy', default)


def test_bootc_booted_container_images(
    target_sat, dummy_bootc_host, function_ak_with_cv, function_org
):
    """Create a bootc host with a dummy facts file, and read its information via the Booted Container Images UI

    :id: c15f02a2-05e0-447a-bbcc-aace08d40d1a

    :expectedresults: Booted Container Images contains the correct information for a given booted image

    :Verifies:SAT-27163
    """
    bootc_dummy_info = json.loads(DUMMY_BOOTC_FACTS)
    assert (
        dummy_bootc_host.register(function_org, None, function_ak_with_cv.name, target_sat).status
        == 0
    )
    assert dummy_bootc_host.subscribed

    with target_sat.ui_session() as session:
        session.organization.select(function_org.name)
        booted_container_image_info = session.bootc.read(bootc_dummy_info['bootc.booted.image'])
        assert (
            booted_container_image_info[0]['Image name'] == bootc_dummy_info['bootc.booted.image']
        )
        assert booted_container_image_info[0]['Image digests'] == '1'
        assert booted_container_image_info[0]['Hosts'] == '1'
        assert (
            booted_container_image_info[1]['Image digest']
            == bootc_dummy_info['bootc.booted.digest']
        )
        assert booted_container_image_info[1]['Hosts'] == '1'


def test_bootc_host_details(target_sat, dummy_bootc_host, function_ak_with_cv, function_org):
    """Create a bootc host, and read it's information via the Host Details UI

    :id: 842356e9-8798-421d-aca6-0a1774c3f22b

    :expectedresults: Host Details UI contains the proper information for a bootc host

    :Verifies:SAT-27171
    """
    bootc_dummy_info = json.loads(DUMMY_BOOTC_FACTS)
    assert (
        dummy_bootc_host.register(function_org, None, function_ak_with_cv.name, target_sat).status
        == 0
    )
    assert dummy_bootc_host.subscribed

    with target_sat.ui_session() as session:
        session.organization.select(function_org.name)
        values = session.host_new.get_details(
            dummy_bootc_host.hostname, widget_names='details.bootc'
        )
        assert (
            values['details']['bootc']['details']['running_image']
            == bootc_dummy_info['bootc.booted.image']
        )
        assert (
            values['details']['bootc']['details']['running_image_digest']
            == bootc_dummy_info['bootc.booted.digest']
        )
        assert (
            values['details']['bootc']['details']['rollback_image']
            == bootc_dummy_info['bootc.rollback.image']
        )
        assert (
            values['details']['bootc']['details']['rollback_image_digest']
            == bootc_dummy_info['bootc.rollback.digest']
        )


def test_bootc_rex_job(
    target_sat, bootc_host, function_ak_with_cv, function_org, rex_fallback_proxy_enabled
):
    """Run all bootc rex job (switch, upgrade, rollback, status) through Host Details UI

    :id: ef92a5f7-8cc7-4849-822c-90ea68b10554

    :expectedresults: Host Details UI links to the proper template, which runs successfully for all templates

    :Verifies:SAT-27154, SAT-27158
    """
    BOOTC_SWITCH_TARGET = "images.paas.redhat.com/bootc/rhel-bootc:latest-10.0"
    BOOTC_BASE_IMAGE = "localhost/tpl-bootc-rhel-10.0:latest"
    assert bootc_host.register(function_org, None, function_ak_with_cv.name, target_sat).status == 0
    assert bootc_host.subscribed

    with target_sat.ui_session() as session:
        session.organization.select(function_org.name)
        # bootc status
        session.host_new.run_bootc_job(bootc_host.hostname, 'status')
        task_result = target_sat.wait_for_tasks(
            search_query=(f'Remote action: Run Bootc status on {bootc_host.hostname}'),
            search_rate=2,
            max_tries=30,
        )
        task_status = target_sat.api.ForemanTask(id=task_result[0].id).poll()
        assert task_status['result'] == 'success'
        assert f'image: {BOOTC_BASE_IMAGE}' in task_status['humanized']['output']
        assert 'Successfully updated the system facts.' in task_status['humanized']['output']
        # bootc switch
        session.host_new.run_bootc_job(
            bootc_host.hostname, 'switch', job_options=BOOTC_SWITCH_TARGET
        )
        task_result = target_sat.wait_for_tasks(
            search_query=(f'Remote action: Run Bootc switch on {bootc_host.hostname}'),
            search_rate=2,
            max_tries=30,
        )
        task_status = target_sat.api.ForemanTask(id=task_result[0].id).poll()
        assert task_status['result'] == 'success'
        assert 'Successfully updated the system facts.' in task_status['humanized']['output']
        assert f'Queued for next boot: {BOOTC_SWITCH_TARGET}' in task_status['humanized']['output']
        # bootc upgrade
        session.host_new.run_bootc_job(bootc_host.hostname, 'upgrade')
        task_result = target_sat.wait_for_tasks(
            search_query=(f'Remote action: Run Bootc upgrade on {bootc_host.hostname}'),
            search_rate=2,
            max_tries=30,
        )
        task_status = target_sat.api.ForemanTask(id=task_result[0].id).poll()
        assert task_status['result'] == 'success'
        assert 'Successfully updated the system facts.' in task_status['humanized']['output']
        assert f'No changes in {BOOTC_SWITCH_TARGET}' in task_status['humanized']['output']
        # reboot the host, to ensure there is a rollback image
        bootc_host.execute('reboot')
        bootc_host.wait_for_connection()
        # bootc rollback
        session.host_new.run_bootc_job(bootc_host.hostname, 'rollback')
        task_result = target_sat.wait_for_tasks(
            search_query=(f'Remote action: Run Bootc rollback on {bootc_host.hostname}'),
            search_rate=2,
            max_tries=30,
        )
        task_status = target_sat.api.ForemanTask(id=task_result[0].id).poll()
        assert task_status['result'] == 'success'
        assert 'Next boot: rollback deployment' in task_status['humanized']['output']
        assert 'Successfully updated the system facts.' in task_status['humanized']['output']
        # Check that the display in host details matches the task output
        values = session.host_new.get_details(bootc_host.hostname, widget_names='details.bootc')
        assert values
        assert values['details']['bootc']['details']['running_image'] == BOOTC_SWITCH_TARGET
        assert values['details']['bootc']['details']['rollback_image'] == BOOTC_BASE_IMAGE
    # Avoid SSH timeout during broker cleanup
    bootc_host.wait_for_connection()


def test_bootc_transient_install_warning(target_sat, bootc_host, function_ak_with_cv, function_org):
    """Create a bootc host, and verify that all expected places warn you that package
    installs will be transient.

    :id: 10aea249-4e46-4e4f-a435-cff7e92afbdd

    :steps:
        1.Create and register a bootc host.
        2.Navigate to the All Hosts UI, and the Manage Packages and Manage Errata wizards.


    :expectedresults: In the 3 above cases, it is communicated to the user that package/errata actions will be transient.

    :Verifies: SAT-31251
    """
    assert bootc_host.register(function_org, None, function_ak_with_cv.name, target_sat).status == 0
    assert bootc_host.subscribed

    with target_sat.ui_session() as session:
        session.organization.select(function_org.name)
        session.location.select(loc_name=DEFAULT_LOC)
        # Check the banner on the Content tab of All Hosts
        values = session.host_new.get_details(
            bootc_host.hostname, widget_names='content.transient_install_alert'
        )
        assert (
            values["content"]["transient_install_alert"]
            == 'Any updates to image mode host(s) will be lost on the next reboot.'
        )
        # Check the banner on the Manage Packages and Manage Errata wizards
        values = session.all_hosts.get_package_and_errata_wizard_review_hosts_text()
        banner_string = "Note that package actions on any image mode hosts will be transient and lost on the next reboot."
        assert banner_string in values[0]
        assert banner_string in values[1]


@pytest.mark.e2e
@pytest.mark.rhel_ver_list([settings.content_host.default_rhel_version])
def test_positive_oscap_remediation_bootc(module_org, default_smart_proxy, target_sat, bootc_host):
    """Run an OSCAP scan and remediate through WebUI on Bootc Host

    :id: 72ffdcca-ad7a-41ff-8c74-83969b740ab2

    :setup: scap content, scap policy, host group associated with the policy,

    :steps:
        1. Create a valid scap content
        2. Import Ansible role theforeman.foreman_scap_client
        3. Import Ansible Variables needed for the role
        4. Create a scap policy with ansible as deploy option
        5. Associate the policy with a hostgroup
        6. Provision a host using the hostgroup
        7. Configure REX and associate the Ansible role to created host
        8. Play roles for the host
        9. In WebUI, take a look at the ARF report and remediate one of the failures

    :expectedresults: REX job should be success and ARF report should be sent to satellite

    :customerscenario: true

    :CaseImportance: High

    :Verifies: SAT-31579
    """
    # Check for required Ansible role before creating resources
    target_sat.cli.Ansible.roles_import({'proxy-id': default_smart_proxy.id})
    target_sat.cli.Ansible.variables_import({'proxy-id': default_smart_proxy.id})
    roles = target_sat.cli.Ansible.roles_list({'search': 'foreman_scap_client'})
    if not roles:
        pytest.skip('foreman_scap_client Ansible role not available in this environment')
    role_id = roles[0].get('id')

    ak_name = f'ak_{gen_string("alpha")}_rhel10'
    cv_name = f'cv_{gen_string("alpha")}_rhel10'
    profile = OSCAP_PROFILE['cbrhel10']
    lifecycle_env = target_sat.api.LifecycleEnvironment(
        organization=module_org, name=gen_string('alpha')
    ).create()
    content_view = target_sat.api.ContentView(organization=module_org, name=cv_name).create()
    content_view.publish()
    content_view = content_view.read()
    assert len(content_view.version) == 1, "CV not published"
    version = content_view.version[0].read()
    version.promote(data={'environment_ids': lifecycle_env.id, 'force': True})
    cvenv_id = target_sat.api_factory.get_cvenv_id(content_view, lifecycle_env)
    activation_key = target_sat.api.ActivationKey(
        name=ak_name,
        content_view_environment_ids=[cvenv_id],
        organization=module_org,
    ).create()
    # Setup org for a custom repo for RHEL10
    target_sat.cli_factory.setup_org_for_a_custom_repo(
        {
            'url': settings.repos.satclient_repo.rhel10,
            'organization-id': module_org.id,
            'content-view-id': content_view.id,
            'lifecycle-environment-id': lifecycle_env.id,
            'activationkey-id': activation_key.id,
        }
    )

    contenthost = bootc_host
    os_version = contenthost.os_version.major
    distro = f'rhel{os_version}'

    # Create a hostgroup
    hgrp_name = gen_string('alpha')
    policy_name = gen_string('alpha')
    hostgroup = target_sat.cli_factory.hostgroup(
        {
            'content-source-id': default_smart_proxy.id,
            'name': hgrp_name,
            'organization': module_org.name,
            'lifecycle-environment': lifecycle_env.name,
            'content-view': cv_name,
            'ansible-role-ids': role_id,
            'openscap-proxy-id': default_smart_proxy.id,
        }
    )

    # Adding IPv6 proxy for IPv6 communication
    contenthost.enable_ipv6_dnf_and_rhsm_proxy()
    contenthost.enable_ipv6_system_proxy()

    # Register a host
    result = contenthost.register(
        module_org,
        None,
        ak_name,
        target_sat,
        ignore_subman_errors=True,
        force=True,
        insecure=True,
        hostgroup=hostgroup,
    )
    assert result.status == 0, f'Failed to register host: {result.stderr}'
    rhel_repo = settings.repos.rhel10_os
    contenthost.create_custom_repos(**rhel_repo)
    # Create SCAP content
    content = find_content_to_update(target_sat, module_org, distro, contenthost)
    update_scap_content(module_org, target_sat, content)

    # Create oscap_policy.
    scap_id, scap_profile_id = fetch_scap_and_profile_id(target_sat, content, profile)
    target_sat.cli_factory.make_scap_policy(
        {
            'scap-content-id': scap_id,
            'hostgroups': hgrp_name,
            'deploy-by': 'ansible',
            'name': policy_name,
            'period': OSCAP_PERIOD['weekly'].lower(),
            'scap-content-profile-id': scap_profile_id,
            'weekday': OSCAP_WEEKDAY['friday'].lower(),
            'organizations': module_org.name,
        }
    )

    # Workaround for bootc-container we use for testing, needs cron installed
    result = contenthost.execute("dnf install -y --transient rpm-cron")
    # Sleep is to give cron time to install
    time.sleep(5)
    assert result.status == 0
    result = contenthost.execute("sudo systemctl start crond")
    assert result.status == 0

    # Apply policy
    job_id = target_sat.cli.Host.ansible_roles_play({'name': contenthost.hostname.lower()})[0].get(
        'id'
    )
    target_sat.wait_for_tasks(
        f'resource_type = JobInvocation and resource_id = {job_id} and action ~ "hosts job"'
    )
    result = target_sat.cli.JobInvocation.info({'id': job_id})['success']
    try:
        result = target_sat.cli.JobInvocation.info({'id': job_id})['success']
        assert result == '1'
    except AssertionError as err:
        output = ' '.join(
            target_sat.cli.JobInvocation.get_output({'id': job_id, 'host': contenthost.hostname})
        )
        result = f'host output: {output}'
        raise AssertionError(result) from err

    # Run the actual oscap scan on the clients and
    # upload report to Internal Capsule.
    contenthost.execute_foreman_scap_client()
    arf_id = target_sat.cli.Arfreport.list({'search': f'host={contenthost.hostname.lower()}'})[0][
        'id'
    ]

    # Remediate
    with target_sat.ui_session() as session:
        assert contenthost.execute('rpm -q aide').status != 0, (
            'This test expects package "aide" NOT to be installed but it is. If this fails, it\'s probably a matter of wrong assumption of this test, not a product bug.'
        )
        title = 'xccdf_org.ssgproject.content_rule_package_aide_installed'
        session.organization.select(module_org.name)
        results = session.oscapreport.details(f'id={arf_id}', widget_names=['table'], limit=10)[
            'table'
        ]
        results_failed = [result for result in results if result['Result'] == 'fail']
        if title not in [result['Resource'] for result in results_failed]:
            results = session.oscapreport.details(f'id={arf_id}', widget_names=['table'])['table']
            results_failed = [result for result in results if result['Result'] == 'fail']
        assert title in [result['Resource'] for result in results_failed], (
            'This test expects the report to contain failure of "aide" package presence check. If this fails, it\'s probably a matter of wrong assumption of this test, not a product bug.'
        )
        session.oscapreport.remediate(f'id={arf_id}', title)
        assert contenthost.execute("rpm -q aide").status == 0


@pytest.mark.parametrize('setting_update', ['lab_features=True'], indirect=True)
def test_synced_repo_manifest_read(function_org, function_product, setting_update, target_sat):
    """Create and sync a container repository, and read it's manifest details

    :id: f7d9e328-a8af-4bc0-bb90-e5c612e8ff93

    :parametrized: yes

    :steps:
        1. Sync a docker Repository
        2. Read the docker_manifest_list and docker_manifests information
        3. Navigate to the Container Images feature.
        4. Read the manifest information for a manifest list
        5. Read the manifest information for a child manifest

    :expectedresults: The manifest list and child manifest details are listed correctly.

    :Verifies: SAT-38204, SAT-38201
    """
    repo = target_sat.api.Repository(
        name=gen_alpha(),
        content_type='docker',
        docker_upstream_name=BOOTABLE_REPO['upstream_name'],
        product=function_product,
        url=settings.container.pulp.registry_hub,
    ).create()
    repo.sync()
    repo = repo.read()
    assert repo.content_counts['docker_manifest'] > 0
    manifest_list = target_sat.api.Repository(id=repo.id).docker_manifest_lists()['results'][0]
    manifest = target_sat.api.Repository(id=repo.id).docker_manifests()['results'][0]
    label_list = []
    for label in manifest['labels'].items():
        label_list.append(f'{label[0]} = {label[1]}')

    with target_sat.ui_session() as session:
        session.organization.select(function_org.name)
        # Verify manifest list information
        synced_manifest_list_info = session.containerimages.read_manifest_details(
            manifest_list['tags'][0]['name'], manifest_list['digest']
        )
        assert synced_manifest_list_info['manifest_type'].lower() == manifest_list['manifest_type']
        assert 'No labels' in synced_manifest_list_info['manifest_labels']
        assert synced_manifest_list_info['manifest_repository'] == repo.name
        assert synced_manifest_list_info['manifest_digest'] == manifest_list['digest']
        assert synced_manifest_list_info['manifest_name'] == manifest_list['tags'][0]['name']
        # Verify child manifest information
        # Workaround for navigation bug
        session.browser.refresh()
        synced_child_manifest_info = session.containerimages.read_manifest_details(
            manifest_list['tags'][0]['name'], manifest['digest'], is_child=True
        )
        assert synced_child_manifest_info['manifest_type'].lower() == manifest['content_type']
        for label in label_list:
            assert label in synced_child_manifest_info['manifest_labels']
        assert synced_child_manifest_info['manifest_repository'] == repo.name
        assert synced_child_manifest_info['manifest_digest'] == manifest['digest']


@pytest.mark.rhel_ver_list([settings.content_host.default_rhel_version])
def test_bootc_transient_package_column(
    session, bootc_host, rhel_contenthost, function_org, function_ak_with_cv, target_sat
):
    """Verify Host Details Package table shows correct persistence data for a bootc host, and isn't displayed for a regular host.

    :id: 451317d5-4e77-4173-bcbe-4cf7b9108baf

    :steps:
        1. Register a bootc host.
        2. Register a regular host.
        3. Setup dummy transient package data on both hosts, including a package of each possible type.
        4. Navigate to the Host Details Package table for both hosts, and read it.

    :expectedresults: The bootc host displays correct persistence data in the table, and that the column doesn't display for regular hosts.

    :Verifies: SAT-36790
    """
    assert bootc_host.register(function_org, None, function_ak_with_cv.name, target_sat).status == 0
    assert bootc_host.subscribed
    assert (
        rhel_contenthost.register(function_org, None, function_ak_with_cv.name, target_sat).status
        == 0
    )
    assert rhel_contenthost.subscribed
    # Insert fake package persistence data in both hosts.
    package_data = [
        {
            'name': 'test-package-1',
            'version': '1.0.0',
            'release': '1.el9',
            'arch': 'x86_64',
            'persistence': 'transient',
        },
        {
            'name': 'test-package-2',
            'version': '2.1.3',
            'release': '2.el9',
            'arch': 'x86_64',
            'persistence': 'persistent',
        },
        {
            'name': 'test-package-3',
            'version': '2.1.3',
            'release': '2.el9',
            'arch': 'x86_64',
            'persistence': None,
        },
    ]
    _create_transient_packages(target_sat, bootc_host.nailgun_host, package_data)
    _create_transient_packages(target_sat, rhel_contenthost.nailgun_host, package_data)

    with target_sat.ui_session() as session:
        session.organization.select(org_name=function_org.name)
        # Navigate to Host Details page for the bootc_host, and verify the column is present and has appropriate information.
        packages = session.host_new.get_packages(bootc_host.hostname, 'test-package')
        assert packages[0]['Package'] == 'test-package-1'
        assert packages[0]['Persistence'] == 'Transient'
        assert packages[1]['Package'] == 'test-package-2'
        assert packages[1]['Persistence'] == 'Persistent'
        assert packages[2]['Package'] == 'test-package-3'
        assert packages[2]['Persistence'] == '—'
        # Navigate to Host Details page for the normal host, and verify the column is not present.
        rhel_packages = session.host_new.get_packages(rhel_contenthost.hostname, 'test-package')
        assert 'Persistence' not in rhel_packages[0]


def test_generate_containerfile_command(
    session, bootc_host, function_org, function_ak_with_cv, target_sat
):
    """Verify the Generate Containerfile Command modal generates the proper command.

    :id: 189f3834-0592-4f43-a20a-67ea6a50b3b2
    :steps:
        1. Register a bootc host.
        2. Setup dummy transient package data on it, including a package of each possible type.
        3. Navigate to the Host details package information UI, and select the packages.
        4. Open the Generate Containerfile Command modal.

    :expectedresults: The modal correctly generates commands when unknown persistence value packages are and aren't included.

    :Verifies: SAT-36793
    """
    assert bootc_host.register(function_org, None, function_ak_with_cv.name, target_sat).status == 0
    assert bootc_host.subscribed
    # Insert fake package persistence data
    package_data = [
        {
            'name': 'test-package-1',
            'version': '1.0.0',
            'release': '1.el9',
            'arch': 'x86_64',
            'persistence': 'transient',
        },
        {
            'name': 'test-package-2',
            'version': '2.1.3',
            'release': '2.el9',
            'arch': 'x86_64',
            'persistence': 'persistent',
        },
        {
            'name': 'test-package-3',
            'version': '2.1.3',
            'release': '2.el9',
            'arch': 'x86_64',
            'persistence': None,
        },
    ]
    pkg1_nvra = f"{package_data[0]['name']}-{package_data[0]['version']}-{package_data[0]['release']}.{package_data[0]['arch']}"
    pkg2_nvra = f"{package_data[1]['name']}-{package_data[1]['version']}-{package_data[1]['release']}.{package_data[1]['arch']}"
    pkg3_nvra = f"{package_data[2]['name']}-{package_data[2]['version']}-{package_data[2]['release']}.{package_data[2]['arch']}"
    _create_transient_packages(target_sat, bootc_host.nailgun_host, package_data)

    with target_sat.ui_session() as session:
        session.organization.select(org_name=function_org.name)
        # Generate a Containerfile install command both with and without packages with unknown persistence included
        known_persistence = session.host_new.generate_containerfile_install_command(
            bootc_host.hostname, 3, 'test-package'
        )
        wait_for(lambda: session.browser.refresh(), timeout=5)
        unknown_persistence = session.host_new.generate_containerfile_install_command(
            bootc_host.hostname, 3, 'test-package', unknown_persistence=True
        )
        wait_for(lambda: session.browser.refresh(), timeout=5)
        no_transient_packages = session.host_new.generate_containerfile_install_command(
            bootc_host.hostname, 1, 'test-package-2'
        )
        # Assert only the known persistent packages are in the command.
        assert pkg1_nvra in known_persistence['command']
        assert pkg2_nvra not in known_persistence['command']
        assert pkg3_nvra not in known_persistence['command']
        assert (
            'Command contains 1 of 3 selected packages' in known_persistence['command_description']
        )
        # Assert only the known persistent packages, and packages with unknown persistence are in the command.
        assert pkg1_nvra in unknown_persistence['command']
        assert pkg2_nvra not in unknown_persistence['command']
        assert pkg3_nvra in unknown_persistence['command']
        assert (
            'Command contains 2 of 3 selected packages'
            in unknown_persistence['command_description']
        )
        # When no persistent or unknown packages are selected, verify the modal notifies the user.
        assert 'No transient packages found in selection' in no_transient_packages['no_packages']
