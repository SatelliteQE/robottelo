"""Test class for Host Group UI

:Requirement: Hostgroup

:CaseAutomation: Automated

:CaseComponent: HostGroup

:Team: Atlas

:CaseImportance: High

"""

from fauxfactory import gen_string
import pytest

from robottelo.config import settings
from robottelo.constants import LIBRARY_LCE


@pytest.mark.e2e
def test_positive_end_to_end(session, module_org, module_location, module_target_sat):
    """Perform end to end testing for host group component

    :id: 537d95f2-fe32-4e06-a2cb-21c80fe8e2e2

    :expectedresults: All expected CRUD actions finished successfully

    :CaseImportance: Critical
    """
    name = gen_string('alpha')
    new_name = gen_string('alpha')
    description = gen_string('alpha')
    architecture = module_target_sat.api.Architecture().create()
    os = module_target_sat.api.OperatingSystem(architecture=[architecture]).create()
    os_name = f'{os.name} {os.major}'
    domain = module_target_sat.api.Domain(
        organization=[module_org], location=[module_location]
    ).create()
    with session:
        # Create host group with some data
        session.hostgroup.create(
            {
                'host_group.name': name,
                'host_group.description': description,
                'host_group.content_view_environment': LIBRARY_LCE,
                'network.domain': domain.name,
                'operating_system.architecture': architecture.name,
                'operating_system.operating_system': os_name,
            }
        )
        hostgroup_values = session.hostgroup.read(name)
        assert hostgroup_values['host_group']['name'] == name
        assert hostgroup_values['host_group']['description'] == description
        assert hostgroup_values['host_group']['content_view_environment'] == LIBRARY_LCE
        assert hostgroup_values['operating_system']['architecture'] == architecture.name
        assert hostgroup_values['operating_system']['operating_system'] == os_name
        # Update host group with new name
        session.hostgroup.update(name, {'host_group.name': new_name})
        assert session.hostgroup.search(new_name)[0]['Name'] == new_name
        # Delete host group
        session.hostgroup.delete(new_name)
        assert not module_target_sat.api.HostGroup().search(query={'search': f'name={new_name}'})


@pytest.mark.foreman_installer
def test_negative_delete_with_discovery_rule(
    session, module_org, module_location, module_target_sat
):
    """Attempt to delete hostgroup which has dependent discovery rule

    :id: bd046e9a-f0d0-4110-8f94-fd04193cb3af

    :customerscenario: true

    :BZ: 1254102

    :expectedresults: Hostgroup was not deleted. Informative error message
        was shown

    :CaseImportance: High
    """
    hostgroup = module_target_sat.api.HostGroup(
        organization=[module_org], location=[module_location]
    ).create()
    module_target_sat.api.DiscoveryRule(
        hostgroup=hostgroup, organization=[module_org], location=[module_location]
    ).create()
    with session:
        assert session.hostgroup.search(hostgroup.name)[0]['Name'] == hostgroup.name
        # Make an attempt to delete host group that associated with discovery rule
        with pytest.raises(AssertionError) as context:
            session.hostgroup.delete(hostgroup.name)
        assert "Cannot delete record because dependent discovery rules exist" in str(context.value)
        assert session.hostgroup.search(hostgroup.name)[0]['Name'] == hostgroup.name


@pytest.mark.foreman_installer
def test_create_with_config_group(module_puppet_org, module_puppet_loc, session_puppet_enabled_sat):
    """Create new host group with assigned config group to it

    :id: 05a64d6b-113b-4652-86bf-19bc65b70131

    :CaseImportance: Medium

    :BlockedBy: SAT-40445

    :expectedresults: Host group created and contains proper config group
    """
    name = gen_string('alpha')
    environment = session_puppet_enabled_sat.api.Environment(
        organization=[module_puppet_org], location=[module_puppet_loc]
    ).create()
    config_group = session_puppet_enabled_sat.api.ConfigGroup().create()
    with session_puppet_enabled_sat.ui_session() as session:
        # Create host group with config group
        session.organization.select(org_name=module_puppet_org.name)
        session.location.select(loc_name=module_puppet_loc.name)
        session.hostgroup.create(
            {
                'host_group.name': name,
                'host_group.puppet_environment': environment.name,
                'puppet_enc.config_groups.assigned': [config_group.name],
            }
        )
        hostgroup_values = session.hostgroup.read(name, widget_names='puppet_enc')
        assert len(hostgroup_values['puppet_enc']['config_groups']['assigned']) == 1
        assert hostgroup_values['puppet_enc']['config_groups']['assigned'][0] == config_group.name


@pytest.mark.foreman_installer
@pytest.mark.skipif((not settings.robottelo.REPOS_HOSTING_URL), reason='Missing repos_hosting_url')
def test_create_with_puppet_class(module_puppet_org, module_puppet_loc, session_puppet_enabled_sat):
    """Create new host group with assigned puppet class to it

    :id: 166ca6a6-c0f7-4fa0-a3f2-b0d6980cf50d

    :CaseImportance: Medium

    :BlockedBy: SAT-40445

    :expectedresults: Host group created and contains proper puppet class
    """
    name = gen_string('alpha')
    pc_name = 'generic_1'
    env_name = session_puppet_enabled_sat.create_custom_environment(repo=pc_name)
    env = (
        session_puppet_enabled_sat.api.Environment()
        .search(query={'search': f'name={env_name}'})[0]
        .read()
    )
    env = session_puppet_enabled_sat.api.Environment(
        id=env.id,
        location=[module_puppet_loc],
        organization=[module_puppet_org],
    ).update(['location', 'organization'])
    env = session_puppet_enabled_sat.api.Environment(
        id=env.id, location=[module_puppet_loc]
    ).update(['location'])
    with session_puppet_enabled_sat.ui_session() as session:
        session.organization.select(org_name=module_puppet_org.name)
        session.location.select(loc_name=module_puppet_loc.name)
        # Create host group with puppet class
        session.hostgroup.create(
            {
                'host_group.name': name,
                'host_group.puppet_environment': env.name,
                'puppet_enc.classes.assigned': [pc_name],
            }
        )
        hostgroup_values = session.hostgroup.read(name, widget_names='puppet_enc')
        assert len(hostgroup_values['puppet_enc']['classes']['assigned']) == 1
        assert hostgroup_values['puppet_enc']['classes']['assigned'][0] == pc_name


def test_positive_create_new_host(
    session,
    target_sat,
    module_org,
    smart_proxy_location,
    host_ui_options,
):
    """Verify that content source field automatically populates when creating new host from host
    group.

    :id: 49704437-5ca1-46cb-b74e-de58396add37

    :steps:

        1. Create hostgroup with the Content Source field populated.
        2. Create host from Hosts > Create Host, selecting the hostgroup in the Host Group field.

    :expectedresults: The host's Content source field is automatically populated from the selected
        hostgroup.

    :BZ: 1866746

    :customerscenario: true
    """
    name = gen_string('alpha')
    description = gen_string('alpha')
    capsule = target_sat.api.SmartProxy().search(
        query={'search': f'feature = "Pulpcore" and url ~ {target_sat.hostname}'}
    )[0]
    capsule.location = [smart_proxy_location]
    capsule.update(['location'])
    capsule.organization = [module_org]
    capsule.update(['organization'])
    with target_sat.ui_session() as session:
        session.organization.select(module_org.name)
        session.location.select(smart_proxy_location.name)
        # Create host group with some data
        session.hostgroup.create(
            {
                'host_group.name': name,
                'host_group.description': description,
                'host_group.content_source': capsule.name,
                'locations.resources.assigned': [smart_proxy_location.name],
                'organizations.resources.assigned': [module_org.name],
            }
        )
        values, host_name = host_ui_options
        values['host.hostgroup'] = name
        session.host.create(values)
        values = session.host.read(host_name, widget_names='host')
        assert values['host']['name'] == host_name.partition('.')[0]
        assert values['host']['content_source'] == capsule.name


def test_positive_nested_host_groups(
    session, module_org, module_lce, module_published_cv, module_ak_cv_lce, target_sat
):
    """Verify create, update and delete operation for nested host-groups

    :id: 547f8e72-df65-48eb-aeb1-6b5fd3cbf4e5

    :steps:

        1. Create the parent host-group.
        2. Create, Update and Delete the nested host-group.

    :CaseImportance: High

    :expectedresults: Crud operations with nest host-group should work as expected.

    :BZ: 1996077

    :customerscenario: true

    :BlockedBy: SAT-44612
    """
    parent_hg_name = gen_string('alpha')
    child_hg_name = gen_string('alpha')
    description = gen_string('alpha')
    architecture = target_sat.api.Architecture().create()
    os = target_sat.api.OperatingSystem(architecture=[architecture]).create()
    os_name = f'{os.name} {os.major}'
    with session:
        # Create parent host-group with default lce and content view
        session.hostgroup.create(
            {
                'host_group.name': parent_hg_name,
                'host_group.description': description,
                'host_group.content_view_environment': LIBRARY_LCE,
                'operating_system.architecture': architecture.name,
                'operating_system.operating_system': os_name,
            }
        )
        assert target_sat.api.HostGroup().search(query={'search': f'name={parent_hg_name}'})

        # Create nested host group
        session.hostgroup.create(
            {
                'host_group.parent_name': parent_hg_name,
                'host_group.name': child_hg_name,
            }
        )
        assert target_sat.api.HostGroup().search(query={'search': f'name={child_hg_name}'})
        child_hostgroup_values = session.hostgroup.read(f'{parent_hg_name}/{child_hg_name}')
        assert parent_hg_name in child_hostgroup_values['host_group']['parent_name']
        assert LIBRARY_LCE in child_hostgroup_values['host_group']['content_view_environment']

        # Update nested host group
        session.hostgroup.update(
            f'{parent_hg_name}/{child_hg_name}',
            {
                'host_group.content_view_environment': (
                    f'{module_lce.name}/{module_published_cv.name}'
                ),
                'activation_keys.activation_keys': module_ak_cv_lce.name,
            },
        )
        child_hostgroup_values = session.hostgroup.read(f'{parent_hg_name}/{child_hg_name}')
        assert parent_hg_name in child_hostgroup_values['host_group']['parent_name']
        cve_env = child_hostgroup_values['host_group']['content_view_environment']
        assert module_lce.name in cve_env
        assert module_published_cv.name in cve_env

        # Delete nested host group
        session.hostgroup.delete(f'{parent_hg_name}/{child_hg_name}')
        assert not target_sat.api.HostGroup().search(query={'search': f'name={child_hg_name}'})


def test_positive_clone_host_groups(
    session, module_org, module_lce, module_published_cv, module_ak_cv_lce, target_sat
):
    """Verify create, update and delete operation for clone host-group

    :id: 9f02dcc5-98aa-48bd-8114-edd3a0be65c1

    :steps:
        1. Create the host-group.
        2. Clone the host-group created in step 1
        3. Update and Delete the cloned host-group.

    :CaseImportance: High

    :expectedresults: Crud operations with cloned host-group should work as expected.

    :BZ: 2122261

    :BlockedBy: SAT-20435, SAT-44612

    :customerscenario: true
    """
    parent_hg_name = gen_string('alpha')
    clone_hg_name = gen_string('alpha')
    description = gen_string('alpha')
    architecture = target_sat.api.Architecture().create()
    os = target_sat.api.OperatingSystem(architecture=[architecture]).create()
    os_name = f'{os.name} {os.major}'
    with session:
        # Create host-group with lce and content view
        session.hostgroup.create(
            {
                'host_group.name': parent_hg_name,
                'host_group.description': description,
                'host_group.content_view_environment': (
                    f'{module_lce.name}/{module_published_cv.name}'
                ),
                'operating_system.architecture': architecture.name,
                'operating_system.operating_system': os_name,
                'activation_keys.activation_keys': module_ak_cv_lce.name,
            }
        )
        assert target_sat.api.HostGroup().search(query={'search': f'name={parent_hg_name}'})

        # Clone host group of name
        session.hostgroup.clone(
            parent_hg_name,
            {
                'host_group.name': clone_hg_name,
            },
        )
        assert target_sat.api.HostGroup().search(query={'search': f'name={clone_hg_name}'})
        clone_hostgroup_values = session.hostgroup.read(clone_hg_name)
        cve_env = clone_hostgroup_values['host_group']['content_view_environment']
        assert module_lce.name in cve_env
        assert module_published_cv.name in cve_env
        assert (
            module_ak_cv_lce.name in clone_hostgroup_values['activation_keys']['ak_chip_group'][0]
        )
        assert os_name in clone_hostgroup_values['operating_system']['operating_system']
        assert architecture.name in clone_hostgroup_values['operating_system']['architecture']

        # Update clone host group
        session.hostgroup.update(
            clone_hg_name,
            {
                'host_group.content_view_environment': LIBRARY_LCE,
            },
        )
        clone_hostgroup_values = session.hostgroup.read(clone_hg_name)
        assert LIBRARY_LCE in clone_hostgroup_values['host_group']['content_view_environment']

        # Delete parent and clone host group
        session.hostgroup.delete(parent_hg_name)
        assert target_sat.api.HostGroup().search(query={'search': f'name={clone_hg_name}'})
        session.hostgroup.delete(clone_hg_name)
        assert not target_sat.api.HostGroup().search(query={'search': f'name={clone_hg_name}'})


def test_positive_non_admin_viewer_role_read(
    test_name,
    module_target_sat,
    module_org,
    module_location,
    module_hostgroup_with_org_loc,
    module_user_viewer,
):
    """Verify that a non-admin user with Viewer role assigned is able to see a host group created by admin user.

    :ID: c4f5e236-0bfb-11f1-acba-000c29a0e355

    :CaseImportance: High

    :Setup:
        1. Create new host group as admin.
        2. Create new non-admin user with Viewer role assigned.

    :Steps:
        1. Log in as the user with Viewer role and go to the Configure->Host Groups page.

    :ExpectedResults: The page is displayed correctly, i.e., no error is shown. User sees the host group in the list.

    :Verifies: SAT-38451

    :CustomerScenario: true
    """
    with module_target_sat.ui_session(
        test_name, module_user_viewer.login, module_user_viewer.password
    ) as session:
        session.organization.select(org_name=module_org.name)
        session.location.select(loc_name=module_location.name)
        assert (
            session.hostgroup.search(module_hostgroup_with_org_loc.name)[0]['Name']
            == module_hostgroup_with_org_loc.name
        )


def test_positive_nested_hostgroup_inherited_cv_explicit_kickstart_repo(
    test_name, module_target_sat, module_ks_content
):
    """A nested host group that inherits its content view, lifecycle environment and
    content source from its parent can be assigned a matching kickstart repository via
    the web UI.

    :id: 9a61abf9-4d6b-4ce1-9020-11fadd81eb9c

    :steps:

        1. Create a parent host group with explicit content source, content view,
           lifecycle environment, architecture, operating system and kickstart
           repository.
        2. In the UI, create a child host group under the parent (default location)
           leaving content view, lifecycle environment and content source inherited.
           Note: a freshly created module location renders the Synced Content
           repository dropdown disabled with only the 'Inherit parent' option,
           so the repository can never be selected and the test
           fails at the reopen assertion.
        3. Edit the child, on the Operating System tab explicitly select the same
           matching kickstart repository and save.
        4. Reopen the child and confirm the kickstart repository persisted while the
           content view environment is still shown as inherited from the parent, and
           confirm via the API that the child's own content settings remain unset.

    :expectedresults: The child host group saves successfully with the explicit
        kickstart repository while its content settings stay inherited from the parent.

    :Verifies: SAT-54090

    :customerscenario: true
    """
    content = module_ks_content
    sat = module_target_sat
    org = content.org
    parent_name = gen_string('alpha')
    child_name = gen_string('alpha')
    cve = f'{content.lce.name}/{content.cv.name}'
    # Parent host group with all content settings explicitly configured
    sat.api.HostGroup(
        name=parent_name,
        organization=[org],
        # Default location: on this Satellite snap, creating/selecting a fresh
        # module location renders the Synced Content select disabled with only the
        # 'Inherit parent' option for inherited child hostgroups.
        content_source=content.content_source,
        # 6.20+: content view environments are a single entity — reuse the id
        # precomputed by the module_ks_content fixture.
        content_view_environment_id=content.cvenv_id,
        architecture=content.arch,
        operatingsystem=content.os,
        kickstart_repository=content.ksrepo,
    ).create()
    with sat.ui_session(test_name) as session:
        session.organization.select(org_name=org.name)
        # Create a child that inherits content view, LCE and content source
        session.hostgroup.create(
            {
                'host_group.parent_name': parent_name,
                'host_group.name': child_name,
            }
        )
        child_title = f'{parent_name}/{child_name}'
        created = session.hostgroup.read(child_title, widget_names='host_group')
        assert cve in created['host_group']['content_view_environment']

        # Explicitly assign the matching kickstart repository on the child and save.
        # Note: synced_content lives in the media_content conditional subview of the
        # operating system tab — a flat 'operating_system.synced_content' key would be
        # silently skipped by the fill machinery. The dropdown options display
        # repository labels (underscores), not names.
        session.hostgroup.update(
            child_title,
            {
                'operating_system.architecture': content.arch.name,
                'operating_system.operating_system': content.os_title,
                'operating_system.media_type': 'Synced Content',
                'operating_system.media_content.synced_content': content.ksrepo.label,
            },
        )
        # Reopen the child: repository persists and content settings remain inherited.
        # Read only the tabs we assert against — the Host Group tab may contain
        # Puppet-only fields that are absent on Satellites built without Puppet.
        saved = session.hostgroup.read(child_title, widget_names=['operating_system', 'host_group'])
        assert saved['operating_system']['media_content']['synced_content'] == content.ksrepo.label
        assert cve in saved['host_group']['content_view_environment']

    # The child must still inherit its content settings rather than hold explicit values.
    # Note: read_json() is used for the kickstart repository because nailgun's
    # Hostgroup.read() drops the kickstart_repository attribute, and the API may
    # report the repository resolved inside the hostgroup's content view version
    # (a different id than the library repository) — verify by repository name.
    child_api = sat.api.HostGroup().search(query={'search': f'name={child_name}'})[0]
    child_json = child_api.read_json()
    child_read = child_api.read()
    assert child_read.content_view is None
    assert child_read.lifecycle_environment is None
    assert child_read.content_source is None
    child_ksrepo = sat.api.Repository(id=child_json['kickstart_repository_id']).read()
    assert child_ksrepo.name == content.ksrepo.name
