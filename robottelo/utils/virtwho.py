"""Utility module to handle the virtwho configure UI/CLI/API testing"""

import base64
import json
import re
import uuid

from fauxfactory import gen_integer, gen_string, gen_url
from nailgun import entities
import requests
from wait_for import wait_for

from robottelo import ssh
from robottelo.cli.host import Host
from robottelo.config import settings
from robottelo.constants import REPOS
from robottelo.hosts import ContentHost

ETC_VIRTWHO_CONFIG = "/etc/virt-who.conf"


class VirtWhoError(Exception):
    """Exception raised for failed virtwho operations"""


def _parse_entry(entry):
    """Parse the string and return json format"""
    try:
        return json.loads(entry)
    except json.decoder.JSONDecodeError:
        return None


def get_system(system_type):
    """Return a dict account for ssh connect.

    :param str system_type: The type of the system, should be one of
        ('satellite', 'esx', 'xen', 'hyperv', 'rhevm', 'libvirt', 'kubevirt', 'ahv').
    :raises: VirtWhoError: If wrong ``system_type`` specified.
    """
    hypervisor_list = ['esx', 'xen', 'hyperv', 'rhevm', 'libvirt', 'kubevirt', 'ahv']
    system_type_list = ['satellite']
    system_type_list.extend(hypervisor_list)
    if system_type in hypervisor_list:
        return {
            'hostname': getattr(settings.virtwho, system_type).guest,
            'username': getattr(settings.virtwho, system_type).guest_username,
            'password': getattr(settings.virtwho, system_type).guest_password,
            'port': getattr(settings.virtwho, system_type).guest_port,
        }
    if system_type == 'satellite':
        return {
            'hostname': settings.server.hostname,
            'username': settings.server.ssh_username,
            'password': settings.server.ssh_password,
        }
    raise VirtWhoError(
        f'"{system_type}" system type is not supported. Please use one of {system_type_list}'
    )


def get_guest_info(hypervisor_type):
    """Return the guest_name, guest_uuid"""
    _, guest_name = runcmd('hostname', system=get_system(hypervisor_type))
    _, guest_uuid = runcmd('dmidecode -s system-uuid', system=get_system(hypervisor_type))
    if not guest_uuid or not guest_name:
        raise VirtWhoError(f'Failed to get the guest info for {hypervisor_type}')
    # Different UUID for vcenter by dmidecode and vcenter MOB
    if hypervisor_type == 'esx':
        guest_uuid = guest_uuid.split('-')[-1]
    if hypervisor_type == 'hyperv':
        guest_uuid = guest_uuid.split('-')[-1].upper()
    return guest_name, guest_uuid


def runcmd(cmd, system=None, timeout=600000, output_format='base'):
    """Return the retcode and stdout.

    :param str cmd: The command line will be executed in the target system.
    :param dict system: the system account which ssh will connect to,
        it will connect to the satellite host if the system is None.
    :param int timeout: Time to wait for establish the connection.
    :param str output_format: base|json|csv|list
    """
    system = system or get_system('satellite')
    result = ssh.command(cmd, **system, timeout=timeout, output_format=output_format)
    return result.status, result.stdout.strip()


def register_system(
    system, activation_key=None, org='Default_Organization', env='Library', target_sat=None
):
    """Return True if the system is registered to satellite successfully.

    :param dict system: system account used by ssh to connect and register.
    :param str activation_key: the activation key will be used to register.
    :param str org: Which organization will be used to register (org label).
    :param str env: Which environment will be used to register.
    :param target_sat: Satellite object for registration.
    :raises: VirtWhoError: If failed to register the system.
    """
    # Get the guest hostname to check if it's already registered
    guest_name, _ = runcmd('hostname', system=system)

    if Host.exists(search=('name', guest_name)):
        Host.delete({'name': guest_name})

    # Create ContentHost object from system dict
    contenthost = ContentHost(
        hostname=system['hostname'], auth=(system['username'], system['password'])
    )

    # Use the ContentHost's register() method with global registration
    if isinstance(org, str):
        org = target_sat.api.Organization().search(query={'search': f'label={org}'})[0]

    result = contenthost.register(
        org=org,
        loc=None,
        activation_keys=activation_key,
        target=target_sat,
        force=True,
    )
    assert result.status == 0, f'Failed to register system: {system}\n {result}'


def virtwho_cleanup():
    """Before running test cases, need to clean the environment.
    Do the following:
    1. stop virt-who service.
    2. kill all the virt-who pid
    3. clean rhsm.log message, make sure there is no old message exist.
    4. clean all the configure files in /etc/virt-who.d/
    """
    runcmd("systemctl stop virt-who")
    runcmd("pkill -9 virt-who")
    runcmd("rm -f /var/run/virt-who.pid")
    runcmd("rm -f /var/log/rhsm/rhsm.log")
    runcmd("rm -rf /etc/virt-who.d/*")
    runcmd("rm -rf /tmp/deploy_script.sh")


def get_virtwho_status():
    """Return the status of virt-who service, it will help us to know
    the virt-who configuration file is deployed or not.
    """
    _, logs = runcmd('cat /var/log/rhsm/rhsm.log')
    error = len(re.findall(r'\[.*ERROR.*\]', logs))
    ret, stdout = runcmd('systemctl status virt-who')
    running_stauts = ['is running', 'Active: active (running)']
    stopped_status = ['is stopped', 'Active: inactive (dead)']
    if ret != 0:
        return 'undefined'
    if error != 0:
        return 'logerror'
    if any(key in stdout for key in running_stauts):
        return 'running'
    if any(key in stdout for key in stopped_status):
        return 'stopped'
    return 'undefined'


def get_configure_id(name, target_sat=None):
    """Return the configure id using API.
    :param str name: the configure name you have created.
    :param target_sat: Satellite object (optional, uses settings if not provided).
    :raises: VirtWhoError: If failed to get the configure info.
    """
    if target_sat is None:
        # Import here to avoid circular dependency
        from robottelo.hosts import Satellite

        target_sat = Satellite()

    results = target_sat.api.VirtWhoConfig().search(query={'search': f'name={name}'})
    if results:
        return results[0].id
    raise VirtWhoError(f"No configure id found for {name}")


def get_configure_file(config_id):
    """Return the configuration file full name in /etc/virt-who.d
    :param str config_id: the unique id of the configuration file you have created.
    """
    return f"/etc/virt-who.d/virt-who-config-{config_id}.conf"


def get_configure_option(option, filename):
    """Return the option's value for the specific file.

    :param str option: the option name in the configuration file
    :param str filename: the configuration file, it could be:
        /etc/sysconfig/virt-who
        /etc/virt-who.d/virt-who-config-{}.conf
    :raises: VirtWhoError: If this option name not in the file.
    """
    cmd = f"grep -v '^#' {filename} | grep ^{option}"
    ret, stdout = runcmd(cmd)
    if ret == 0 and option in stdout:
        return stdout.split('=')[1].strip()
    raise VirtWhoError(f"option {option} is not exist or not be enabled in {filename}")


def get_rhsm_log():
    """
    Return the content of log file /var/log/rhsm/rhsm.log
    """
    _, logs = runcmd('cat /var/log/rhsm/rhsm.log')
    return logs


def check_message_in_rhsm_log(message):
    """Check the message exist in /var/log/rhsm/rhsm.log"""
    wait_for(
        lambda: 'Host-to-guest mapping being sent to' in get_rhsm_log(),
        timeout=20,
        delay=2,
    )
    logs = get_rhsm_log()
    return any(message in line for line in logs.split('\n'))


def _get_hypervisor_mapping(hypervisor_type):
    """Analysing rhsm.log and get to know: what is the hypervisor_name
    for the specific guest.
    :param str logs: the output of rhsm.log.
    :param str hypervisor_type: esx, libvirt, rhevm, xen, libvirt, kubevirt, ahv
    :raises: VirtWhoError: If hypervisor_name is None.
    :return: hypervisor_name and guest_name
    """
    # Increase timeout for hypervisors like Nutanix Prism Central which can be slower
    timeout = 60 if hypervisor_type == 'ahv' else 20

    wait_for(
        lambda: (
            'Sending updated Host-to-guest mapping to' in get_rhsm_log()
            or 'Host-to-guest mapping being sent to' in get_rhsm_log()
        ),
        timeout=timeout,
        delay=2,
    )
    logs = get_rhsm_log()
    mapping = list()
    entry = None
    guest_name, guest_uuid = get_guest_info(hypervisor_type)

    for line in logs.split('\n'):
        if not line:
            continue
        # Check if this line contains the start of a hypervisor mapping JSON
        if (
            'Host-to-guest mapping being sent to' in line
            or 'Sending updated Host-to-guest mapping to' in line
        ):
            # Save previous entry if exists
            if entry:
                mapping.append(_parse_entry(entry))
            # Extract JSON starting from the '{' on this line
            json_start = line.find('{')
            entry = line[json_start:] if json_start != -1 else None
        elif entry is not None:
            # If line starts with a digit (new timestamp), the JSON entry has ended
            if line[0].isdigit():
                mapping.append(_parse_entry(entry))
                entry = None
            else:
                # Continue building the current JSON entry
                entry += '\n' + line

    # Don't forget the last entry if log ended without a new timestamp
    if entry:
        mapping.append(_parse_entry(entry))
    mapping = [_ for _ in mapping if _ is not None]
    # Always check the last json section to get the hypervisorId
    for item in mapping[-1]['hypervisors']:
        for guest in item['guestIds']:
            if guest_uuid in guest['guestId']:
                hypervisor_name = item['hypervisorId']['hypervisorId']
                break
    if hypervisor_name:
        return hypervisor_name, guest_name
    raise VirtWhoError(f"Failed to get the hypervisor_name for guest {guest_name}")


def get_hypervisor_ahv_mapping(hypervisor_type):
    """Analysing rhsm.log and get to know: if ahv guest and host report in rhsm.log.
    :param str logs: the output of rhsm.log.
    :param str hypervisor_type: ahv
    :param str system_uuid: the uuid of the ahv host
    :raises: VirtWhoError: If message is not found.
    :return: True or False
    """
    wait_for(
        lambda: 'Successfully logged into the AHV REST server' in get_rhsm_log(),
        timeout=10,
        delay=2,
    )
    logs = get_rhsm_log()
    mapping = list()
    entry = None
    guest_name, guest_uuid = get_guest_info(hypervisor_type)

    for line in logs.split('\n'):
        if not line:
            continue
        # Check if this line contains the start of a hypervisor mapping JSON
        if (
            'Host-to-guest mapping being sent to' in line
            or 'Sending updated Host-to-guest mapping to' in line
        ):
            # Save previous entry if exists
            if entry:
                mapping.append(_parse_entry(entry))
            # Extract JSON starting from the '{' on this line
            json_start = line.find('{')
            entry = line[json_start:] if json_start != -1 else None
        elif entry is not None:
            # If line starts with a digit (new timestamp), the JSON entry has ended
            if line[0].isdigit():
                mapping.append(_parse_entry(entry))
                entry = None
            else:
                # Continue building the current JSON entry
                entry += '\n' + line

    # Don't forget the last entry if log ended without a new timestamp
    if entry:
        mapping.append(_parse_entry(entry))
    mapping = [_ for _ in mapping if _ is not None]
    # Always check the last json section to get the host_uuid
    for item in mapping:
        if 'entities' in item:
            for _item in item['entities']:
                if 'host_uuid' in _item:
                    system_uuid = _item['host_uuid']
                    break
    message = f"Host UUID {system_uuid} found for VM: {guest_uuid}"
    for line in logs.split('\n'):
        if message in line:
            return "Host UUID found for VM"
    else:
        raise VirtWhoError(f"Failed to get Host UUID {system_uuid} found for VM: {guest_uuid}")


def deploy_validation(hypervisor_type):
    """Checkout the deploy result
    :param str hypervisor_type: esx, libvirt, rhevm, xen, libvirt, kubevirt, ahv
    :raises: VirtWhoError: If failed to start virt-who service.
    :ruturn: hypervisor_name and guest_name
    """
    status = get_virtwho_status()
    if status != 'running':
        raise VirtWhoError(f"Failed to start virt-who service. Status: {status}")
    hypervisor_name, guest_name = _get_hypervisor_mapping(hypervisor_type)
    for host in Host.list({'search': hypervisor_name}):
        Host.delete({'id': host['id']})
    restart_virtwho_service()
    return hypervisor_name, guest_name


def deploy_validation_on_host(hypervisor_type, host):
    """Validate virt-who deployment on a remote content host.

    :param str hypervisor_type: esx, libvirt, rhevm, xen, kubevirt, ahv
    :param host: ContentHost object where virt-who is deployed.
    :raises: VirtWhoError: If virt-who service is not running or mapping not found.
    :return: tuple of (hypervisor_name, guest_name)
    """
    svc_result = host.execute('systemctl status virt-who')
    if 'Active: active (running)' not in svc_result.stdout:
        raise VirtWhoError(
            f'Failed to start virt-who service on {host.hostname}. Output: {svc_result.stdout}'
        )
    guest_name, guest_uuid = get_guest_info(hypervisor_type)
    timeout = 60 if hypervisor_type == 'ahv' else 20
    wait_for(
        lambda: (
            'Sending updated Host-to-guest mapping to'
            in host.execute('cat /var/log/rhsm/rhsm.log').stdout
            or 'Host-to-guest mapping being sent to'
            in host.execute('cat /var/log/rhsm/rhsm.log').stdout
        ),
        timeout=timeout,
        delay=2,
    )
    logs = host.execute('cat /var/log/rhsm/rhsm.log').stdout.strip()
    mapping = []
    entry = None

    for line in logs.split('\n'):
        if not line:
            continue
        # Check if this line contains the start of a hypervisor mapping JSON
        if (
            'Host-to-guest mapping being sent to' in line
            or 'Sending updated Host-to-guest mapping to' in line
        ):
            # Save previous entry if exists
            if entry:
                mapping.append(_parse_entry(entry))
            # Extract JSON starting from the '{' on this line
            json_start = line.find('{')
            entry = line[json_start:] if json_start != -1 else None
        elif entry is not None:
            # If line starts with a digit (new timestamp), the JSON entry has ended
            if line[0].isdigit():
                mapping.append(_parse_entry(entry))
                entry = None
            else:
                # Continue building the current JSON entry
                entry += '\n' + line

    # Don't forget the last entry if log ended without a new timestamp
    if entry:
        mapping.append(_parse_entry(entry))
    mapping = [m for m in mapping if m is not None]
    hypervisor_name = None
    for item in mapping[-1]['hypervisors']:
        for guest in item['guestIds']:
            if guest_uuid in guest['guestId']:
                hypervisor_name = item['hypervisorId']['hypervisorId']
                break
    if not hypervisor_name:
        raise VirtWhoError(f'Failed to get hypervisor_name for guest {guest_name}')
    for h in Host.list({'search': hypervisor_name}):
        Host.delete({'id': h['id']})
    host.execute('rm -f /var/log/rhsm/rhsm.log')
    host.execute('systemctl restart virt-who; sleep 10')
    return hypervisor_name, guest_name


def get_activation_key(org, target_sat):
    """Create a virt-who activation key for the given organization.
    :param str org: The label of the organization for which the activation key is created.
    :param target_sat: Satellite object for activation key
    :return str: The name of the newly created activation key.
    """
    # Get the organization object from label
    org_obj = target_sat.api.Organization().search(query={'search': f'label={org}'})[0]
    # Get the Library lifecycle environment for this organization
    library_env = target_sat.api.LifecycleEnvironment().search(
        query={'search': f'name=Library AND organization_id={org_obj.id}'}
    )[0]
    # Get the default content view for this organization
    default_cv = target_sat.api.ContentView().search(
        query={'search': f'name="Default Organization View" AND organization_id={org_obj.id}'}
    )[0]
    # Create activation key with lifecycle environment and content view
    cvenv_id = target_sat.api_factory.get_cvenv_id(default_cv, library_env)
    ak = target_sat.api.ActivationKey(
        organization=org_obj,
        content_view_environment_ids=[cvenv_id],
        name=f'virtwho_ak_{gen_string("alpha", 6)}',
    ).create()
    return ak.name


def _setup_virtwho_guest(hypervisor_type, org, activation_key, target_sat):
    """Common setup for virt-who deploy functions: create activation key,
    register the hypervisor guest system, and return the activation key name.

    :param str hypervisor_type: esx, libvirt, rhevm, xen, kubevirt, ahv
    :param str org: Organization Label
    :param str activation_key: Activation key name, or None to auto-create.
    :param target_sat: Satellite object.
    :return str: The activation key name used for registration.
    """
    guest_name, guest_uuid = get_guest_info(hypervisor_type)
    if Host.list({'search': guest_name}):
        Host.delete({'name': guest_name})

    if target_sat and not activation_key:
        activation_key = get_activation_key(org, target_sat)
    register_system(
        get_system(hypervisor_type), activation_key=activation_key, org=org, target_sat=target_sat
    )
    return activation_key


def _register_content_host_with_virtwho(content_host, target_sat, org, activation_key, location):
    """Register a content host to Satellite with virt-who pre-installed.

    Registers to CDN first to install virt-who from AppStream, then
    registers to Satellite so the host is available for REX job targeting.

    :param content_host: ContentHost object.
    :param target_sat: Satellite object.
    :param str org: Organization label.
    :param str activation_key: Activation key name.
    :param location: Location object for content host registration.
    """
    org_obj = target_sat.api.Organization().search(query={'search': f'label={org}'})[0]

    content_host.register_to_cdn()
    aps_repo = REPOS[f'rhel{content_host.os_version.major}_aps']['id']
    content_host.enable_repo(aps_repo, force=True)
    result = content_host.execute('dnf install -y virt-who')
    assert result.status == 0, f'Failed to install virt-who from CDN: {result.stderr}'

    result = content_host.api_register(
        target_sat,
        organization=org_obj,
        activation_keys=[activation_key],
        location=location,
        force=True,
    )
    assert result.status == 0, f'Failed to register content host: {result.stderr}'


def deploy_configure_by_job_api(
    form_data,
    hypervisor_type,
    debug=False,
    org='Default_Organization',
    activation_key=None,
    target_sat=None,
    content_host=None,
    location=None,
):
    """Deploy and run virt-who service via the 'Deploy virt-who Config' Ansible REX job (API).

    :param dict form_data: Hypervisor config data with connection details.
    :param str hypervisor_type: esx, libvirt, rhevm, xen, kubevirt, ahv
    :param bool debug: if VIRTWHO_DEBUG=1, this option should be True.
    :param str org: Organization Label
    :param str activation_key: Activation key for system registration (optional)
    :param target_sat: Satellite object for registration and job execution.
    :param content_host: ContentHost object to use as REX job target.
    :param location: Location object for content host registration.
    """
    virtwho_cleanup()
    activation_key = _setup_virtwho_guest(hypervisor_type, org, activation_key, target_sat)
    _register_content_host_with_virtwho(content_host, target_sat, org, activation_key, location)

    # Create virt-who config via API
    virt_who_config = target_sat.api.VirtWhoConfig(**form_data).create()

    # Get the Ansible job template
    template_id = (
        target_sat.api.JobTemplate()
        .search(query={'search': 'name="Deploy virt-who Config - Ansible Default"'})[0]
        .id
    )

    # Ansible template only needs the config ID
    inputs = {
        'virt_who_config_id': str(virt_who_config.id),
    }

    job = target_sat.api.JobInvocation().run(
        synchronous=False,
        data={
            'job_template_id': template_id,
            'inputs': inputs,
            'targeting_type': 'static_query',
            'search_query': f'name = {content_host.hostname}',
        },
    )
    target_sat.wait_for_tasks(f'resource_type = JobInvocation and resource_id = {job["id"]}')
    result = target_sat.api.JobInvocation(id=job['id']).read()
    if result.succeeded != 1:
        raise VirtWhoError(
            f'Failed to deploy virt-who config via Ansible job. '
            f'Succeeded: {result.succeeded}, Failed: {result.failed}'
        )
    content_host.execute('rm -f /var/log/rhsm/rhsm.log')
    content_host.execute('systemctl restart virt-who; sleep 10')
    if debug:
        return deploy_validation_on_host(hypervisor_type, content_host)
    return None


def deploy_configure_by_job_ui(
    session,
    form_data,
    hypervisor_type,
    debug=False,
    org='Default_Organization',
    activation_key=None,
    target_sat=None,
    content_host=None,
    location=None,
):
    """Deploy and run virt-who service via the 'Deploy virt-who Config' job template (UI).

    :param session: Airgun browser session.
    :param dict form_data: Hypervisor config data with connection details.
    :param str hypervisor_type: esx, libvirt, rhevm, xen, kubevirt, ahv
    :param bool debug: if VIRTWHO_DEBUG=1, this option should be True.
    :param str org: Organization Label
    :param str activation_key: Activation key for system registration (optional)
    :param target_sat: Satellite object for registration and job execution.
    :param content_host: ContentHost object to use as REX job target.
    :param location: Location object for content host registration.
    """
    activation_key = _setup_virtwho_guest(hypervisor_type, org, activation_key, target_sat)
    _register_content_host_with_virtwho(content_host, target_sat, org, activation_key, location)

    # Get config ID for the job description
    config_id = get_configure_id(form_data['name'], target_sat)

    session.virtwho_configure.deploy(form_data['name'])
    session.jobinvocation.run(
        {
            'category_and_template.job_category': 'Virt-who',
            'category_and_template.job_template_text_input': 'Deploy virt-who Config - Ansible Default',
            'target_hosts_and_inputs.targets': content_host.hostname,
        }
    )
    job_description = f'Deploy virt-who configuration {config_id}'
    session.jobinvocation.wait_job_invocation_state(
        entity_name=job_description,
        host_name=content_host.hostname,
    )
    status = session.jobinvocation.read(
        entity_name=job_description,
        host_name=content_host.hostname,
    )
    if status['hosts'][0]['Status'] != 'Succeeded':
        raise VirtWhoError(
            f'Failed to deploy virt-who config via UI job invocation. '
            f'Status: {status["hosts"][0]["Status"]}'
        )
    content_host.execute('rm -f /var/log/rhsm/rhsm.log')
    content_host.execute('systemctl restart virt-who; sleep 10')
    if debug:
        return deploy_validation_on_host(hypervisor_type, content_host)
    return None


def deploy_configure_by_script(
    script_content,
    hypervisor_type,
    debug=False,
    org='Default_Organization',
    activation_key=None,
    target_sat=None,
):
    """Deploy and run virt-who service by the shell script.
    :param str script_content: get the script by UI or API.
    :param str hypervisor_type: esx, libvirt, rhevm, xen, libvirt, kubevirt, ahv
    :param bool debug: if VIRTWHO_DEBUG=1, this option should be True.
    :param str org: Organization Label
    :param str activation_key: Activation key for system registration (optional)
    :param target_sat: Satellite object for registration (optional)
    """
    script_filename = "/tmp/deploy_script.sh"
    script_content = script_content.replace('&amp;', '&').replace('&gt;', '>').replace('&lt;', '<')
    virtwho_cleanup()
    _setup_virtwho_guest(hypervisor_type, org, activation_key, target_sat)
    with open(script_filename, 'w') as fp:
        fp.write(script_content)
    ssh.get_client().put(script_filename, script_filename)
    ret, stdout = runcmd(f'sh {script_filename}')
    if ret != 0 or 'Finished successfully' not in stdout:
        raise VirtWhoError(f"Failed to deploy configure by {script_filename}")
    if debug:
        return deploy_validation(hypervisor_type)
    return None


def deploy_configure_by_command_check(script_or_command):
    """Deploy and run virt-who service by script or command to check deploy log.

    :param script_or_command: Either:
        - A dict with 'virt_who_config_script' key (API script deployment)
        - A string containing bash script starting with #!/bin/bash (UI script deployment)
        - A string command starting with 'hammer' (deprecated command deployment)
    :raises: VirtWhoError: If deployment fails
    :return: 'Finished successfully' if deployment succeeds
    """
    virtwho_cleanup()

    # Handle script dict (API)
    script_content = script_or_command['virt_who_config_script']
    # Deploy the script (common for dict and string script)
    deploy_script_path = '/tmp/deploy_script.sh'

    # Write script to file via base64 to avoid here-doc delimiter issues
    script_b64 = base64.b64encode(script_content.encode('utf-8')).decode('ascii')
    runcmd(f"printf '%s' '{script_b64}' | base64 -d > {deploy_script_path}")
    runcmd(f"chmod +x {deploy_script_path}")

    # Execute script
    try:
        ret, stdout = runcmd(f"bash {deploy_script_path}")
    except Exception as err:
        raise VirtWhoError("Failed to deploy configure by script") from err
    else:
        if ret != 0 or 'Finished successfully' not in stdout:
            raise VirtWhoError(f"Failed to deploy configure by script. Output: {stdout}")
        return 'Finished successfully'


def restart_virtwho_service():
    """
    Do the following:
    1. remove rhsm.log to ensure there are no old messages.
    2. restart virt-who service via systemctl command
    """
    runcmd("rm -f /var/log/rhsm/rhsm.log")
    runcmd("systemctl restart virt-who; sleep 10")


def update_configure_option(option, value, config_file):
    """
    Update option in virt-who config file
    :param option: the option you want to update
    :param value:  set the option to the value
    :param config_file: path of virt-who config file
    """
    cmd = f'sed -i "s|^{option}.*|{option}={value}|g" {config_file}'
    ret, output = runcmd(cmd)
    if ret != 0:
        raise VirtWhoError(f"Failed to set option {option} value to {value}")


def delete_configure_option(option, config_file):
    """
    Delete option in virt-who config file
    :param option: the option you want to delete
    :param config_file: path of virt-who config file
    """
    cmd = f'sed -i "/^{option}/d" {config_file}; sed -i "/^#{option}/d" {config_file}'
    ret, output = runcmd(cmd)
    if ret != 0:
        raise VirtWhoError(f"Failed to delete option {option}")


def add_configure_option(option, value, config_file):
    """
    Add option to virt-who config file
    :param option: the option you want to add
    :param value:  the value of the option
    :param config_file: path of virt-who config file
    """
    try:
        get_configure_option(option, config_file)
    except Exception as err:
        cmd = f'echo -e "\n{option}={value}" >> {config_file}'
        ret, _ = runcmd(cmd)
        if ret != 0:
            raise VirtWhoError(f"Failed to add option {option}={value}") from err
    else:
        raise VirtWhoError(f"option {option} is already exist in {config_file}")


def hypervisor_json_create(hypervisors, guests):
    """
    Create a hypervisor guest json data. For example:
    {'hypervisors': [{'hypervisorId': '820b5143-3885-4dba-9358-4ce8c30d934e',
    'guestIds': [{'guestId': 'afb91b1f-8438-46f5-bc67-d7ab328ef782', 'state': 1,
    'attributes': {'active': 1, 'virtWhoType': 'esx'}}]}]}
    :param hypervisors: how many hypervisors will be created
    :param guests: how many guests will be created
    """
    hypervisors_list = []
    for _ in range(hypervisors):
        guest_list = []
        for _ in range(guests):
            guest_list.append(
                {
                    "guestId": str(uuid.uuid4()),
                    "state": 1,
                    "attributes": {"active": 1, "virtWhoType": "esx"},
                }
            )
        name = str(uuid.uuid4())
        hypervisor = {"guestIds": guest_list, "name": name, "hypervisorId": {"hypervisorId": name}}
        hypervisors_list.append(hypervisor)
    return {"hypervisors": hypervisors_list}


def hypervisor_fake_json_create(hypervisors, guests):
    """
    Create a hypervisor guest json data for fake config usages. For example:
    {'hypervisors': [{'uuid': '820b5143-3885-4dba-9358-4ce8c30d934e',
    'guests': [{'guestId': 'afb91b1f-8438-46f5-bc67-d7ab328ef782', 'state': 1,
    'attributes': {'active': 1, 'virtWhoType': 'esx'}}]}]}
    :param hypervisors: how many hypervisors will be created
    :param guests: how many guests will be created
    """
    hypervisors_list = [
        {
            'guests': [
                {
                    "guestId": str(uuid.uuid4()),
                    "state": 1,
                    "attributes": {"active": 1, "virtWhoType": "esx"},
                }
                for _ in range(guests)
            ],
            'name': str(uuid.uuid4()),
            'uuid': str(uuid.uuid4()),
        }
        for _ in range(hypervisors)
    ]
    return {"hypervisors": hypervisors_list}


def create_fake_hypervisor_content(org_label, hypervisors, guests):
    """
    Post the fake hypervisor content to satellite server
    :param hypervisors: how many hypervisors will be created
    :param guests: how many guests will be created
    :param org_label: the label of the Organization
    :return data: the hypervisor content
    """
    data = hypervisor_json_create(hypervisors, guests)
    url = f"https://{settings.server.hostname}/rhsm/hypervisors/{org_label}"
    auth = (settings.server.admin_username, settings.server.admin_password)
    result = requests.post(url, auth=auth, verify=False, json=data)
    assert result.status_code == 200
    return data


def get_hypervisor_info(hypervisor_type):
    """
    Get the hypervisor_name and guest_name from rhsm.log.
    """
    hypervisor_name, guest_name = _get_hypervisor_mapping(hypervisor_type)
    return hypervisor_name, guest_name


def virtwho_package_locked():
    """
    Uninstall virt-who package and lock the satellite-maintain packages.
    """
    runcmd('rpm -e virt-who; satellite-maintain packages lock')
    result = runcmd('satellite-maintain packages is-locked')
    assert "Packages are locked" in result[1]


def create_http_proxy(org, location, name=None, url=None, http_type='https'):
    """
    Creat a new http-proxy with attributes.
    :param name: Name of the proxy
    :param url: URL of the proxy including schema (https://proxy.example.com:8080)
    :param http_type: https or http
    :param org: instance of the organization
    :return:
    """
    org = entities.Organization().search(query={'search': f'name="{org.name}"'})[0]
    http_proxy_name = name or gen_string('alpha', 15)
    http_proxy_url = (
        url or f'{gen_url(scheme=http_type)}:{gen_integer(min_value=10, max_value=9999)}'
    )
    http_proxy = entities.HTTPProxy(
        name=http_proxy_name,
        url=http_proxy_url,
        organization=[org.id],
        location=[location.id],
    ).create()
    return http_proxy.url, http_proxy.name, http_proxy.id


def vw_fake_conf_create(
    owner,
    rhsm_hostname,
    rhsm_username,
    rhsm_encrypted_password,
    fake_conf_file,
    json_file,
    is_hypervisor=True,
):
    """Create fake config file
    :param owner: Name of the Owner
    :param rhsm_hostname: Name of the rhsm_hostname
    :param rhsm_username: Name of the rhsm_username
    :param rhsm_encrypted_password: Value of the rhsm_encrypted_password
    :param fake_conf_file: Name of the fake_conf_file
    :param json_file: Name of the json_file
    :param is_hypervisor: Default ir True
    :return:
    """
    conf_name = fake_conf_file.split("/")[-1].split(".")[0]
    file = f'{fake_conf_file}\n'
    title = f'[{conf_name}]\n'
    type = 'type=fake\n'
    json = f'file={json_file}\n'
    is_hypervisor = f'is_hypervisor={is_hypervisor}\n'
    owner = f'owner={owner}\n'
    env = 'env = Library\n'
    rhsm_hostname = f'rhsm_hostname={rhsm_hostname}\n'
    rhsm_username = f'rhsm_username={rhsm_username}\n'
    rhsm_encrypted_password = f'rhsm_encrypted_password={rhsm_encrypted_password}\n'
    rhsm_prefix = 'rhsm_prefix=/rhsm\n'
    rhsm_port = 'rhsm_port=443\n'
    cmd = f'cat <<EOF > {file}{title}{type}{json}{is_hypervisor}{owner}{env}{rhsm_hostname}{rhsm_username}{rhsm_encrypted_password}{rhsm_prefix}{rhsm_port}EOF'
    runcmd(cmd)


def vw_run_option(option):
    """virt who run by option
    :param option:  -d, --debug  -o, --one-shot  -i INTERVAL, --interval INTERVAL -p, --print -c CONFIGS, --config CONFIGS --version
    :ruturn:
    """
    runcmd('systemctl stop virt-who')
    runcmd('pkill -9 virt-who')
    runcmd(f'virt-who -{option}')


def hypervisor_guest_mapping_newcontent_ui(
    org_session, default_location, hypervisor_name, guest_name
):
    org_session.location.select(default_location.name)
    hypervisor_display_name = org_session.all_hosts.search(hypervisor_name)[0]['Name']
    hypervisorhost_new_overview = org_session.host_new.get_details(
        hypervisor_display_name, 'overview'
    )

    assert (
        hypervisorhost_new_overview['overview']['host_status']['status'] == 'All statuses cleared'
    )
    # hypervisor host Check details
    hypervisorhost_new_detais = org_session.host_new.get_details(hypervisor_display_name, 'details')
    assert (
        hypervisorhost_new_detais['details']['system_properties']['sys_properties'][
            'virtual_guests'
        ]
        == '1 guests'
    )
    assert (
        hypervisorhost_new_detais['details']['system_properties']['sys_properties']['name']
        == hypervisor_display_name
    )
    # Check guest overview
    guest_new_overview = org_session.host_new.get_details(guest_name, 'overview')

    assert guest_new_overview['overview']['host_status']['status_success'] == '3'
    # Check guest details
    virtualguest_new_detais = org_session.host_new.get_details(guest_name, 'details')
    assert (
        virtualguest_new_detais['details']['system_properties']['sys_properties']['virtual_host']
        == hypervisor_display_name
    )
    assert (
        virtualguest_new_detais['details']['system_properties']['sys_properties']['name']
        == guest_name
    )
