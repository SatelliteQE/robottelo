"""Tests for Infoblox Plugin

:Requirement: Infoblox, Installer

:CaseComponent: Provisioning

:Team: Rocket

:CaseImportance: High

"""

import shlex

from fauxfactory import gen_mac, gen_string
import pytest
import requests
from requests.exceptions import HTTPError

from robottelo.config import settings
from robottelo.constants import FOREMANCTL_PARAMETERS_FILE
from robottelo.enums import NetworkType
from robottelo.utils.installer import InstallerCommand

pytestmark = [pytest.mark.destructive, pytest.mark.foreman_installer]

infoblox_disable_parameters = ['reset-dhcp-provider', 'reset-dns-provider']

infoblox_enable_parameters = {
    'add-feature': ['dhcp', 'dns'],
    'dhcp-provider': 'infoblox',
    'dhcp-server': settings.infoblox.hostname,
    'foreman-proxy-dhcp-infoblox-username': settings.infoblox.username,
    'foreman-proxy-dhcp-infoblox-password': settings.infoblox.password,
    'foreman-proxy-dhcp-infoblox-dns-view': 'default',
    'foreman-proxy-dhcp-infoblox-network-view': 'default',
    'foreman-proxy-dhcp-infoblox-record-type': 'fixedaddress',
    'dns-provider': 'infoblox',
    'foreman-proxy-dns-infoblox-dns-server': settings.infoblox.hostname,
    'foreman-proxy-dns-infoblox-username': settings.infoblox.username,
    'foreman-proxy-dns-infoblox-password': settings.infoblox.password,
    'foreman-proxy-dns-infoblox-dns-view': 'default',
}


@pytest.fixture(scope='module')
def trust_infoblox_ca(module_target_sat, request):
    """Fetch the chain on Satellite and copy only its trusted root into the proxy."""
    anchor = '/etc/pki/ca-trust/source/anchors/infoblox.crt'
    proxy = 'podman exec --user 0 foreman-proxy'

    # fetch the certificate and copy it to the foreman-proxy container
    result = module_target_sat.execute(f"""set -eo pipefail
        host={shlex.quote(settings.infoblox.hostname)}
        workdir=$(mktemp -d)
        trap 'rm -rf -- "$workdir"' EXIT
        cd "$workdir"
        timeout 30 openssl s_client -showcerts -connect "$host:443" -servername "$host" \
            -verify_hostname "$host" -verify_return_error </dev/null |
            awk '/^-----BEGIN CERTIFICATE-----/ {{file = ++n ".pem"}}
                 file {{print > file; print > "chain.pem"}}
                 /^-----END CERTIFICATE-----/ {{close(file); file = ""}}'
        for ca in [0-9]*.pem; do
            [ "$ca" != 1.pem ] || continue
            openssl verify -trusted "$ca" -untrusted chain.pem 1.pem >/dev/null 2>&1 || continue
            openssl verify -trusted /etc/pki/tls/certs/ca-bundle.crt "$ca"
            podman cp "$ca" foreman-proxy:{anchor}
            {proxy} update-ca-trust extract
            exit 0
        done
        echo "Infoblox did not serve a trusted root CA for $host" >&2
        exit 1
    """)
    assert result.status == 0, result.stderr


@pytest.mark.e2e
@pytest.mark.rhel_ver_match('[9]')
def test_infoblox_end_to_end(
    request,
    module_sync_kickstart_content,
    module_target_sat,
    module_sca_manifest_org,
    module_location,
    module_default_org_view,
    module_lce_library,
    default_architecture,
    default_partitiontable,
    trust_infoblox_ca,
):
    """Verify end to end infoblox plugin integration and host creation with
       Infoblox as DHCP and DNS provider

    :id: 0aebdf39-84ba-4182-9a17-6eb523f1695f

    :steps:
        1. Run foremanctl deploy to integrate Satellite and Infoblox.
        2. Assert if DHCP, DNS provider and server is properly set.
        3. Create a host with proper domain and subnet.
        4. Check if A record is created with host ip and hostname on Infoblox
        5. Delete the host, domain, subnet

    :expectedresults: Satellite and Infoblox are integrated properly with DHCP, DNS
                      provider and server.Also, A record is created for the host created.

    :BZ: 1813953, 2210256

    :customerscenario: true
    """
    proxy = module_target_sat.get_default_smart_proxy().read()
    cmd = InstallerCommand(installer_opts=infoblox_enable_parameters)
    result = module_target_sat.install(cmd)
    assert result.status == 0

    params = module_target_sat.load_remote_yaml_file(FOREMANCTL_PARAMETERS_FILE)
    assert 'dhcp' in params.features
    assert 'dns' in params.features
    assert params.foreman_proxy_dhcp_provider == 'infoblox'
    assert params.foreman_proxy_dhcp_server == settings.infoblox.hostname
    assert params.foreman_proxy_dhcp_infoblox_dns_view == 'default'
    assert params.foreman_proxy_dhcp_infoblox_network_view == 'default'
    assert params.foreman_proxy_dhcp_infoblox_username == settings.infoblox.username
    assert params.foreman_proxy_dhcp_infoblox_password == settings.infoblox.password
    assert params.foreman_proxy_dhcp_infoblox_record_type == 'fixedaddress'

    assert params.foreman_proxy_dns_provider == 'infoblox'
    assert params.foreman_proxy_dns_infoblox_dns_view == 'default'
    assert params.foreman_proxy_dns_infoblox_username == settings.infoblox.username
    assert params.foreman_proxy_dns_infoblox_password == settings.infoblox.password
    assert params.foreman_proxy_dns_infoblox_dns_server == settings.infoblox.hostname

    macaddress = gen_mac(multicast=False)
    is_ipv6 = module_target_sat.network_type == NetworkType.IPV6
    # using the domain name as defined in Infoblox DNS
    domain = module_target_sat.api.Domain(
        name=settings.infoblox.domain,
        location=[module_location],
        organization=[module_sca_manifest_org],
        dns=proxy.id,
    ).create()
    subnet = module_target_sat.api.Subnet(
        location=[module_location],
        organization=[module_sca_manifest_org],
        network=settings.infoblox.network,
        network_type='IPv6' if is_ipv6 else 'IPv4',
        cidr=settings.infoblox.network_prefix,
        mask=settings.infoblox.netmask,
        from_=None if is_ipv6 else settings.infoblox.start_range,
        to=None if is_ipv6 else settings.infoblox.end_range,
        boot_mode='DHCP',
        ipam='EUI-64' if is_ipv6 else 'DHCP',
        dhcp=proxy.id,
        tftp=proxy.id,
        dns=proxy.id,
        remote_execution_proxy=[proxy.id],
        domain=[domain.id],
    ).create()
    host = module_target_sat.api.Host(
        organization=module_sca_manifest_org,
        location=module_location,
        name=gen_string('alpha').lower(),
        mac=macaddress,
        operatingsystem=module_sync_kickstart_content.os,
        architecture=default_architecture,
        domain=domain,
        subnet=subnet if not is_ipv6 else None,
        subnet6=subnet if is_ipv6 else None,
        root_pass=settings.provisioning.host_root_password,
        ptable=default_partitiontable,
        content_facet_attributes={
            'content_source_id': module_target_sat.get_default_smart_proxy_pulp().read().id,
            'content_view_environment_ids': [
                module_target_sat.api_factory.get_cvenv_id(
                    module_default_org_view, module_lce_library
                )
            ],
        },
    ).create()
    # check if A Record is created for the host IP on Infoblox
    url = (
        f'https://{settings.infoblox.hostname}/wapi/v2.0/ipv6address?ip_address={host.ip6}'
        if is_ipv6
        else f'https://{settings.infoblox.hostname}/wapi/v2.0/ipv4address?ip_address={host.ip}'
    )
    auth = (settings.infoblox.username, settings.infoblox.password)
    result = requests.get(url, auth=auth, timeout=30, verify=False)
    assert result.status_code == 200
    # check hostname and ip is present in A record
    assert host.name in result.text
    assert (host.ip6 if is_ipv6 else host.ip) in result.text
    # delete host
    module_target_sat.api.Subnet(id=subnet.id, domain=[]).update()
    module_target_sat.api.Host(id=host.id).delete()
    module_target_sat.api.Subnet(id=subnet.id).delete()
    module_target_sat.api.Domain(id=domain.id).delete()
    with pytest.raises(HTTPError):
        host.read()
    # disable dhcp and dns plugin
    disable_infoblox_plugin = InstallerCommand(
        installer_args=infoblox_disable_parameters,
        installer_opts={'remove-feature': ['dhcp', 'dns']},
    )
    result = module_target_sat.install(disable_infoblox_plugin)
    assert result.status == 0

    params = module_target_sat.load_remote_yaml_file(FOREMANCTL_PARAMETERS_FILE)
    assert 'dhcp' not in params.features
    assert 'dns' not in params.features
    assert params.get('foreman_proxy_dhcp_provider') is None
    assert params.get('foreman_proxy_dns_provider') is None
