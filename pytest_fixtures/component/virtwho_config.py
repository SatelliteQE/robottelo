import pytest

from robottelo.config import settings
from robottelo.constants import REPOS
from robottelo.utils.datafactory import gen_string
from robottelo.utils.virtwho import (
    deploy_configure_by_job_api,
    deploy_configure_by_job_ui,
    deploy_configure_by_script,
    get_guest_info,
)

LOGGEDOUT = 'Logged out.'


@pytest.fixture
def org_module(request, default_org, module_sca_manifest_org_with_proxy):
    if 'sca' in request.module.__name__.split('.')[-1]:
        org_module = module_sca_manifest_org_with_proxy
    else:
        org_module = default_org
    return org_module


@pytest.fixture
def org_session(request, session, session_sca):
    return session_sca if 'sca' in request.module.__name__.split('.')[-1] else session


@pytest.fixture(scope='module')
def module_sca_manifest_org_with_proxy(module_target_sat, module_sca_manifest_org):
    """Module-scoped SCA organization with smart proxy assigned for REX."""
    proxy = module_target_sat.nailgun_smart_proxy.read()
    proxy.organization = [*proxy.organization, module_sca_manifest_org]
    proxy.update(['organization'])
    return module_sca_manifest_org


@pytest.fixture
def form_data_api(request, target_sat, org_module):
    hypervisor_type = request.module.__name__.split('.')[-1].split('_', 1)[-1]
    if 'esx' in hypervisor_type:
        form = {
            'name': gen_string('alpha'),
            'debug': 1,
            'interval': '60',
            'hypervisor_id': 'hostname',
            'hypervisor_type': settings.virtwho.esx.hypervisor_type,
            'hypervisor_server': settings.virtwho.esx.hypervisor_server,
            'organization_id': org_module.id,
            'filtering_mode': 'none',
            'satellite_url': target_sat.hostname,
            'hypervisor_username': settings.virtwho.esx.hypervisor_username,
            'hypervisor_password': settings.virtwho.esx.hypervisor_password,
        }
    elif 'hyperv' in hypervisor_type:
        form = {
            'name': gen_string('alpha'),
            'debug': 1,
            'interval': '60',
            'hypervisor_id': 'hostname',
            'hypervisor_type': settings.virtwho.hyperv.hypervisor_type,
            'hypervisor_server': settings.virtwho.hyperv.hypervisor_server,
            'organization_id': org_module.id,
            'filtering_mode': 'none',
            'satellite_url': target_sat.hostname,
            'hypervisor_username': settings.virtwho.hyperv.hypervisor_username,
            'hypervisor_password': settings.virtwho.hyperv.hypervisor_password,
        }
    elif 'kubevirt' in hypervisor_type:
        form = {
            'name': gen_string('alpha'),
            'debug': 1,
            'interval': '60',
            'hypervisor_id': 'hostname',
            'hypervisor_type': settings.virtwho.kubevirt.hypervisor_type,
            'organization_id': org_module.id,
            'filtering_mode': 'none',
            'satellite_url': target_sat.hostname,
            'kubeconfig_path': settings.virtwho.kubevirt.hypervisor_config_file,
        }
    elif 'libvirt' in hypervisor_type:
        form = {
            'name': gen_string('alpha'),
            'debug': 1,
            'interval': '60',
            'hypervisor_id': 'hostname',
            'hypervisor_type': settings.virtwho.libvirt.hypervisor_type,
            'hypervisor_server': settings.virtwho.libvirt.hypervisor_server,
            'organization_id': org_module.id,
            'filtering_mode': 'none',
            'satellite_url': target_sat.hostname,
            'hypervisor_username': settings.virtwho.libvirt.hypervisor_username,
            'hypervisor_password': settings.virtwho.libvirt.hypervisor_password,
        }
    elif 'nutanix' in hypervisor_type:
        form = {
            'name': gen_string('alpha'),
            'debug': 1,
            'interval': '60',
            'hypervisor_id': 'hostname',
            'hypervisor_type': settings.virtwho.ahv.hypervisor_type,
            'hypervisor_server': settings.virtwho.ahv.hypervisor_server,
            'organization_id': org_module.id,
            'filtering_mode': 'none',
            'satellite_url': target_sat.hostname,
            'hypervisor_username': settings.virtwho.ahv.hypervisor_username,
            'hypervisor_password': settings.virtwho.ahv.hypervisor_password,
            'prism_flavor': settings.virtwho.ahv.prism_flavor,
            'ahv_internal_debug': 'false',
        }
    return form


@pytest.fixture
def form_data_ui(request, target_sat, org_module):
    hypervisor_type = request.module.__name__.split('.')[-1].split('_', 1)[-1]
    if 'esx' in hypervisor_type:
        form = {
            'debug': True,
            'interval': 'Every hour',
            'hypervisor_id': 'hostname',
            'hypervisor_type': settings.virtwho.esx.hypervisor_type,
            'hypervisor_content.server': settings.virtwho.esx.hypervisor_server,
            'hypervisor_content.username': settings.virtwho.esx.hypervisor_username,
            'hypervisor_content.password': settings.virtwho.esx.hypervisor_password,
        }
    elif 'hyperv' in hypervisor_type:
        form = {
            'debug': True,
            'interval': 'Every hour',
            'hypervisor_id': 'hostname',
            'hypervisor_type': settings.virtwho.hyperv.hypervisor_type,
            'hypervisor_content.server': settings.virtwho.hyperv.hypervisor_server,
            'hypervisor_content.username': settings.virtwho.hyperv.hypervisor_username,
            'hypervisor_content.password': settings.virtwho.hyperv.hypervisor_password,
        }
    elif 'kubevirt' in hypervisor_type:
        form = {
            'debug': True,
            'interval': 'Every hour',
            'hypervisor_id': 'hostname',
            'hypervisor_type': settings.virtwho.kubevirt.hypervisor_type,
            'hypervisor_content.kubeconfig': settings.virtwho.kubevirt.hypervisor_config_file,
        }
    elif 'libvirt' in hypervisor_type:
        form = {
            'debug': True,
            'interval': 'Every hour',
            'hypervisor_id': 'hostname',
            'hypervisor_type': settings.virtwho.libvirt.hypervisor_type,
            'hypervisor_content.server': settings.virtwho.libvirt.hypervisor_server,
            'hypervisor_content.username': settings.virtwho.libvirt.hypervisor_username,
        }
    elif 'nutanix' in hypervisor_type:
        form = {
            'debug': True,
            'interval': 'Every hour',
            'hypervisor_id': 'hostname',
            'hypervisor_type': settings.virtwho.ahv.hypervisor_type,
            'hypervisor_content.server': settings.virtwho.ahv.hypervisor_server,
            'hypervisor_content.username': settings.virtwho.ahv.hypervisor_username,
            'hypervisor_content.password': settings.virtwho.ahv.hypervisor_password,
            'hypervisor_content.prism_flavor': "Prism Element",
            'ahv_internal_debug': False,
        }
    return form


@pytest.fixture
def setup_libvirt_ssh_auth(request, target_sat):
    """Automatically configure SSH key authentication for libvirt hypervisor.

    Libvirt uses qemu+ssh:// connection which requires SSH key-based authentication
    for non-interactive access by the virt-who service. This fixture:
    1. Generates SSH key on Satellite if it doesn't exist
    2. Adds hypervisor to Satellite's known_hosts
    3. Copies Satellite's public key to hypervisor's authorized_keys
    """
    hypervisor_type = request.module.__name__.split('.')[-1].split('_', 1)[-1]

    # Only run for libvirt tests
    if 'libvirt' not in hypervisor_type:
        yield
        return

    hypervisor_server = settings.virtwho.libvirt.hypervisor_server
    hypervisor_username = settings.virtwho.libvirt.hypervisor_username
    hypervisor_password = settings.virtwho.libvirt.hypervisor_password

    # Generate SSH key on Satellite if it doesn't exist
    target_sat.execute('test -f /root/.ssh/id_rsa || ssh-keygen -t rsa -N "" -f /root/.ssh/id_rsa')

    # Add hypervisor to known_hosts
    target_sat.execute(
        f'ssh-keyscan -H {hypervisor_server} >> /root/.ssh/known_hosts 2>/dev/null || true'
    )

    # Copy public key to hypervisor using sshpass
    target_sat.execute(
        f'sshpass -p "{hypervisor_password}" ssh-copy-id '
        f'-o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null '
        f'{hypervisor_username}@{hypervisor_server} 2>/dev/null || true'
    )

    yield

    # No cleanup needed - SSH keys can persist for other tests


@pytest.fixture
def virtwho_config_api(
    form_data_api, target_sat, register_sat_and_enable_aps_repo, setup_libvirt_ssh_auth
):
    virtwho_config_api = target_sat.api.VirtWhoConfig(**form_data_api).create()
    yield virtwho_config_api
    virtwho_config_api.delete()
    assert not target_sat.api.VirtWhoConfig().search(
        query={'search': f"name={form_data_api['name']}"}
    )


@pytest.fixture
def virtwho_config_ui(
    form_data_ui,
    target_sat,
    org_session,
    register_sat_and_enable_aps_repo,
    setup_libvirt_ssh_auth,
    default_location,
):
    name = gen_string('alpha')
    form_data_ui['name'] = name
    with org_session:
        org_session.location.select(default_location.name)
        org_session.virtwho_configure.create(form_data_ui)
        yield virtwho_config_ui
        org_session.virtwho_configure.delete(name)
        assert not org_session.virtwho_configure.search(name)


@pytest.fixture
def deploy_type_api(
    org_module,
    form_data_api,
    register_sat_and_enable_aps_repo,
    virtwho_config_api,
    target_sat,
):
    assert virtwho_config_api.status == 'unknown'
    script = virtwho_config_api.deploy_script()
    hypervisor_name, guest_name = deploy_configure_by_script(
        script['virt_who_config_script'],
        form_data_api['hypervisor_type'],
        debug=True,
        org=org_module.label,
        target_sat=target_sat,
    )
    return hypervisor_name, guest_name


@pytest.fixture
def deploy_type_ui(
    org_module,
    form_data_ui,
    org_session,
    register_sat_and_enable_aps_repo,
    virtwho_config_ui,
    target_sat,
):
    values = org_session.virtwho_configure.read(form_data_ui['name'])
    script = values['deploy']['script']
    hypervisor_name, guest_name = deploy_configure_by_script(
        script,
        form_data_ui['hypervisor_type'],
        debug=True,
        org=org_module.label,
        target_sat=target_sat,
    )
    return hypervisor_name, guest_name


@pytest.fixture
def deploy_via_job_ui(
    org_module,
    form_data_ui,
    org_session,
    setup_libvirt_ssh_auth,
    target_sat,
    rhel_contenthost,
    virtwho_config_ui,
    default_location,
):
    hypervisor_name, guest_name = deploy_configure_by_job_ui(
        org_session,
        form_data_ui,
        form_data_ui['hypervisor_type'],
        debug=True,
        org=org_module.label,
        target_sat=target_sat,
        content_host=rhel_contenthost,
        location=default_location,
    )
    return hypervisor_name, guest_name


@pytest.fixture
def deploy_via_job_api(
    org_module,
    form_data_api,
    setup_libvirt_ssh_auth,
    target_sat,
    rhel_contenthost,
    default_location,
):
    hypervisor_name, guest_name = deploy_configure_by_job_api(
        form_data_api,
        form_data_api['hypervisor_type'],
        debug=True,
        org=org_module.label,
        target_sat=target_sat,
        content_host=rhel_contenthost,
        location=default_location,
    )
    return hypervisor_name, guest_name


@pytest.fixture
def delete_host(form_data_api, target_sat):
    guest_name, _ = get_guest_info(form_data_api['hypervisor_type'])
    results = target_sat.api.Host().search(query={'search': guest_name})
    if results:
        target_sat.api.Host(id=results[0].read_json()['id']).delete()


@pytest.fixture(scope='module')
def register_sat_and_enable_aps_repo(module_target_sat):
    """Register Satellite to CDN and Enable rhel aps repos"""
    module_target_sat.register_to_cdn()
    module_target_sat.enable_repo(REPOS[f'rhel{module_target_sat.os_version.major}_aps']['id'])
    yield
    module_target_sat.unregister()
